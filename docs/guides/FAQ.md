# Frequently Asked Questions

**Does Ghosty Tools send my data anywhere?**
No. Vault contents, recovery keys, snapshots and journals stay on your computer. Network Guardian contacts public
DNS resolvers and websites only to test connectivity.

**Can every change be undone?**
No. Each operation is labelled **Fully Recoverable**, **Partially Recoverable**, **Manual Recovery Required** or
**Non-Recoverable** before it runs. Deleted temporary files, for example, cannot be restored.

**What happens if recovery protection is broken?**
System changes are blocked (all of them when a critical component fails, high-risk ones when another component
fails) until the Recovery Engine Health Monitor passes again.

**Why did my health score not change after I ran maintenance?**
The score reflects measured system state (security findings, sustained CPU and memory use, disk space, pending
restarts and updates), not how many optimisations were applied.

**Why is the Security category "Not assessed"?**
Run a Security Scan. Categories that have not been assessed are left out of the score instead of being guessed.

**I lost my vault master password. Can you recover it?**
Only if you have a portable backup and its recovery key. There is no master key or recovery server.

**Will Network Guardian break my VPN?**
It never disables or uninstalls VPN software, and it only flags VPN routes when the VPN adapter is disconnected or
connectivity is failing. Route removal is recoverable from Recovery Centre.

**Why are some maintenance steps off by default?**
They are broad or cannot be undone (for example a full network stack reset). You can still turn them on.
