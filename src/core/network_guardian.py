"""Network Guardian: network diagnostics, problem detection and safe repair.

Layers (each independently testable):

1. ``collect_state()``      – read-only snapshot of adapters, addresses, gateways,
                                DNS, routes (active and persistent) and proxy.
2. ``ConnectivityProbe``    – real connectivity tests: DNS resolution, IPv4 and
                                IPv6 TCP connections to well-known anycast
                                resolvers on port 443, HTTPS requests and gateway
                                reachability.  ICMP is never used as a verdict.
3. ``diagnose()``           – pure function turning state + test results into
                                explained problems and justified repair options.
4. ``RepairCentre``         – builds repair plans, routes configuration changes
                                through the existing Security Rollback & Recovery
                                engine (snapshot → approval → execute → verify →
                                rollback), verifies connectivity afterwards and
                                records everything in the Security Operation
                                Journal.

Network Guardian never disables IPv6, never disables or uninstalls VPN
software, never overwrites a static configuration without approval and only
offers Winsock/TCP/IP resets when narrower repairs do not apply.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import http.client
import ipaddress
import json
import logging
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time

logger = logging.getLogger(__name__)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

IPV4_TARGETS = (("1.1.1.1", 443), ("8.8.8.8", 443), ("9.9.9.9", 443))
IPV6_TARGETS = (("2606:4700:4700::1111", 443), ("2001:4860:4860::8888", 443), ("2620:fe::fe", 443))
DNS_NAMES = ("www.microsoft.com", "www.cloudflare.com", "www.google.com")
HTTPS_TARGETS = (("www.cloudflare.com", "/cdn-cgi/trace"), ("www.google.com", "/generate_204"),
                 ("www.microsoft.com", "/"))
VPN_PATTERN = re.compile(r"vpn|wireguard|tap-|tap |tun|openvpn|nordlynx|tailscale|zerotier|anyconnect|fortinet|"
                         r"forticlient|globalprotect|pangp|juniper|pulse|sonicwall|proton|mullvad|expressvpn|"
                         r"surfshark|windscribe|ppp|wan miniport|cisco", re.IGNORECASE)
VIRTUAL_PATTERN = re.compile(r"hyper-v|vethernet|virtualbox|vmware|vmnet|docker|wsl|loopback|bluetooth|"
                             r"teredo|isatap|6to4|kernel debug|npcap|^lo$|^veth|^br-|^virbr", re.IGNORECASE)


# ─── State model ──────────────────────────────────────────────────────────────

def adapter_kind(name: str, description: str = "") -> str:
    text = f"{name} {description}"
    if VPN_PATTERN.search(text):
        return "vpn"
    if VIRTUAL_PATTERN.search(text):
        return "virtual"
    return "physical"


def _list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def collect_state(runner=subprocess.run, platform: str | None = None) -> dict:
    """Read-only network configuration snapshot.  Never modifies anything."""
    platform = platform or sys.platform
    try:
        if platform == "win32":
            state = _collect_windows(runner)
        elif platform.startswith("linux"):
            state = _collect_linux(runner)
        else:
            state = _collect_generic()
    except Exception as error:
        logger.warning("Network state collection failed: %s", error)
        state = {"adapters": [], "routes": [], "proxy": {}, "errors": [str(error)]}
    state.setdefault("errors", [])
    state["platform"] = platform
    state["collected"] = time.time()
    for adapter in state["adapters"]:
        adapter.setdefault("kind", adapter_kind(adapter.get("name", ""), adapter.get("description", "")))
    return state


WINDOWS_COLLECT = r"""
$ErrorActionPreference='SilentlyContinue'; $ProgressPreference='SilentlyContinue';
[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false);
$adapters=@(Get-NetAdapter -IncludeHidden | Where-Object {$_.InterfaceGuid} | ForEach-Object {
  $a=$_; $i4=Get-NetIPInterface -InterfaceIndex $a.ifIndex -AddressFamily IPv4;
  $i6=Get-NetIPInterface -InterfaceIndex $a.ifIndex -AddressFamily IPv6;
  @{name=$a.Name; description=$a.InterfaceDescription; id=$a.InterfaceGuid.ToString(); index=[int]$a.ifIndex;
    status=[string]$a.Status; hardware=[bool]$a.HardwareInterface; virtual=[bool]$a.Virtual;
    media=[string]$a.MediaType; dhcp_ipv4=$(if ($i4) {$i4.Dhcp -eq 'Enabled'} else {$null});
    metric4=$(if ($i4) {[int]$i4.InterfaceMetric} else {$null}); ipv6_enabled=[bool]$i6;
    ipv4=@(Get-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4 | ForEach-Object {
      @{address=$_.IPAddress; prefix=[int]$_.PrefixLength; origin=[string]$_.PrefixOrigin}});
    ipv6=@(Get-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv6 | ForEach-Object {
      @{address=$_.IPAddress; prefix=[int]$_.PrefixLength; origin=[string]$_.PrefixOrigin}});
    dns=@((Get-DnsClientServerAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4).ServerAddresses);
    dns_static=[bool](Get-ItemPropertyValue -LiteralPath ('HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\{'+$a.InterfaceGuid+'}') -Name NameServer)
  }});
