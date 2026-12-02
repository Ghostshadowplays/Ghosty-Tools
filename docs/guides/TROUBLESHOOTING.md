# Troubleshooting

| Symptom | What to do |
|---|---|
| "Administrator access is required" | Use **Elevate**, then retry. No change was started. |
| "Recovery infrastructure is unavailable" / health **Fault** | Open Recovery Centre → **Run Health Check**. Fix the failed critical item (for example free disk space). All changes stay blocked until then. |
| "High-risk modifications are blocked" | A non-critical recovery check failed. Run the health check again after fixing it. |
| Snapshot shows **Corrupted** or **Missing** | Restoration of that transaction is blocked. Use **Compare / Dry Run** to see the current state, and restore manually if needed. |
| "Security Operation Journal has been modified" | Journal entries were edited or removed outside Ghosty Tools. The existing records are kept as evidence. Do not delete the recovery folder. |
| Maintenance shows **Unverified** steps | The command ran, but there was no reliable success signal. Check the activity log. Restart if SFC or DISM made repairs. |
| Maintenance step **Skipped: recovery protection is unavailable** | Fix recovery health, then run maintenance again. |
| Network Guardian: gateway **inconclusive** | Many routers ignore probes. This is not a fault on its own. |
| Network Guardian: IPv6 unavailable | Common and usually harmless. Ghosty Tools never disables IPv6. |
| No internet after a network repair | Open Recovery Centre and roll back the Network Guardian transaction, or wait for the connectivity watchdog to restore it. |
| Vault locked unexpectedly | Auto-lock runs after 5 minutes without input. Unlock it again. |
| Clipboard not cleared | It was left alone because you copied something else after the password. |
| Linux clipboard does not work | Install `xclip` or `xsel`. |

Logs: `%APPDATA%\GhostyTools\logs\` (Windows) or `~/.config/GhostyTools/logs/` (Linux/macOS), or open **View Logs** in
the app.
