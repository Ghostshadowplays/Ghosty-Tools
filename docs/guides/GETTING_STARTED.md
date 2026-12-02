# Getting Started

1. **Dashboard:** shows live CPU and memory use and the **System Health Score**. Select **How is this scored?** to
   see each category, what lowered it and how to fix it.
2. **Run a Security Scan** (Security page). This lets the Security category count towards the health score.
   Double-click any finding to see why it matters and what Ghosty Tools can do about it.
3. **Set up ShadowKeys** (Passwords page). Create a vault, then generate a recovery key and export an encrypted
   backup. Store the key and the backup in separate places.
4. **Check your network** (Network page → **Open Network Guardian**). It explains any problems it finds before
   offering repairs.
5. **Run Full System Maintenance** (Maintenance page or **Quick tune-up**). Review the plan first. Optional steps are
   off by default.
6. **Recovery Centre** (sidebar). Every system change Ghosty Tools makes is listed here with its snapshot,
   verification result and rollback option.

## How Ghosty Tools changes your system

For every supported system change, Ghosty Tools:

1. Checks that recovery protection is healthy.
2. Captures the current state in an encrypted, signed snapshot.
3. Shows a preview with the risk and the [recovery classification](RECOVERY_CENTRE.md#recovery-classifications).
4. Applies the change only after you approve it.
5. Reads the state back and verifies it. If verification fails, the change is rolled back automatically.
6. Records the result in the Security Operation Journal.

Some operations, such as deleting temporary files, cannot be undone. They are labelled **Non-Recoverable** before
they run.
