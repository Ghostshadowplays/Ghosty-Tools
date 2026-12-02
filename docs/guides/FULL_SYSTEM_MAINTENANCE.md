# Full System Maintenance Guide

Start it from **Maintenance → Full System Maintenance** or **Dashboard → Quick tune-up**. Only one maintenance
session runs at a time.

## 1. Review the plan

Every step shows its phase and recovery classification. Hover over a step to see its limitations. **Optional steps
are off by default** because they are broad or cannot be undone:

* Component store cleanup with `/ResetBase` (installed updates can no longer be removed)
* Remove stale uninstall entries and orphan registry keys (not backed up)
* Disable broken scheduled tasks
* Full network stack reset (Winsock, TCP/IP, IPv6, IP release and renew). Prefer [Network Guardian](NETWORK_GUARDIAN.md).
* Disable hibernation

## 2. While it runs

* **"The Ghosty Wizard is at work!"** with a message that matches the current operation.
* **Progress** = finished steps ÷ total steps. No timers or simulated percentages are used. The thin bar below
  moves continuously while a step runs, because individual Windows tools do not report reliable progress.
* Completed, running and pending counts, recovery status, and a per-step list.
* **Maintenance activity:** a timestamped log that you can expand or collapse.
* **Stop after current step:** the running command finishes safely, and the remaining steps are skipped.
* Closing the window during a run only hides it. Windows operations are never interrupted.
* The **GhostyWare lore panel** rotates on its own timers (1 s fade out, 0.3 s pause, 1 s fade in, 10 s reading
  time). Use ‹ › to browse. Tick **Reduce animations** to switch transitions off.

## 3. Recovery integration

1. The Recovery Engine health check runs first.
2. Performance and shutdown settings (shutdown timeouts, visual effects, Game DVR, Game Mode, foreground priority and
   the High Performance power plan) are applied as **one recovery transaction**: snapshot, preview, your approval,
   verification, and automatic rollback if verification fails. You can roll them back later from Recovery Centre.
3. If recovery protection is unavailable, recovery-backed steps are **skipped and reported**. They never run
   unprotected.

## 4. Verification

A command finishing is not treated as successful maintenance:

* SFC, DISM, DNS flush, Group Policy and similar steps are verified from their own output.
* Cleanup steps are verified by measuring the space actually freed.
* Steps without a reliable verification signal are reported as **Unverified**.

## 5. Completion

**"THE WIZARD HAS FINISHED HIS WORK!"** shows:

* the overall result: **Successfully completed**, **Completed with warnings**, **Partially completed** or **Failed**;
* completed, failed, skipped and unverified steps, recovery actions (transaction and snapshot) and per-step
  verification results.

Complete success is only reported when every step succeeded and was verified. The session is recorded in the
Operation Journal.

## Linux and macOS

Linux: APT update, upgrade, autoremove and clean, plus journal vacuum (APT systems only). macOS: startup volume
verification and Homebrew cleanup. Other systems report that nothing was changed.
