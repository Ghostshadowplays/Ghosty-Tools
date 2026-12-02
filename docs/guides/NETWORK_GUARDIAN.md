# Network Guardian Guide

**Network → Open Network Guardian** diagnoses and safely repairs network configuration problems.

## Scan

Network Guardian reads (without changing anything):

* adapters, their status and type (physical, VPN or virtual), IPv4 and IPv6 addresses, DHCP state, DNS servers and
  interface metrics;
* active and persistent IPv4 and IPv6 default routes and other persistent routes;
* Internet Explorer/WinINet and WinHTTP proxy settings.

It then runs **real connectivity tests**:

| Test | How |
|---|---|
| IPv4 | TCP connection to public resolvers (1.1.1.1, 8.8.8.8, 9.9.9.9) on port 443 |
| IPv6 | TCP connection to their IPv6 addresses on port 443 |
| DNS | Name resolution of well-known hosts |
| HTTPS | A real HTTPS request with certificate validation |
| Default gateway | Neighbour table, then a TCP probe. Silent routers are reported as *inconclusive*, not failed. |

ICMP ping is never used as proof that the internet is down.

## Problems it detects

APIPA (169.254.x.x) addresses, missing IPv4 addresses, DHCP disabled with an invalid static configuration, missing
or off-subnet gateways, stale persistent default routes (including ones left by disconnected VPN adapters), VPN
adapters holding the preferred default route, IPv4 failing while IPv6 works (and the reverse), DNS failures, HTTPS
failures and unexpected proxies. Each problem shows the affected adapter, the evidence and the potential impact.

## Repairs

Repairs are only offered for detected problems, and you choose them with checkboxes. Each one shows the affected
adapter, the **current configuration**, the **proposed configuration** and its recovery classification.

| Repair | Classification | How it runs |
|---|---|---|
| Switch adapter to automatic (DHCP) IPv4 | Fully Recoverable | Recovery engine (`network.ipv4.v1`) |
| Use automatic DNS servers | Fully Recoverable | Recovery engine (`network.dns.v1`) |
| Remove stale persistent route | Fully Recoverable | Recovery engine (`network.route.v1`) |
| Flush DNS cache | Non-Recoverable (cache rebuilds itself) | Command |
| Renew DHCP lease | Non-Recoverable (address may change) | Command |
| Reset Winsock / Reset TCP/IP | Non-Recoverable, restart required | Command. Only offered when narrower repairs do not apply. |

Configuration repairs follow the Security Rollback & Recovery framework: capture state, create a snapshot, classify,
get your approval, execute, verify the configuration, confirm connectivity with the existing connectivity watchdog,
log, and keep rollback available in Recovery Centre.

After **every** repair, all connectivity tests run again and their pass/fail results are shown. A repair counts as
successful only if the tests pass afterwards.

## Safety rules

* IPv6 is never disabled automatically.
* VPN software is never disabled or uninstalled. VPN routes are only flagged when the VPN adapter is disconnected or
  connectivity is failing, and you can inspect a route before removing it.
* Intentional static configurations are shown as information and are never changed without your approval.
* Snapshots store adapter identifiers, addresses, gateways, DHCP state, DNS servers and routes. Proxy and VPN
  credentials are never stored.

Every scan and repair is recorded in the Operation Journal.

## Limitations

The IPv4 and route recovery handlers are tested with simulated backends only and still need validation on
disposable Windows machines. Linux and macOS support is limited (see the [compatibility matrix](COMPATIBILITY.md)).
