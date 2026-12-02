"""Recovery handlers for Network Guardian repairs (Windows).

Two allowlisted handlers extend the existing framework:

* ``network.ipv4.v1`` – switch one adapter's IPv4 configuration between DHCP
  and a validated static configuration, capturing the previous addresses,
  prefix lengths, gateways and DHCP state so it can be restored and verified.
* ``network.route.v1`` – remove one specific, user-inspected route (for
  example a stale persistent default route left by a VPN) and recreate it on
  rollback.

Values reach PowerShell only as JSON data.  These handlers have unit tests
with a simulated backend; they have not yet been validated against live
Windows network stacks (see docs/RECOVERY_IMPLEMENTATION_STATUS.md).
"""

from __future__ import annotations

import ipaddress
import uuid

from .models import Capability, Handler, RecoveryError, Risk, require_transaction


def _guid(value) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError) as error:
        raise RecoveryError("Invalid network interface identity") from error


def validate_static(config: dict) -> None:
    """A static IPv4 configuration must be internally consistent before it is applied."""
    addresses = config.get("addresses")
    if not isinstance(addresses, list) or not 1 <= len(addresses) <= 8:
        raise RecoveryError("A static configuration needs between one and eight IPv4 addresses")
    networks = []
    for entry in addresses:
        if not isinstance(entry, dict) or set(entry) != {"address", "prefix"}:
            raise RecoveryError("Invalid IPv4 address entry")
        prefix = entry["prefix"]
        if not isinstance(prefix, int) or isinstance(prefix, bool) or not 1 <= prefix <= 32:
            raise RecoveryError("Invalid IPv4 prefix length")
        address = ipaddress.IPv4Address(entry["address"])
        if address.is_loopback or address.is_multicast or address.is_unspecified or address.is_link_local:
            raise RecoveryError("Loopback, multicast, unspecified and APIPA addresses cannot be configured")
        networks.append(ipaddress.IPv4Interface(f"{address}/{prefix}").network)
    gateways = config.get("gateways", [])
    if not isinstance(gateways, list) or len(gateways) > 4:
        raise RecoveryError("Invalid default gateway list")
    for gateway in gateways:
        value = ipaddress.IPv4Address(gateway)
        if not any(value in network for network in networks):
            raise RecoveryError(f"Gateway {value} is not on the same subnet as the configured address")


class NetworkBackend:
    """Read/write primitives; every write requires an active recovery transaction."""

    def __init__(self, windows_backend):
        self.windows = windows_backend

    def ipv4_read(self, interface: str) -> dict:
        return self.windows.ps(r"""
        $a=Get-NetAdapter | Where-Object {$_.InterfaceGuid.ToString() -eq $p.interface};
        if (!$a) {throw 'Network interface is unavailable'};
        $i=Get-NetIPInterface -InterfaceIndex $a.ifIndex -AddressFamily IPv4;
        $addresses=@(Get-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
          Where-Object {$_.PrefixOrigin -eq 'Manual'} | Sort-Object IPAddress |
          ForEach-Object {@{address=$_.IPAddress;prefix=[int]$_.PrefixLength}});
        $gateways=@(Get-NetRoute -InterfaceIndex $a.ifIndex -DestinationPrefix '0.0.0.0/0' -PolicyStore PersistentStore -ErrorAction SilentlyContinue |
          Sort-Object NextHop | ForEach-Object {$_.NextHop});
        @{interface=$p.interface; name=$a.Name; dhcp=($i.Dhcp -eq 'Enabled'); addresses=$addresses; gateways=$gateways} |
          ConvertTo-Json -Depth 5 -Compress
        """, {"interface": interface})

    def ipv4_write(self, interface: str, state: dict) -> None:
        require_transaction()
        self.windows.ps(r"""
        $a=Get-NetAdapter | Where-Object {$_.InterfaceGuid.ToString() -eq $p.interface};
        if (!$a) {throw 'Network interface is unavailable'};
        Get-NetRoute -InterfaceIndex $a.ifIndex -DestinationPrefix '0.0.0.0/0' -PolicyStore PersistentStore -ErrorAction SilentlyContinue |
          Remove-NetRoute -Confirm:$false -ErrorAction SilentlyContinue;
        Get-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
          Where-Object {$_.PrefixOrigin -eq 'Manual'} | Remove-NetIPAddress -Confirm:$false;
        if ($p.state.dhcp) {
          Set-NetIPInterface -InterfaceIndex $a.ifIndex -AddressFamily IPv4 -Dhcp Enabled;
          ipconfig /renew "$($a.Name)" | Out-Null
        } else {
          Set-NetIPInterface -InterfaceIndex $a.ifIndex -AddressFamily IPv4 -Dhcp Disabled;
          foreach ($entry in @($p.state.addresses)) {
            New-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4 -IPAddress $entry.address -PrefixLength $entry.prefix | Out-Null
          };
          foreach ($gateway in @($p.state.gateways)) {
            New-NetRoute -InterfaceIndex $a.ifIndex -DestinationPrefix '0.0.0.0/0' -NextHop $gateway | Out-Null
          }
        }
        """, {"interface": interface, "state": state}, timeout=90, mutating=True)

    def route_read(self, target: dict) -> dict:
        return self.windows.ps(r"""
        $a=Get-NetAdapter -IncludeHidden | Where-Object {$_.InterfaceGuid.ToString() -eq $p.interface};
        $index=$(if ($a) {$a.ifIndex} else {-1});
        $r=@(Get-NetRoute -PolicyStore PersistentStore -DestinationPrefix $p.destination -ErrorAction SilentlyContinue |
          Where-Object {$_.NextHop -eq $p.next_hop -and $_.InterfaceIndex -eq $index});
        if ($r.Count -eq 0) {@{exists=$false} | ConvertTo-Json -Compress; exit};
        @{exists=$true; metric=[int]$r[0].RouteMetric} | ConvertTo-Json -Compress
        """, target)

    def route_write(self, target: dict, state: dict) -> None:
        require_transaction()
        self.windows.ps(r"""
        $a=Get-NetAdapter -IncludeHidden | Where-Object {$_.InterfaceGuid.ToString() -eq $p.target.interface};
        if (!$a) {throw 'The route interface is unavailable'};
        $existing=@(Get-NetRoute -PolicyStore PersistentStore -DestinationPrefix $p.target.destination -ErrorAction SilentlyContinue |
          Where-Object {$_.NextHop -eq $p.target.next_hop -and $_.InterfaceIndex -eq $a.ifIndex});
        if ($p.state.exists) {
          if ($existing.Count -eq 0) {
            New-NetRoute -InterfaceIndex $a.ifIndex -DestinationPrefix $p.target.destination -NextHop $p.target.next_hop `
              -RouteMetric $p.state.metric -PolicyStore PersistentStore | Out-Null
          }
        } else {
          Get-NetRoute -InterfaceIndex $a.ifIndex -DestinationPrefix $p.target.destination -ErrorAction SilentlyContinue |
            Where-Object {$_.NextHop -eq $p.target.next_hop} | Remove-NetRoute -Confirm:$false
        }
        """, {"target": target, "state": state}, mutating=True)


