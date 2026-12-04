"""Short, plain-language instructions for every page (shown while Guide mode is on).

Keys are the page titles used in the sidebar, so page order can change freely.
"""

PAGE_GUIDES = {
    "Dashboard": (
        "Your control room at a glance",
        "Gauges and graphs update every 2 seconds. <b>Green</b> means optimal, <b>amber</b> busy, "
        "<b>red</b> high load. Live CPU, RAM, network and uptime also sit in the bottom bar on every page. "
        "Start with <b>Run security scan</b>, then <b>Quick tune-up</b>. Press <b>Ctrl+K</b> to find a tool.",
    ),
    "System": (
        "Repairs and Windows care",
        "<b>Full System Maintenance</b> opens a step-by-step plan you review before anything runs. "
        "Use <b>Create Restore Point</b> before bigger changes. The MBR to GPT tools are advanced: "
        "run <b>1. Validate</b> first and back up before <b>2. Convert</b>.",
    ),
    "Security": (
        "Check for risks",
        "Press <b>Run Security Scan</b> to look for common problems. Each finding explains what it means, and "
        "double-clicking a finding offers its fix. <b>Account Management</b> reviews Windows user accounts.",
    ),
    "Network": (
        "Connection tools",
        "<b>Open Network Guardian</b> to diagnose a bad connection. You can also refresh your network info, "
        "<b>Benchmark DNS</b>, <b>Run Speed Test</b> or scan local ports. Looking changes nothing.",
    ),
    "Monitor": (
        "What is using your PC",
        "Lists the busiest processes. Press <b>Refresh Processes</b> for a new snapshot. Use "
        "<b>Terminate Selected Process</b> only for programs you recognise; unsaved work in them is lost.",
    ),
    "Privacy": (
        "Privacy audit and browser data",
        "<b>Run Privacy Audit</b> shows which privacy settings are on. <b>Clean Selected Browser Data</b> "
        "removes caches and history for the browsers you pick. Close those browsers first.",
    ),
    "Debloat": (
        "Remove pre-installed apps",
        "The scan runs when you first open this page. <b>Select Safe Items</b> ticks only apps that are safe to remove; "
        "review the list, then press <b>Remove Selected Items</b>. Most removed apps can be reinstalled from the Microsoft Store.",
    ),
    "Apps": (
        "Install and update apps",
        "Tick apps from the catalogue and press <b>Install Selected</b>, or <b>Update All</b> to update everything WinGet knows about. "
        "The status column shows whether each app is already installed.",
    ),
    "Cleanup": (
        "Free up space",
        "Press <b>Scan for Junk</b> to find temporary files, logs and leftovers. Untick anything you want to keep, then press "
        "<b>Remove Selected Items</b>. Run Quick Cleanup on the dashboard is the safe one-click version.",
    ),
    "Storage": (
        "Disk tools",
        "A system overview, platform utilities and the secure file shredder live here. "
        "<b>Shred File Permanently</b> overwrites the file first; on SSDs physical erasure is not guaranteed.",
    ),
    "Hardware": (
        "Sensors and health",
        "Temperatures, fans and voltages come from LibreHardwareMonitor. If nothing shows, use the install or launch button "
        "on this page. S.M.A.R.T. checks your drives' health.",
    ),
    "Events": (
        "Windows event log",
        "Shows recent warnings and errors from Windows. Use it to see what happened before a crash or freeze. Reading logs changes nothing.",
    ),
    "Services": (
        "Windows services",
        "Inspect services and change their state or startup type. Change only services you recognise; "
        "changes are recorded so they can be rolled back from the Recovery Centre.",
    ),
    "Automation": (
        "Background health and reports",
        "See background health status and press <b>Generate System Report</b> for a report you can save or share with support.",
    ),
    "Passwords": (
        "ShadowKeys vault",
        "Create a master password to unlock the encrypted vault. Copied passwords are cleared from the clipboard automatically, "
        "and the vault locks itself when idle. There is no way to recover a forgotten master password without your recovery kit.",
    ),
    "Customization": (
        "Windows tweaks",
        "Tick the tweaks you want and press <b>Apply Selected Tweaks</b>. Each tweak is named for exactly what it changes. "
        "Create a restore point from the System page first if you are unsure.",
    ),
    "Info": (
        "About and updates",
        "See your version, check for updates and export a system report for support.",
    ),
    "Settings": (
        "Make Ghosty yours",
        "<b>UI style</b> changes the look of the whole program: <b>Ghosty</b> is fun with neon waves and the mascot, "
        "<b>Professional</b> is a clean dashboard. <b>Colour theme</b> then recolours whichever style you chose. "
        "Turn these tips on or off with <b>Guide mode</b> at the bottom of Appearance.",
    ),
    "Gaming": (
        "Gaming mode and compatibility",
        "<b>Enable Gaming Mode</b> applies performance settings, and <b>Revert Captured Changes</b> puts them back. "
        "Drop a game's .exe onto the compatibility analyzer to compare it with your hardware.",
    ),
    "Recovery Centre": (
        "Undo and rollback",
        "Every change Ghosty makes is journalled here. Select an entry to see what changed and roll it back. "
        "Recovery health shows whether restore points and backups are available.",
    ),
}


def guide_for(page_title):
    return PAGE_GUIDES.get(page_title, (page_title, "Hover over any control to see what it does."))