$guids=@{}; Get-NetAdapter -IncludeHidden | ForEach-Object {$guids[[int]$_.ifIndex]=$_.InterfaceGuid.ToString()};
$routes=@();
foreach ($store in 'ActiveStore','PersistentStore') {
  $routes+=@(Get-NetRoute -PolicyStore $store | Where-Object {
      $_.DestinationPrefix -in @('0.0.0.0/0','::/0') -or $store -eq 'PersistentStore'} | ForEach-Object {
    @{destination=$_.DestinationPrefix; next_hop=$_.NextHop; interface_index=[int]$_.InterfaceIndex;
      interface=$guids[[int]$_.InterfaceIndex]; metric=[int]$_.RouteMetric; persistent=($store -eq 'PersistentStore');
      family=$(if ($_.AddressFamily -eq 'IPv6') {6} else {4})}})
};
$neighbors=@(Get-NetNeighbor | Where-Object {$_.State -in 'Reachable','Stale','Delay','Probe','Permanent'} |
  ForEach-Object {$_.IPAddress});
$inet=Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings';
$proxy=@{enabled=[bool]$inet.ProxyEnable; server=[string]$inet.ProxyServer; auto_config=[string]$inet.AutoConfigURL;
  winhttp=((netsh winhttp show proxy) -join ' ')};
