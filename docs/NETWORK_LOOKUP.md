# Network information lookup

The intermittent blank public IP/ISP/location results were reproduced with the
original `ipapi.co/json/` service returning HTTP 429 (rate limited). The old
lookup depended on that one service and silently returned `N/A` on failure.

The replacement uses independent HTTPS services for public IP and geolocation:

- IP discovery: ipify, with AWS CheckIP as fallback. Geolocation services can
  also discover the public IP if both IP-only services fail.
- ISP/location: ipwho.is, with ipapi.co as fallback. Metadata is queried for the
  verified public IP; mismatched responses are rejected.
- A public IP remains visible when only ISP/location fails. The local interface
  address is collected separately, including when internet lookup is unavailable.
- Complete ISP/location data is cached in memory for five minutes. Every refresh
  still checks the public IP. Changing that address, including a VPN change,
  prevents reuse of the previous network's metadata.
- During provider failures, metadata up to one hour old may be shown only for
  the same freshly verified public IP, with a last-verified notice and timestamp.
  An unverified old public IP is never presented as current.
- Requests use HTTPS, verified certificates and the user's proxy configuration.
  HTTP errors, rate limits, invalid JSON, oversized bodies and address mismatches
  trigger fallback. Request timeouts and a shared lookup budget limit attempts.
  The OS resolver can still affect DNS resolution time.

The existing Network page retains its design. A status message explains partial
results and cache use; its tooltip contains safe provider error categories and
the ISP/location lookup timestamp. Refreshing cannot start overlapping IP workers,
and a late response from an earlier request cannot replace a newer result.
Remote field values are displayed as plain text. The application does not persist
the IP/location cache to disk or alter network configuration.

## Verification

A live lookup returned public IP, ISP and location successfully; a second lookup
verified the public IP again and reused the matching metadata cache. The test
transcript recorded availability/status only, without printing address/location
values. All regression HTTP responses are simulated.

Full suite: **248 tests run; 247 passed, one optional screenshot test skipped**.
Coverage includes rate limits, timeouts, offline operation, IPv6, malformed data,
TLS/proxy failures, VPN/public-IP changes, stale metadata handling, request limits,
socket cleanup, worker exceptions, overlapping refreshes and stale UI replies.
The syntax/undefined-name scan and `git diff --check` passed.

IDE analysis: **working**, five source files submitted:

```text
src/core/ip_intelligence.py
src/core/network_tools.py
src/gui/main_window.py
tests/test_ip_intelligence.py
tests/test_gui_workspace.py
```

Diagnostics fixed: validation helper argument typing and response-fixture method
signature consistency. Final result: **incomplete / remaining diagnostics**.
`main_window.py` timed out including an isolated retry; the IDE omits some clean
files from batch results. Existing Qt test-stub argument warnings remain in
unrelated keyboard/screenshot tests. Inspections were not disabled; no commit
was prepared or created.