class IPv4ConfigHandler(Handler):
    risk = Risk.HIGH
    connectivity = True
    capability = Capability.FULL
    resource_group = "network.ipv4"

    def __init__(self, backend: NetworkBackend):
        self.backend = backend

    def resource_identity(self, target):
        return {"interface": _guid(target["interface"])}

    def validate(self, target, desired):
        if set(target) != {"interface"}:
            raise RecoveryError("Choose one specific network adapter")
        _guid(target["interface"])
        if not isinstance(desired, dict) or not isinstance(desired.get("dhcp"), bool):
            raise RecoveryError("Unsupported IPv4 configuration request")
        if desired["dhcp"]:
            if set(desired) != {"dhcp"}:
                raise RecoveryError("A DHCP request cannot include static values")
        else:
            if set(desired) != {"dhcp", "addresses", "gateways"}:
                raise RecoveryError("A static request needs addresses and gateways")
            validate_static(desired)

    def captured_capability(self, target, desired, original, declared):
        # Restoring DHCP cannot guarantee the same leased address; configuration is still restored.
        if original.get("dhcp") and desired.get("dhcp") is False:
            return Capability.PARTIAL
        return declared

    def capture(self, target):
        return self.backend.ipv4_read(target["interface"])

    def apply(self, target, desired):
        state = {"dhcp": True, "addresses": [], "gateways": []} if desired["dhcp"] else desired
        self.backend.ipv4_write(target["interface"], state)

    def restore(self, target, original):
        self.backend.ipv4_write(target["interface"], {"dhcp": original["dhcp"], "addresses": original["addresses"],
                                                      "gateways": original["gateways"]})

    def compare_state(self, state):
        if state.get("dhcp"):
            return {"dhcp": True}
        return {"dhcp": False, "addresses": sorted(state.get("addresses", []), key=lambda item: item["address"]),
                "gateways": sorted(state.get("gateways", []))}

    def verify(self, current, expected):
        return self.compare_state(current) == self.compare_state(
            expected if not expected.get("dhcp") else {"dhcp": True})

    def preview_state(self, state):
        return {key: state.get(key) for key in ("name", "dhcp", "addresses", "gateways")}


class RouteHandler(Handler):
    risk = Risk.HIGH
    connectivity = True
    capability = Capability.FULL
    resource_group = "network.route"

    def __init__(self, backend: NetworkBackend):
        self.backend = backend

    def resource_identity(self, target):
        return {"interface": _guid(target["interface"]), "destination": target["destination"],
                "next_hop": target["next_hop"]}

    def validate(self, target, desired):
        if set(target) != {"interface", "destination", "next_hop"}:
            raise RecoveryError("A route is identified by adapter, destination and next hop")
        _guid(target["interface"])
        try:
            network = ipaddress.ip_network(target["destination"], strict=True)
            hop = ipaddress.ip_address(target["next_hop"])
        except (ValueError, TypeError) as error:
            raise RecoveryError("Invalid route destination or next hop") from error
        if network.version != hop.version:
            raise RecoveryError("Route destination and next hop use different address families")
        if desired != {"exists": False}:
            raise RecoveryError("Network Guardian only removes inspected routes")

    def capture(self, target):
        return self.backend.route_read(target)

    def captured_capability(self, target, desired, original, declared):
        if not original.get("exists"):
            raise RecoveryError("The selected persistent route no longer exists; nothing to remove")
        return declared

    def apply(self, target, desired):
        self.backend.route_write(target, {"exists": False})

    def restore(self, target, original):
        self.backend.route_write(target, original)

    def compare_state(self, state):
        return {"exists": bool(state.get("exists")), **({"metric": state.get("metric")} if state.get("exists") else {})}

    def verify(self, current, expected):
        return bool(current.get("exists")) == bool(expected.get("exists"))


def network_handlers(windows_backend) -> dict:
    backend = NetworkBackend(windows_backend)
    return {"network.ipv4.v1": IPv4ConfigHandler(backend), "network.route.v1": RouteHandler(backend)}