@{adapters=$adapters; routes=$routes; neighbors=$neighbors; proxy=$proxy} | ConvertTo-Json -Depth 6 -Compress
"""


def _collect_windows(runner) -> dict:
    from src.core.recovery.powershell import windows_powershell_environment
    import base64
    encoded = base64.b64encode(WINDOWS_COLLECT.encode("utf-16-le")).decode("ascii")
    result = runner(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                    capture_output=True, text=True, encoding="utf-8", timeout=60, creationflags=NO_WINDOW,
                    env=windows_powershell_environment())
    if result.returncode:
        raise RuntimeError("Network configuration could not be read: " + (result.stderr or "").strip()[:300])
    data = json.loads(result.stdout or "{}")
    adapters = []
    for row in _list(data.get("adapters")):
        gateways = [route["next_hop"] for route in _list(data.get("routes"))
                    if route.get("interface") == row.get("id") and route.get("destination") == "0.0.0.0/0"
                    and not route.get("persistent")]
        adapters.append({**row, "ipv4": _list(row.get("ipv4")), "ipv6": _list(row.get("ipv6")),
                         "dns": _list(row.get("dns")), "gateways4": sorted(set(gateways)),
                         "up": str(row.get("status", "")).lower() == "up"})
    return {"adapters": adapters, "routes": _list(data.get("routes")), "neighbors": _list(data.get("neighbors")),
            "proxy": data.get("proxy") or {}}


def _collect_linux(runner) -> dict:
    def ip_json(*args):
        if not shutil.which("ip"):
            return []
        result = runner(["ip", "-j", *args], capture_output=True, text=True, timeout=15)
        return json.loads(result.stdout or "[]") if result.returncode == 0 else []

    links = ip_json("addr")
    routes = []
    for family, args in ((4, ("-4", "route")), (6, ("-6", "route"))):
        for route in ip_json(*args):
            destination = route.get("dst", "")
            routes.append({"destination": ("0.0.0.0/0" if family == 4 else "::/0") if destination == "default" else destination,
                           "next_hop": route.get("gateway", ""), "interface": route.get("dev", ""),
                           "metric": int(route.get("metric", 0) or 0),
                           "persistent": route.get("protocol") == "static", "family": family})
    neighbors = [entry.get("dst") for entry in ip_json("neigh")
                 if any(state in {"REACHABLE", "STALE", "DELAY", "PROBE", "PERMANENT"} for state in entry.get("state", []))]
    dns = []
    try:
        with open("/etc/resolv.conf", encoding="utf-8") as stream:
            dns = [line.split()[1] for line in stream if line.startswith("nameserver") and len(line.split()) > 1]
    except OSError:
        pass
    adapters = []
    for link in links:
        name = link.get("ifname", "")
        if name == "lo":
            continue
        info = link.get("addr_info", [])
        adapters.append({
            "name": name, "description": link.get("link_type", ""), "id": name, "index": link.get("ifindex"),
            "status": link.get("operstate", "UNKNOWN"), "up": link.get("operstate") == "UP" or "UP" in link.get("flags", []) and
            link.get("operstate") != "DOWN",
            "dhcp_ipv4": any(entry.get("dynamic") for entry in info if entry.get("family") == "inet") or None,
            "ipv4": [{"address": entry["local"], "prefix": entry.get("prefixlen", 32), "origin": "Dhcp" if entry.get("dynamic") else "Manual"}
                     for entry in info if entry.get("family") == "inet"],
            "ipv6": [{"address": entry["local"], "prefix": entry.get("prefixlen", 128), "origin": ""}
                     for entry in info if entry.get("family") == "inet6"],
            "gateways4": sorted({route["next_hop"] for route in routes if route["interface"] == name
                                 and route["destination"] == "0.0.0.0/0" and route["next_hop"]}),
            "dns": dns, "dns_static": None, "metric4": None, "ipv6_enabled": True})
    proxy = {"enabled": bool(os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")),
             "server": os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY") or "", "auto_config": ""}
    for adapter in adapters:
        for route in routes:
            if route["interface"] == adapter["name"]:
                route["interface"] = adapter["id"]
    return {"adapters": adapters, "routes": routes, "neighbors": neighbors, "proxy": proxy}


def _collect_generic() -> dict:
    """macOS and others: interface addresses only.  Routing/DHCP detail is not available."""
    import psutil
    adapters = []
    stats = psutil.net_if_stats()
    for name, addresses in psutil.net_if_addrs().items():
        if name.startswith("lo"):
            continue
        adapters.append({"name": name, "description": "", "id": name, "status": "Up" if stats.get(name) and stats[name].isup else "Down",
                         "up": bool(stats.get(name) and stats[name].isup), "dhcp_ipv4": None, "metric4": None,
                         "ipv4": [{"address": a.address, "prefix": ipaddress.IPv4Network(f"0.0.0.0/{a.netmask}").prefixlen if a.netmask else 32,
                                   "origin": ""} for a in addresses if a.family == socket.AF_INET],
                         "ipv6": [{"address": a.address.split("%")[0], "prefix": 64, "origin": ""} for a in addresses
                                  if a.family == socket.AF_INET6],
                         "gateways4": [], "dns": [], "dns_static": None, "ipv6_enabled": True})
    return {"adapters": adapters, "routes": [], "neighbors": [], "proxy": {},
            "errors": ["Routing, DHCP and DNS details are not collected on this platform; diagnosis is limited."]}


# ─── Connectivity tests ──────────────────────────────────────────────────────

@dataclass
class TestResult:
    name: str
    passed: bool | None          # None = could not be determined
    detail: str
    family: str = ""

    def data(self):
        return asdict(self)


class ConnectivityProbe:
    """Real connectivity checks; each target is tried until one succeeds."""

    def __init__(self, timeout: float = 4.0):
        self.timeout = timeout

    def tcp(self, host: str, port: int, family) -> tuple[bool, str]:
        try:
            with socket.socket(family, socket.SOCK_STREAM) as connection:
                connection.settimeout(self.timeout)
                connection.connect((host, port))
            return True, f"Connected to {host}:{port}"
        except OSError as error:
            return False, f"{host}:{port} — {error.strerror or error}"

    def resolve(self, name: str) -> tuple[bool, str]:
        try:
            addresses = {info[4][0] for info in socket.getaddrinfo(name, 443, proto=socket.IPPROTO_TCP)}
            return True, f"{name} → {', '.join(sorted(addresses)[:3])}"
        except OSError as error:
            return False, f"{name} — {error}"

    def https(self, host: str, path: str) -> tuple[bool, str]:
        try:
            connection = http.client.HTTPSConnection(host, 443, timeout=self.timeout,
                                                     context=ssl.create_default_context())
            connection.request("HEAD", path, headers={"User-Agent": "GhostyTools-NetworkGuardian"})
            status = connection.getresponse().status
            connection.close()
            return status < 500, f"https://{host}{path} → HTTP {status}"
        except ssl.SSLError as error:
            return False, f"https://{host}{path} — TLS error: {error.reason or error}"
        except (OSError, http.client.HTTPException) as error:
            return False, f"https://{host}{path} — {error}"

    def first(self, checks) -> tuple[bool, list[str]]:
        details = []
        for check in checks:
            passed, detail = check()
            details.append(detail)
            if passed:
                return True, details
        return False, details

    def run(self, state: dict | None = None) -> list[TestResult]:
        results = []
        ok, details = self.first([lambda h=h, p=p: self.tcp(h, p, socket.AF_INET) for h, p in IPV4_TARGETS])
        results.append(TestResult("IPv4 connectivity", ok, "; ".join(details), "ipv4"))
        if not socket.has_ipv6:
            results.append(TestResult("IPv6 connectivity", None, "IPv6 is not available in this Python build", "ipv6"))
        else:
            ok, details = self.first([lambda h=h, p=p: self.tcp(h, p, socket.AF_INET6) for h, p in IPV6_TARGETS])
            results.append(TestResult("IPv6 connectivity", ok, "; ".join(details), "ipv6"))
        ok, details = self.first([lambda n=n: self.resolve(n) for n in DNS_NAMES])
        results.append(TestResult("DNS resolution", ok, "; ".join(details), "dns"))
        ok, details = self.first([lambda h=h, p=p: self.https(h, p) for h, p in HTTPS_TARGETS])
        results.append(TestResult("HTTPS connectivity", ok, "; ".join(details), "https"))
        results.append(self.gateway(state or {}))
        return results

    def gateway(self, state: dict) -> TestResult:
        gateways = [gateway for adapter in state.get("adapters", []) if adapter.get("up")
                    for gateway in adapter.get("gateways4", []) if gateway]
        if not gateways:
            return TestResult("Default gateway", False if state.get("adapters") else None,
                              "No IPv4 default gateway is configured on a connected adapter", "gateway")
        neighbors = set(state.get("neighbors") or [])
        reachable = [gateway for gateway in gateways if gateway in neighbors]
        if reachable:
            return TestResult("Default gateway", True, "Gateway answered on the local network: " + ", ".join(reachable), "gateway")
        for gateway in gateways:
            for port in (53, 80, 443):
                ok, _ = self.tcp(gateway, port, socket.AF_INET)
                if ok:
                    return TestResult("Default gateway", True, f"Gateway {gateway} accepted a connection on port {port}", "gateway")
        return TestResult("Default gateway", None, "Gateway " + ", ".join(gateways) + " did not appear in the neighbour "
                          "table and does not accept TCP connections. Many routers ignore probes, so this is inconclusive.",
                          "gateway")


# ─── Diagnosis ───────────────────────────────────────────────────────────────

@dataclass
class Problem:
    id: str
    title: str
    severity: str                  # Critical | Warning | Information
    explanation: str
    impact: str
    adapter: str = ""
    adapter_id: str = ""
    evidence: list = field(default_factory=list)
    repairs: list = field(default_factory=list)

    def data(self):
        return asdict(self)


def _is_apipa(address: str) -> bool:
    try:
        return ipaddress.IPv4Address(address).is_link_local
    except ValueError:
        return False


def _result(tests, family):
    return next((test.passed for test in tests if test.family == family), None)


def diagnose(state: dict, tests: list[TestResult]) -> list[Problem]:
    problems: list[Problem] = []
    adapters = state.get("adapters", [])
    by_id = {adapter.get("id"): adapter for adapter in adapters}
    connected = [adapter for adapter in adapters if adapter.get("up") and adapter.get("kind") == "physical"]
    ipv4, ipv6, dns, https, gateway = (_result(tests, name) for name in ("ipv4", "ipv6", "dns", "https", "gateway"))

    if adapters and not connected:
        problems.append(Problem("no_adapter", "No physical network adapter is connected", "Critical",
                                "Every Ethernet and Wi-Fi adapter is disconnected or disabled.",
                                "This PC cannot reach the local network or the internet.",
                                evidence=[f"{a.get('name')}: {a.get('status')}" for a in adapters if a.get("kind") == "physical"]))

    for adapter in connected:
        name, identity = adapter.get("name", ""), adapter.get("id", "")
        addresses = [entry for entry in adapter.get("ipv4", []) if entry.get("address")]
        usable = [entry for entry in addresses if not _is_apipa(entry["address"])]
        apipa = [entry for entry in addresses if _is_apipa(entry["address"])]
        static = adapter.get("dhcp_ipv4") is False
        if apipa and not usable:
            problems.append(Problem(
                "ipv4_apipa", f"{name} has a self-assigned (APIPA) address", "Critical",
                f"{name} is using {apipa[0]['address']}, which Windows assigns when no DHCP server answers.",
                "IPv4 traffic cannot leave the local link, so most websites and services fail.",
                name, identity, [f"Address {apipa[0]['address']}/{apipa[0]['prefix']}",
                                 "DHCP " + ("enabled" if adapter.get("dhcp_ipv4") else "disabled")],
                ["renew_dhcp"] if not static else ["restore_dhcp"]))
        elif not usable:
            problems.append(Problem(
                "ipv4_missing", f"{name} has no IPv4 address", "Critical",
                f"{name} is connected but has no IPv4 address.",
                "IPv4-only websites and services are unreachable.", name, identity,
                ["No IPv4 address", "DHCP " + ("enabled" if adapter.get("dhcp_ipv4") else "disabled")],
                ["renew_dhcp"] if not static else ["restore_dhcp"]))
        if usable and static:
            networks = [ipaddress.IPv4Interface(f"{e['address']}/{e['prefix']}").network for e in usable]
            gateways = adapter.get("gateways4", [])
            bad_gateways = [g for g in gateways if not any(ipaddress.IPv4Address(g) in n for n in networks)]
            if bad_gateways or not gateways:
                problems.append(Problem(
                    "static_invalid", f"{name} has an invalid static IPv4 configuration", "Critical",
                    f"DHCP is disabled on {name} and its static configuration is inconsistent: " +
                    ("no default gateway is set." if not gateways else
                     f"gateway {', '.join(bad_gateways)} is outside the configured subnet."),
                    "Traffic cannot be routed beyond the local network.", name, identity,
                    [f"Address {e['address']}/{e['prefix']}" for e in usable] + [f"Gateways: {gateways or 'none'}"],
                    ["restore_dhcp"]))
            else:
                problems.append(Problem(
                    "static_config", f"{name} uses a static IPv4 configuration", "Information",
                    f"DHCP is disabled on {name}. This is often intentional (servers, labs, some ISPs).",
                    "No impact detected. Network Guardian will not change it without your approval.", name, identity,
                    [f"Address {e['address']}/{e['prefix']}" for e in usable] + [f"Gateway {', '.join(gateways)}"],
                    ["restore_dhcp"] if ipv4 is False else []))
        if usable and not static and not adapter.get("gateways4"):
            problems.append(Problem(
                "gateway_missing", f"{name} has no default gateway", "Critical",
                f"{name} received an address but no default gateway.",
                "Only devices on the local network are reachable.", name, identity,
                [f"Address {usable[0]['address']}/{usable[0]['prefix']}"], ["renew_dhcp"]))

    # Default routes and persistent routes
    routes = state.get("routes", [])
    defaults = [route for route in routes if route.get("destination") in {"0.0.0.0/0", "::/0"}]
    for route in routes:
        adapter = by_id.get(route.get("interface"))
        if not route.get("persistent"):
            continue
        down = adapter is None or not adapter.get("up")
        if route.get("destination") in {"0.0.0.0/0", "::/0"} and down:
            label = adapter.get("name") if adapter else "a removed adapter"
            kind = adapter.get("kind") if adapter else "unknown"
            problems.append(Problem(
                "stale_default_route", f"Stale persistent default route via {label}", "Warning",
                f"A persistent default route ({route['destination']} via {route.get('next_hop')}) points to {label}, "
                "which is disconnected" + (" (VPN adapter)" if kind == "vpn" else "") + ".",
                "Windows may try to send internet traffic to an adapter that is not connected.",
                label, route.get("interface", ""), [json.dumps(route)], ["remove_route"]))
    active_defaults = sorted([route for route in defaults if not route.get("persistent") and route.get("destination") == "0.0.0.0/0"],
                             key=lambda route: (route.get("metric", 0) + (by_id.get(route.get("interface"), {}).get("metric4") or 0)))
    if active_defaults:
        preferred = by_id.get(active_defaults[0].get("interface"), {})
        if preferred.get("kind") == "vpn":
            failing = ipv4 is False or https is False
            problems.append(Problem(
                "vpn_default_route", f"Internet traffic is routed through VPN adapter {preferred.get('name')}",
                "Warning" if failing else "Information",
                "The VPN adapter currently has the preferred default route. This is normal while a full-tunnel VPN is connected.",
                "Connectivity tests are failing; the VPN connection may be broken." if failing else
                "No impact detected. Intentional VPN configurations are preserved.",
                preferred.get("name", ""), preferred.get("id", ""),
                [f"Route metric {active_defaults[0].get('metric')} + interface metric {preferred.get('metric4')}"]))

    # Connectivity combinations (ICMP is never used here)
    if ipv4 is False and ipv6 is True:
        problems.append(Problem("ipv4_failure", "IPv4 connectivity is failing while IPv6 works", "Critical",
                                "Direct IPv4 connections to public resolvers on port 443 failed, but IPv6 connections succeeded.",
                                "IPv4-only websites, games and services will not work.",
                                repairs=["renew_dhcp"] if connected else []))
    if ipv6 is False and ipv4 is True:
        problems.append(Problem("ipv6_unavailable", "IPv6 connectivity is unavailable", "Information",
                                "IPv6 connections failed while IPv4 works. Many networks do not provide IPv6.",
                                "Usually no visible impact. Network Guardian never disables IPv6 automatically."))
    if ipv4 is False and ipv6 is not True and connected:
        problems.append(Problem("no_connectivity", "No internet connectivity", "Critical",
                                "Neither IPv4 nor IPv6 connections to public services succeeded.",
                                "Websites and online services are unreachable.",
                                repairs=["renew_dhcp", "flush_dns"] + (["reset_winsock", "reset_tcpip"]
                                         if not any(p.repairs for p in problems) else [])))
    if dns is False and (ipv4 or ipv6):
        static_dns = [a for a in connected if a.get("dns_static")]
        problems.append(Problem("dns_failure", "DNS resolution is failing", "Critical",
                                "Direct connections work, but names such as www.microsoft.com could not be resolved.",
                                "Websites fail to load by name even though the internet connection works.",
                                static_dns[0]["name"] if static_dns else "", static_dns[0]["id"] if static_dns else "",
                                [f"{a['name']} DNS: {', '.join(a.get('dns') or ['none'])}" for a in connected],
                                ["flush_dns"] + (["dns_automatic"] if static_dns else [])))
    proxy = state.get("proxy") or {}
    if https is False and (ipv4 or ipv6) and dns is not False:
        problems.append(Problem("https_failure", "HTTPS connections are failing", "Critical",
                                "TCP connections succeed but HTTPS requests fail. Common causes are a proxy, TLS "
                                "inspection software or an incorrect system clock.",
                                "Secure websites and updates fail.",
                                evidence=[f"Proxy enabled: {proxy.get('enabled')} {proxy.get('server', '')}".strip()]))
    if proxy.get("enabled") or proxy.get("auto_config"):
        problems.append(Problem("proxy_configured", "A proxy server is configured", "Warning" if https is False else "Information",
                                f"Internet traffic is sent through {proxy.get('server') or proxy.get('auto_config')}.",
                                "If you did not set this up, it may be unwanted software intercepting traffic.",
                                evidence=[json.dumps(proxy)]))
    if gateway is None and connected and any(a.get("gateways4") for a in connected):
        problems.append(Problem("gateway_unknown", "Gateway reachability could not be confirmed", "Information",
                                "The router did not answer local probes. Many routers ignore them.",
                                "Not evidence of a fault on its own."))
    return problems


# ─── Repairs ─────────────────────────────────────────────────────────────────

REPAIRS = {
    "flush_dns": {"title": "Flush DNS cache", "capability": "Non-Recoverable", "risk": "Low", "engine": False,
                  "explanation": "Clears cached name lookups so fresh answers are fetched. The cache rebuilds automatically.",
                  "platforms": {"win32", "linux"}},
    "renew_dhcp": {"title": "Renew DHCP lease", "capability": "Non-Recoverable", "risk": "Medium", "engine": False,
                   "explanation": "Asks the DHCP server for a new IPv4 lease on the affected adapter. Configuration is not "
                                  "changed; the connection drops for a few seconds and the address may change.",
                   "platforms": {"win32"}},
    "restore_dhcp": {"title": "Switch adapter to automatic (DHCP) IPv4", "capability": "Fully Recoverable", "risk": "High",
                     "engine": True, "handler": "network.ipv4.v1",
                     "explanation": "Replaces the static IPv4 address and gateway with automatic configuration. The "
                                    "previous static configuration is captured and can be restored from Recovery Centre.",
                     "platforms": {"win32"}},
    "remove_route": {"title": "Remove stale persistent route", "capability": "Fully Recoverable", "risk": "High",
                     "engine": True, "handler": "network.route.v1",
                     "explanation": "Removes the inspected persistent route only. It is captured and can be recreated "
                                    "from Recovery Centre.", "platforms": {"win32"}},
    "dns_automatic": {"title": "Use automatic DNS servers", "capability": "Fully Recoverable", "risk": "High",
                      "engine": True, "handler": "network.dns.v1",
                      "explanation": "Replaces manually configured IPv4 DNS servers with the ones provided by DHCP. "
                                     "The previous servers are captured for rollback.", "platforms": {"win32"}},
    "reset_winsock": {"title": "Reset Winsock catalog", "capability": "Non-Recoverable", "risk": "High", "engine": False,
                      "explanation": "Resets the Winsock catalog. Offered only when narrower repairs do not apply. "
                                     "Some VPN, firewall or antivirus components may need to be reinstalled. Restart required.",
                      "platforms": {"win32"}},
    "reset_tcpip": {"title": "Reset TCP/IP configuration", "capability": "Non-Recoverable", "risk": "High", "engine": False,
                    "explanation": "Rewrites TCP/IP registry settings to defaults. Static IP settings and some tuning will "
                                   "be lost. Offered only when narrower repairs do not apply. Restart required.",
                    "platforms": {"win32"}},
}


@dataclass
class RepairPlan:
    repair: str
    title: str
    problem: str
    adapter: str
    adapter_id: str
    explanation: str
    capability: str
    risk: str
    current: dict
    proposed: dict
    supported: bool
    reason: str = ""

    def data(self):
        return asdict(self)


def plan_repairs(state: dict, problems: list[Problem], platform: str | None = None) -> list[RepairPlan]:
    platform = platform or state.get("platform") or sys.platform
    adapters = {adapter.get("id"): adapter for adapter in state.get("adapters", [])}
    plans, seen = [], set()
    for problem in problems:
        for repair in problem.repairs:
            spec = REPAIRS[repair]
            adapter = adapters.get(problem.adapter_id, {})
            current, proposed = {}, {}
            if repair in {"restore_dhcp", "renew_dhcp"}:
                current = {"dhcp": adapter.get("dhcp_ipv4"), "addresses": adapter.get("ipv4", []),
                           "gateways": adapter.get("gateways4", [])}
                proposed = {"dhcp": True} if repair == "restore_dhcp" else {"action": "Request a new lease"}
            elif repair == "dns_automatic":
                current = {"dns_servers": adapter.get("dns", []), "source": "static"}
                proposed = {"source": "dhcp"}
            elif repair == "remove_route":
                route = json.loads(problem.evidence[0]) if problem.evidence else {}
                current = {"route": route}
                proposed = {"route": "removed"}
            key = (repair, problem.adapter_id if repair != "remove_route" else json.dumps(current, sort_keys=True))
            if key in seen:
                continue
            seen.add(key)
            supported = platform in spec["platforms"]
            plans.append(RepairPlan(repair, spec["title"], problem.title, problem.adapter, problem.adapter_id,
                                    spec["explanation"], spec["capability"], spec["risk"], current, proposed, supported,
                                    "" if supported else "Not available on this operating system"))
    return plans


def operation_for(plan: RepairPlan):
    """Recovery-engine operation for configuration-changing repairs."""
    from src.core.recovery.models import Operation
    if plan.repair == "restore_dhcp":
        return Operation("network.ipv4.v1", {"interface": plan.adapter_id}, {"dhcp": True},
                         f"Switch {plan.adapter} IPv4 to DHCP")
    if plan.repair == "dns_automatic":
        return Operation("network.dns.v1", {"interface": plan.adapter_id}, {"source": "dhcp", "servers": []},
                         f"Use automatic DNS on {plan.adapter}")
    if plan.repair == "remove_route":
        route = plan.current["route"]
        return Operation("network.route.v1", {"interface": route["interface"], "destination": route["destination"],
                                              "next_hop": route["next_hop"]}, {"exists": False},
                         f"Remove persistent route {route['destination']} via {route['next_hop']}")
    return None


def _command(plan: RepairPlan, platform: str) -> list[str]:
    if plan.repair == "flush_dns":
        if platform == "win32":
            return ["ipconfig", "/flushdns"]
        if shutil.which("resolvectl"):
            return ["resolvectl", "flush-caches"]
        raise RuntimeError("No supported DNS cache service (systemd-resolved) was found")
    if plan.repair == "renew_dhcp":
        return ["ipconfig", "/renew", plan.adapter] if plan.adapter else ["ipconfig", "/renew"]
    if plan.repair == "reset_winsock":
        return ["netsh", "winsock", "reset"]
    if plan.repair == "reset_tcpip":
        return ["netsh", "int", "ip", "reset"]
    raise RuntimeError("Unknown repair")


class RepairCentre:
    """Executes approved repairs and verifies the result.  Injected pieces make it testable."""

    def __init__(self, *, engine_provider=None, probe=None, collector=collect_state, runner=subprocess.run,
                 platform: str | None = None):
        if engine_provider is None:
            from src.core.recovery.integration import get_engine
            engine_provider = get_engine
        self.engine_provider = engine_provider
        self.probe = probe or ConnectivityProbe()
        self.collector = collector
        self.runner = runner
        self.platform = platform or sys.platform

    def scan(self) -> dict:
        state = self.collector()
        tests = self.probe.run(state)
        problems = diagnose(state, tests)
        plans = plan_repairs(state, problems, self.platform)
        return {"state": state, "tests": [test.data() for test in tests], "problems": [p.data() for p in problems],
                "repairs": [plan.data() for plan in plans]}

    def _journal(self, operation, **fields):
        try:
            return self.engine_provider().record_activity("network", operation, **fields)
        except Exception as error:
            logger.warning("Network operation could not be journalled: %s", error)
            return None

    def execute(self, plan_data: dict, *, approved: bool) -> dict:
        """Run one approved repair, then verify connectivity independently."""
        plan = RepairPlan(**plan_data)
        if not approved:
            raise RuntimeError("Repairs require explicit approval")
        if not plan.supported:
            raise RuntimeError(plan.reason or "This repair is not supported here")
        before_state = self.collector()
        before_tests = [test.data() for test in self.probe.run(before_state)]
        outcome = {"repair": plan.repair, "title": plan.title, "adapter": plan.adapter, "executed": False,
                   "execution": "", "transaction_id": "", "snapshot": "", "rollback": None, "errors": [], "warnings": []}
        operation = operation_for(plan)
        if operation is not None:
            # Snapshot, approval preview, execution, configuration verification and rollback are all
            # handled by the existing Security Rollback & Recovery engine.
            engine = self.engine_provider()
            result = engine.run(f"Network Guardian: {plan.title}", [operation], profile="network-guardian")
            outcome["transaction_id"] = result.transaction_id
            outcome["execution"] = result.message
            outcome["executed"] = result.status in {"Completed", "Recovered", "Partial Recovery", "Pending Reboot"}
            outcome["configuration_verified"] = result.status == "Completed"
            if result.status in {"Recovered", "Partial Recovery"}:
                outcome["rollback"] = {"status": result.status, "message": result.message}
            if result.status == "Cancelled":
                outcome["warnings"].append("Cancelled before any change was made")
            try:
                outcome["snapshot"] = engine.details(result.transaction_id)["transaction"]["snapshot"]
            except Exception:
                pass
        else:
            command = _command(plan, self.platform)
            try:
                completed = self.runner(command, capture_output=True, text=True, timeout=120, creationflags=NO_WINDOW)
                outcome["executed"] = True
                outcome["execution"] = f"{' '.join(command)} exited with {completed.returncode}"
                outcome["exit_code"] = completed.returncode
                if completed.returncode:
                    outcome["errors"].append((completed.stderr or completed.stdout or "").strip()[:500])
            except Exception as error:
                outcome["errors"].append(str(error))
            outcome["configuration_verified"] = None  # Non-configuration repairs are judged by connectivity only.
            if plan.repair in {"reset_winsock", "reset_tcpip"}:
                outcome["warnings"].append("Restart Windows to complete this reset. Connectivity is re-tested after restart.")
        after_state = self.collector()
        after_tests = [test.data() for test in self.probe.run(after_state)]
        outcome["verification"] = after_tests
        outcome["before"] = before_tests
        failed_after = [test["name"] for test in after_tests if test["passed"] is False]
        improved = sum(test["passed"] is True for test in after_tests) - sum(test["passed"] is True for test in before_tests)
        if not outcome["executed"] or outcome["errors"]:
            result_label = "Failed"
        elif outcome.get("rollback"):
            result_label = "Failed"
        elif failed_after:
            result_label = "Completed with Warnings"
        else:
            result_label = "Succeeded"
        outcome["result"] = result_label
        outcome["connectivity_improved"] = improved > 0
        outcome["summary"] = ("All connectivity tests passed after the repair." if not failed_after else
                              "Still failing after the repair: " + ", ".join(failed_after))
        self._journal(f"Network Guardian: {plan.title}", result=result_label,
                      previous_state={"adapter": plan.adapter, "configuration": plan.current,
                                      "connectivity": before_tests},
                      requested_changes={"problem": plan.problem, "proposed": plan.proposed,
                                         "capability": plan.capability, "approved": True},
                      execution=outcome["execution"], verification=after_tests, snapshot=outcome["snapshot"],
                      transaction_id=outcome["transaction_id"], rollback=outcome["rollback"],
                      errors=outcome["errors"], warnings=outcome["warnings"])
        return outcome

    def record_scan(self, scan: dict) -> None:
        problems = [p for p in scan.get("problems", []) if p["severity"] != "Information"]
        self._journal("Network Guardian scan", result="Information",
                      previous_state={"adapters": [{k: a.get(k) for k in ("name", "kind", "status", "dhcp_ipv4", "ipv4",
                                                                          "gateways4", "dns", "metric4")}
                                                   for a in scan.get("state", {}).get("adapters", [])],
                                      "routes": scan.get("state", {}).get("routes", []),
                                      "proxy": scan.get("state", {}).get("proxy", {})},
                      verification=scan.get("tests"), details={"problems": [p["title"] for p in problems]})
