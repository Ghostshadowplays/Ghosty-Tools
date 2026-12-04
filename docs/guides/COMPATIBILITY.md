# Platform Compatibility Matrix

This matrix describes what Ghosty Tools actually does on each operating system. Where a feature is limited, the
limitation is stated rather than hidden. "Tested" means automated tests in this repository; features marked
*unvalidated on live systems* have only been exercised with simulated backends.

Supported operating systems: **Windows 10 and 11** (primary platform), **Linux** desktop distributions with
X11 or Wayland, and **macOS** (limited).

| Feature | Windows | Linux | macOS |
|---|---|---|---|
| Dashboard monitoring (CPU, RAM, disk) | ✅ Full | ✅ Full | ✅ Full |
| System Health Score (category breakdown) | ✅ Full | ✅ Pending restart detected on Debian/Ubuntu (`/var/run/reboot-required`) | ⚠️ Pending restart not detected |
| Security Scanner | ✅ 11 checks + local accounts | ✅ 5 checks (ufw, SSH, root login, sudo, permissions) | ⚠️ Linux checks run; most do not apply to macOS |
| Security recommendations with one-click fix | ✅ Through the recovery engine | ⚠️ `ufw enable` only (manual recovery) | ❌ Not available |
| Recovery Centre and recovery engine | ✅ Full | ⚠️ Storage, journal and health checks only; there are no Linux change handlers | ⚠️ Same as Linux |
| Security Operation Journal | ✅ Full | ✅ Full | ✅ Full |
| ShadowKeys vault, authenticator, portable recovery | ✅ Full | ✅ Full (needs `xclip` or `xsel` for clipboard) | ✅ Full |
| Vault auto-lock and safe clipboard clearing | ✅ Full | ✅ Full | ✅ Full |
| Network Guardian diagnostics | ✅ Adapters, DHCP, DNS, routes (active and persistent), proxy | ⚠️ Uses `ip -j` when it is installed; persistent routes are approximated by `proto static` | ⚠️ Interface addresses and connectivity tests only |
| Network Guardian repairs | ✅ DHCP renew/restore, automatic DNS, route removal, DNS flush, Winsock/TCP-IP reset | ⚠️ DNS flush (systemd-resolved) only | ❌ Diagnostics only |
| Full System Maintenance | ✅ 8 phases, recovery-backed settings | ⚠️ APT systems only; other distributions report "nothing changed" | ⚠️ Volume verification and Homebrew cleanup |
| Debloat, registry tweaks, Tidy Desktop, Game Analyzer, Event Viewer | ✅ | ❌ Hidden or platform notice | ❌ Hidden or platform notice |
| System update check | ✅ Windows Update | ⚠️ APT only, reads the local package index | ✅ macOS Software Update listing. Install through System Settings. |
| Quick Cleanup / Deep Cleanup | ✅ Available with an operation preview | ⚠️ Review cleanup steps in Full System Maintenance | ⚠️ Review Homebrew cleanup in Full System Maintenance if Homebrew is available |
| Windows Services panel | ✅ Available | ❌ Hidden | ❌ Hidden |
| LibreHardwareMonitor sensors | ✅ | ❌ | ❌ |
| Startup manager | ✅ Registry Run key | ✅ `.desktop` autostart | ❌ |

## Permissions

* **Windows:** Ghosty Tools starts as a standard user. Changes to `HKLM`, services, firewall, network
  configuration and maintenance commands such as SFC and DISM need **Elevate** (administrator). The recovery
  engine refuses to start a change that needs administrator rights when they are missing, so nothing is left half
  applied.
* **Linux:** maintenance and some security checks need `sudo`. When a command is missing or permission is
  denied, the step is reported as failed or unavailable. It is never reported as successful.
* **macOS:** commands that need `sudo` are not run automatically.

## Native builds

The PR and release workflows build on their target operating systems and render the packaged Dashboard
and User Guide with Qt’s offscreen plugin. The smoke check runs no maintenance or network requests.

- **Linux x64:** on Linux, run `bash build_linux.sh` to build and check the standalone binary. The CI
  Debian package also installs an application-menu launcher and icon.
- **macOS arm64:** on an Apple Silicon Mac, use a native Python environment, install
  `requirements.txt` and PyInstaller, then run `python -m PyInstaller ghosty_tools.spec --clean --noconfirm`.
  Check the output with `QT_QPA_PLATFORM=offscreen dist/GhostyTools --ui-smoke-test`.
  The published artifact is a standalone executable.

## Known limitations

* The new Windows recovery handlers for network IPv4 configuration (`network.ipv4.v1`) and persistent routes
  (`network.route.v1`) are covered by simulated tests only. They have not yet been validated on disposable Windows
  machines. See [Recovery implementation status](../RECOVERY_IMPLEMENTATION_STATUS.md).
* The Linux and macOS maintenance plans are intentionally small. Only operations that Ghosty Tools can verify are
  included.
