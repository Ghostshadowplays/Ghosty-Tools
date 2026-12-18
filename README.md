# 👻 Ghosty Tools
Official Website: [ghostyware.com](https://ghostyware.com)

[🚀 **Download Latest Release**](https://github.com/Ghostshadowplays/Ghosty-Tools/releases)

![Security & Quality Audit](https://github.com/Ghostshadowplays/Ghosty-Tools/actions/workflows/security-audit.yml/badge.svg)
[![Lint: flake8](https://img.shields.io/badge/lint-flake8-1f6feb?logo=python&logoColor=white)](https://github.com/Ghostshadowplays/Ghosty-Tools/actions/workflows/security-audit.yml)
[![Format: black](https://img.shields.io/badge/format-black-000000?logo=python&logoColor=white)](https://github.com/Ghostshadowplays/Ghosty-Tools/actions/workflows/security-audit.yml)
[![Types: mypy](https://img.shields.io/badge/types-mypy-2d2d2d?logo=python&logoColor=white)](https://github.com/Ghostshadowplays/Ghosty-Tools/actions/workflows/security-audit.yml)
[![Releases](https://img.shields.io/github/v/release/Ghostshadowplays/Ghosty-Tools?label=Latest%20Release&logo=github)](https://github.com/Ghostshadowplays/Ghosty-Tools/releases)

**The Professional All-in-One Cross-Platform Optimization & Security Suite**

Ghosty Tools is a high-performance, modular utility designed to secure and optimize your Windows, Linux, and macOS environments. Built with a focus on **Security First**, it combines system maintenance, security auditing, and professional-grade password management into a single, sleek interface.

<p align="center">
  <img src="docs/screenshots/ghosty-tools-tour.gif" alt="Ghosty Tools tour: welcome tour, Check my PC, Security scan, What's using my space, Apps and a game performance report" width="900">
</p>

<!-- whats-new:start -->
## 🆕 What's New in v8.0.24

### What's Changed
* build(deps): update cryptography requirement from >=50.0.2 to >=51.0.1 by @dependabot[bot] in https://github.com/Ghostshadowplays/Ghosty-Tools/pull/95
* build(deps): update anthropic requirement from >=2.17.0 to >=2.21.0 by @dependabot[bot] in https://github.com/Ghostshadowplays/Ghosty-Tools/pull/100
* build(deps): update zxing-cpp requirement from >=3.2.0.post1 to >=3.2.2 by @dependabot[bot] in https://github.com/Ghostshadowplays/Ghosty-Tools/pull/97
* build(deps): update pyotp requirement from >=2.12.2 to >=2.12.5 by @dependabot[bot] in https://github.com/Ghostshadowplays/Ghosty-Tools/pull/98


**Full Changelog**: https://github.com/Ghostshadowplays/Ghosty-Tools/compare/v8.0.23...v8.0.24

[Release details](https://github.com/Ghostshadowplays/Ghosty-Tools/releases/tag/v8.0.24) · [Release history](CHANGELOG.md)
<!-- whats-new:end -->

## ✨ Features

### 📊 Dashboard & System Overview
- **Live System Usage:** Real-time monitoring of CPU, RAM, and GPU utilisation with colour-coded health indicators.
- **System Health Score:** Transparent 0–100 score built from Security, Performance, Hardware & Storage and Maintenance categories, with fixed documented deductions, no double counting and per-category recommendations (**How is this scored?**). Optimisations applied do not raise the score; only measured state does.
- **Live System Alerts:** Dynamic alerts for high memory, low disk, pending reboots, and update availability — auto-refreshed every 60 seconds.
- **Recent Activity:** Persistent log of recent app actions shown on the Dashboard.
- **System Specifications:** Detailed hardware information (CPU, GPU, RAM, Motherboard) — cross-platform.
- **Battery & Disk Health:** Real-time health status monitoring for battery and system drives.
- **Quick Actions:** One-click shortcuts for common tasks, platform-aware (Windows Update / macOS Update / APT).

### 🌐 Network Hub
- **Network Speed Test:** Integrated speed test with persistent history of the last 3 results.
- **IP Intelligence:** Display local/public IP, ISP details, and geographic location.
- **DNS Benchmarker:** Compare response times of major DNS providers to find the fastest one.
- **Port Scanner:** Check for open ports to identify potential security exposure.
- **Network Guardian:** Diagnoses IPv4/IPv6, DHCP, APIPA, gateway, DNS, HTTPS, proxy, routing and VPN-route problems using real connection tests, then offers explained, approved and verified repairs. Configuration repairs are recoverable. See the [Network Guardian guide](docs/guides/NETWORK_GUARDIAN.md).

### 🔧 System Maintenance & Advanced Tools
- **Full System Maintenance:** A dedicated GhostyWare maintenance window covering repair, cleanup, registry and task repair, services, network, disk, performance and final verification. You review the plan first (broad or irreversible steps are opt-in), progress reflects finished steps, every step is verified, settings changes are recovery-backed, and the completion screen separates verified, unverified, failed and skipped work. See the [maintenance guide](docs/guides/FULL_SYSTEM_MAINTENANCE.md).
- **Hosts File Editor:** Safe GUI for managing system-level domain mapping and telemetry blocking.
- **DNS Flush & Network Repair:** Quickly clear DNS cache or run a full network repair sequence.
- **Windows Updates:** Check for and initiate Windows Update installations.
- **Restore Points:** Create system restore points before making major changes.

### 🛡️ Privacy & Security
- **Privacy Audit:** Scans for privacy-invasive settings and helps disable them.
- **Browser Privacy Cleaner:** Clear cookies, cache, and history across Chrome, Firefox, Edge, and Safari.
- **File Shredder:** Overwrite and delete selected files with tracked, non-recoverable operations. Physical erasure on SSDs, snapshots and external copies cannot be guaranteed.
- **Vulnerability Scanner:** Checks Windows Defender, Firewall, UAC, SMBv1, RDP exposure, Windows Update status, autorun entries, BitLocker, Guest account, and open ports (11 checks on Windows, 5 on Linux). Every finding explains its severity (Critical to Informational), why it matters, the detected configuration, the recommended action, and whether Ghosty Tools can fix it reversibly. Passing and unavailable checks are never reported as vulnerabilities. See the [scanner guide](docs/guides/SECURITY_SCANNER.md).
- **Recovery Centre:** Every system change is snapshotted, previewed, verified and journalled, with rollback, a snapshot inventory that detects corrupted or missing snapshots, a Recovery Engine Health Monitor with a self-test, and a tamper-evident Security Operation Journal. See the [Recovery Centre guide](docs/guides/RECOVERY_CENTRE.md).

### 🖥️ Hardware & Sensors
- **Live Sensor Data:** Real-time CPU/GPU temperatures, fan speeds, and voltages via LibreHardwareMonitor.
- **One-click LHM Setup:** Install LibreHardwareMonitor via `winget`, auto-configure its web server, and launch it minimised — sensors appear automatically.
- **S.M.A.R.T. Diagnostics:** Disk health checks and battery info.

### 🚀 Task & Process Management
- **Resource Hog Detector:** Lists top processes by CPU/RAM with a one-click "Optimize" button.
- **Process Manager:** Real-time process monitoring and management.

### 🗑️ Windows Debloat & Tool Manager
- **System Scan:** Detect installed bloatware across multiple categories (Xbox, Cortana, Bing, etc.).
- **Smart Uninstaller:** Sequences from Winget ID → Name → Specialised PowerShell removal for stubborn apps.
- **App Essentials:** One-click installation for 7-Zip, VLC, Brave, Discord, HWiNFO, and more via Winget.
- **Tidy Desktop:** Automatically organise desktop files into library folders (Pictures, Videos, Music, Documents, Downloads) — shortcuts and folders untouched.
- **Game Compatibility Analyzer:** Check if your system meets the minimum/recommended requirements for 30+ popular games. Drag & drop an exe or type a game name for an instant scored report.

### 🔐 Password Management
- **Password Generator:** Generate cryptographically secure passwords.
- **ShadowKeys Vault:** Store a site, encrypted username/email and password, with compatibility for existing Fernet/PBKDF2 vaults.
- **Authenticator:** Offline 6-digit TOTP codes, a 30-second countdown, QR image/manual import, search and encrypted entries protected by the same vault master password. See the [authenticator guide](docs/AUTHENTICATOR.md).
- **Portable Vault Recovery:** Export authenticated AES-256-GCM backups protected by an Argon2id-derived recovery key. Recover on another PC using both the backup and its key. See the [recovery guide](docs/VAULT_RECOVERY.md).
- **Clipboard Security:** Copied passwords are cleared after 30 seconds, but only if the clipboard still holds them.
- **Auto-lock:** The vault locks after 5 minutes without keyboard or mouse input. See the [ShadowKeys guide](docs/guides/SHADOWKEYS.md).

**Find a tool (Ctrl+K)** also searches apps and actions inside pages. Search for **WizTree** to select its Apps catalogue row, or **Verify Files** to reach that Windows utility. Choosing a search result navigates to the control without running its action.

### ⚙️ Settings & Startup
- **Settings Page:** Control minimize-to-tray, alert refresh interval, and startup page from within the app.
- **Startup Manager (Windows):** Add/remove Ghosty Tools from the Windows registry Run key.
- **Startup Manager (Linux):** Add/remove a `.desktop` autostart entry for your desktop environment.

### 🔔 Tray & Notifications
- **System Tray Icon:** Always-available tray icon with quick-access menu for common actions.
- **Tray Notifications:** Desktop notifications for completed scans, updates, speed tests, and more.
- **Minimize Behaviour:** By default, minimising keeps the window in the taskbar and Task View. Tray-on-minimize is optional in Settings.

## 🌍 Cross-Platform Support
Ghosty Tools supports **Windows**, **Linux**, and **macOS**.
- **Windows:** Deep system tweaks, Winget integration, registry startup manager, and PowerShell-based maintenance.
- **Linux:** UFW firewall management, package manager detection (apt/dnf/pacman/zypper), autostart `.desktop` management, and native log viewing.
- **macOS:** Homebrew integration, app residue cleaning, and native maintenance scripts.

> **Note for Linux & macOS users:** Core features (Dashboard, Network Hub, Security Scanner, Task Manager, Privacy Audit, Password Vault) are fully functional on all platforms. Some Windows-specific features (Debloat, Registry Tweaks, Tidy Desktop, Game Compatibility Analyzer, Event Viewer) are automatically hidden or replaced with a platform notice on non-Windows systems. macOS support continues to expand. See the [compatibility matrix](docs/guides/COMPATIBILITY.md) for details.

See the [platform compatibility matrix](docs/guides/COMPATIBILITY.md) for exactly what each feature does on each operating system, and [LINUX_SUPPORT.md](LINUX_SUPPORT.md) for Linux build instructions.

## 📚 Documentation
- [Installation](docs/guides/INSTALLATION.md) · [Getting Started](docs/guides/GETTING_STARTED.md) · [Troubleshooting](docs/guides/TROUBLESHOOTING.md) · [FAQ](docs/guides/FAQ.md)
- [Recovery Centre](docs/guides/RECOVERY_CENTRE.md) · [ShadowKeys](docs/guides/SHADOWKEYS.md) · [Security Scanner](docs/guides/SECURITY_SCANNER.md) · [Network Guardian](docs/guides/NETWORK_GUARDIAN.md) · [Full System Maintenance](docs/guides/FULL_SYSTEM_MAINTENANCE.md)

## 📦 Install via Winget

You can install Ghosty Tools directly from the Windows Package Manager:

```powershell
winget install ghostytools
```

## 🚀 Quick Start

### Prerequisites
- **Python 3.10+** (Fully compatible with Python 3.14)
- **Windows 10/11, Linux, or macOS**
- **Administrator Privileges** (optional for launch, required for system modifications)

### Installation
1. Clone the repository:
   ```bash
   git clone https://github.com/Ghostshadowplays/Ghosty-Tools.git
   cd Ghosty-Tools
   ```
2. Create and activate a virtual environment (recommended):
   ```bash
   # Windows
   python -m venv venv
   .\venv\Scripts\activate

   # Linux/macOS
   python3 -m venv venv
   source venv/bin/activate
   ```
3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

### Running the App
```bash
python main.py
```

## 📁 Project Structure
- `src/core/` — Logic engines for scanning, cleaning, updates, and security.
- `src/gui/` — User interface components built with PyQt6.
- `src/utils/` — Helper functions, theme manager, and logging configuration.
- `config/` — JSON configuration files for bloatware definitions and version info.
- `images/` — Brand assets and icons.

## 🔒 Security Policy
- **No Data Collection:** Ghosty Tools operates entirely locally. No passwords or system data are ever transmitted externally.
- **Secure Commands:** All system operations use secure `subprocess` calls without shell execution (where possible) to prevent command injection.
- **Encryption:** ShadowKeys uses Fernet (AES) from the `cryptography` library with PBKDF2-HMAC-SHA256 key derivation (600,000 iterations for new vaults; existing vaults keep their original factor). Portable backups use AES-256-GCM with Argon2id. No custom cryptography is used.
- **Key Verification:** The vault includes a verification block to ensure the master password is correct before attempting to decrypt your data.
- **Local Storage:** All config, vault, and log files are stored in platform-specific directories with restricted permissions:
  - **Windows:** `%APPDATA%\GhostyTools\`
  - **Linux/macOS:** `~/.config/GhostyTools/`
- **Clipboard Security:** Copied passwords are cleared from the clipboard after 30 seconds unless you have copied something else since.
- **Recovery & Journalling:** System changes are snapshotted, verified and recorded in an HMAC-chained journal. Secrets are redacted before anything is logged.
- **Least Privilege:** The application launches with standard user privileges. Admin elevation is only requested when performing system-level operations.

## 📝 License
This project is licensed under the **GNU General Public License v3.0**. See the `LICENSE` file for details.

## 🙏 Special Thanks
A big thank you to [haywardgg](https://github.com/haywardgg) — systems admin, vibe coder from Manchester, and founder of a chill coding community where devs share projects, help each other out, and keep it low-pressure. This project would not be as great as it is without him.

Join the communities:
- **GhostyWare Discord:** [discord.gg/YKsAJYx](https://discord.gg/YKsAJYx)
- **haywardgg's Coding Server:** [discord.gg/UUuafBYMdG](https://discord.gg/UUuafBYMdG)

---
**Disclaimer:** *Ghosty Tools provides advanced system modification capabilities. While safety checks are included, use these tools at your own risk. Always back up important data before making system changes.*
