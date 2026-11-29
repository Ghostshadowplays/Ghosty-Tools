"""Public IP and approximate network location with independent HTTPS fallbacks."""

from datetime import datetime, timezone
import ipaddress
import json
import socket
import threading
import time

import psutil
import requests


class LookupFailure(RuntimeError):
    pass


def public_address(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 64 or "%" in value:
        return None
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return str(address) if address.is_global and not address.is_multicast else None


def local_address():
    # UDP connect chooses a route locally; no packet is sent to these addresses.
    for family, destination in ((socket.AF_INET, ("8.8.8.8", 443)),
                                (socket.AF_INET6, ("2606:4700:4700::1111", 443, 0, 0))):
        try:
            with socket.socket(family, socket.SOCK_DGRAM) as probe:
                probe.settimeout(1)
                probe.connect(destination)
                address = probe.getsockname()[0]
                if not ipaddress.ip_address(address.split("%", 1)[0]).is_loopback:
                    return address
        except (OSError, ValueError):
            continue
    try:
        states = psutil.net_if_stats()
        for name, addresses in psutil.net_if_addrs().items():
            if name in states and not states[name].isup:
                continue
            for entry in addresses:
                if entry.family not in {socket.AF_INET, socket.AF_INET6}:
                    continue
                address = ipaddress.ip_address(entry.address.split("%", 1)[0])
                if not address.is_loopback and not address.is_unspecified:
                    return entry.address
    except (OSError, ValueError, psutil.Error):
        pass
    return "Unavailable"


def text_field(value: object) -> str:
    return value.strip()[:160] if isinstance(value, str) and value.strip().casefold() not in {"", "n/a", "none", "null", "unknown"} else ""


class IpIntelligence:
    LOOKUP_SECONDS = 12
    CACHE_SECONDS = 300
    STALE_SECONDS = 3600

    def __init__(self, *, session_factory=None, clock=time.monotonic, wall_clock=time.time, local_reader=local_address):
        self.session_factory = session_factory
        self.clock = clock
        self.wall_clock = wall_clock
        self.local_reader = local_reader
        self.lock = threading.Lock()
        self.cached_ip = ""
        self.cached_metadata = {}
        self.cached_at = 0.0
        self.cached_timestamp = ""

    def _request(self, session, url, deadline, *, plain=False):
        remaining = deadline - self.clock()
        if remaining <= 0.1:
            raise LookupFailure("lookup timed out")
        try:
            with session.get(url, timeout=(min(2, remaining / 2), min(3, remaining / 2)),
                             allow_redirects=False, stream=True) as response:
                if response.status_code == 429:
                    raise LookupFailure("rate limited")
                if response.status_code != 200:
                    raise LookupFailure(f"HTTP {response.status_code}")
                payload = bytearray()
                for block in response.iter_content(16384):
                    payload.extend(block)
                    if len(payload) > 65536:
                        raise LookupFailure("invalid response")
                    if self.clock() > deadline:
                        raise LookupFailure("lookup timed out")
                decoded = payload.decode("utf-8-sig")
                return decoded.strip() if plain else json.loads(decoded)
        except requests.Timeout:
            raise LookupFailure("request timed out") from None
        except requests.exceptions.SSLError:
            raise LookupFailure("secure connection failed") from None
        except requests.exceptions.ProxyError:
            raise LookupFailure("proxy connection failed") from None
        except requests.RequestException:
            raise LookupFailure("connection failed") from None
        except (ValueError, UnicodeError):
            raise LookupFailure("invalid response") from None

    def _geo(self, session, provider, address, deadline):
        if provider == "ipwho.is":
            url = "https://ipwho.is/" + (address or "")
        else:
            url = f"https://ipapi.co/{address}/json/" if address else "https://ipapi.co/json/"
        data = self._request(session, url, deadline)
        if not isinstance(data, dict):
            raise LookupFailure("invalid response")
        if data.get("error") or data.get("success") is False:
            raise LookupFailure("provider unavailable")
        detected = public_address(data.get("ip"))
        if detected is None or (address is not None and detected != address):
            raise LookupFailure("address could not be verified")
        connection = data.get("connection") if isinstance(data.get("connection"), dict) else {}
        isp = text_field(connection.get("isp")) or text_field(connection.get("org")) or text_field(data.get("org"))
        parts = [text_field(data.get(key)) for key in ("city", "region")]
        parts.append(text_field(data.get("country_name")) or text_field(data.get("country")))
        location = ", ".join(dict.fromkeys(part for part in parts if part))
        return {"public_ip": detected, "isp": isp, "location": location}

    def lookup(self):
        with self.lock:
            deadline = self.clock() + self.LOOKUP_SECONDS
            result = {"local_ip": self.local_reader(), "public_ip": "Unavailable", "isp": "Unavailable",
                      "location": "Unavailable", "status": "unavailable", "message": "", "errors": [],
                      "metadata_cached": False, "metadata_checked_at": "", "source": ""}
            address = None
            sources = []
            factory = self.session_factory or requests.Session
            with factory() as session:
                session.headers.update({"User-Agent": "GhostyTools-Network/1.0", "Accept": "application/json, text/plain"})
                # Keep the user's proxy and TLS configuration; never bypass certificate validation.
                for provider, url, plain in (("ipify", "https://api64.ipify.org?format=json", False),
                                              ("AWS CheckIP", "https://checkip.amazonaws.com/", True)):
                    try:
                        data = self._request(session, url, deadline, plain=plain)
                        address = public_address(data if plain else data.get("ip") if isinstance(data, dict) else None)
                        if address is None:
                            raise LookupFailure("invalid public address")
                        sources.append(provider)
                        break
                    except LookupFailure as error:
                        result["errors"].append(f"{provider}: {error}")
                if address == self.cached_ip and address is not None and self.clock() - self.cached_at < self.CACHE_SECONDS:
                    result.update(self.cached_metadata, public_ip=address, status="complete", metadata_cached=True,
                                  metadata_checked_at=self.cached_timestamp,
                                  message="Public IP verified. ISP and approximate location are from a recent lookup.", source="; ".join(sources))
                    return result
                metadata = {"isp": "", "location": ""}
                for provider in ("ipwho.is", "ipapi.co"):
                    try:
                        value = self._geo(session, provider, address, deadline)
                        address = value["public_ip"]
                        sources.append(provider)
                        for field in metadata:
                            metadata[field] = metadata[field] or value[field]
                        if all(metadata.values()):
                            break
                    except LookupFailure as error:
                        result["errors"].append(f"{provider}: {error}")
            if address is not None:
                result["public_ip"] = address
                if not all(metadata.values()) and address == self.cached_ip and self.clock() - self.cached_at < self.STALE_SECONDS:
                    for field in metadata:
                        metadata[field] = metadata[field] or self.cached_metadata.get(field, "")
                    result.update(metadata_cached=True, metadata_checked_at=self.cached_timestamp)
                result.update({key: value or "Unavailable" for key, value in metadata.items()})
                result["status"] = "complete" if all(metadata.values()) else "partial"
                if result["metadata_cached"]:
                    result["message"] = "Public IP verified. ISP/location lookup is temporarily unavailable; showing the last verified details for this IP."
                elif result["status"] == "complete":
                    stamp = datetime.fromtimestamp(self.wall_clock(), timezone.utc).isoformat()
                    self.cached_ip, self.cached_metadata = address, metadata.copy()
                    self.cached_at, self.cached_timestamp = self.clock(), stamp
                    result["metadata_checked_at"] = stamp
                    result["message"] = "Network information updated. IP-based location is approximate."
                else:
                    result["message"] = "Public IP retrieved. Some ISP/location details are temporarily unavailable; try refreshing later."
            else:
                result["message"] = "Public IP lookup is temporarily unavailable. Check your connection, VPN or proxy, then refresh."
            result["source"] = "; ".join(sources)
            return result


_client = IpIntelligence()


def get_ip_intelligence():
    return _client.lookup()
