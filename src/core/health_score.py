"""Transparent System Health Score.

The score reflects measured system state only.  It does not reward the number
of optimisations applied.  Every deduction is tied to one named finding with a
fixed, documented weight; duplicate findings are counted once; categories that
have not been assessed (for example Security before a scan) are excluded from
the overall score instead of being guessed.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

CATEGORY_WEIGHTS = {"Security": 35, "Performance": 25, "Hardware & Storage": 20, "Maintenance": 20}
SECURITY_DEDUCTIONS = {"Critical": 40, "High": 25, "Medium": 10, "Low": 3}
STATUS_BANDS = ((90, "Excellent", "#78e6c4"), (75, "Good", "#93b8f5"), (55, "Fair", "#FBAB7E"), (0, "Poor", "#f44747"))
CPU_WINDOW = 10  # samples (the dashboard samples about once per second)


@dataclass
class Deduction:
    key: str
    name: str
    points: int
    recommendation: str


@dataclass
class Category:
    name: str
    weight: int
    assessed: bool = True
    note: str = ""
    deductions: list[Deduction] = field(default_factory=list)

    def add(self, key, name, points, recommendation):
        if any(item.key == key for item in self.deductions):
            return  # duplicate findings never count twice
        self.deductions.append(Deduction(key, name, int(points), recommendation))

    @property
    def score(self) -> int | None:
        if not self.assessed:
            return None
        return max(0, 100 - sum(item.points for item in self.deductions))


def band(score: int | None):
    if score is None:
        return "Not assessed", "#8a8a8a"
    for minimum, label, color in STATUS_BANDS:
        if score >= minimum:
            return label, color
    return STATUS_BANDS[-1][1], STATUS_BANDS[-1][2]


class HealthScorer:
    """Keeps a short CPU history so a momentary spike does not lower the score."""

    def __init__(self):
        self.cpu_samples = deque(maxlen=CPU_WINDOW)

    def add_cpu_sample(self, value: float) -> float:
        self.cpu_samples.append(float(value))
        return sum(self.cpu_samples) / len(self.cpu_samples)

    def calculate(self, *, cpu: float | None = None, ram: float | None = None, disk_percent: float | None = None,
                  reboot_pending: bool | None = None, app_update: bool | None = None,
                  security_findings: list[dict] | None = None) -> dict:
        if cpu is not None:
            self.add_cpu_sample(cpu)
        cpu_average = sum(self.cpu_samples) / len(self.cpu_samples) if self.cpu_samples else None
        return calculate(cpu_average=cpu_average, ram=ram, disk_percent=disk_percent, reboot_pending=reboot_pending,
                         app_update=app_update, security_findings=security_findings,
                         cpu_samples=len(self.cpu_samples))


def calculate(*, cpu_average=None, ram=None, disk_percent=None, reboot_pending=None, app_update=None,
              security_findings=None, cpu_samples=0) -> dict:
    categories = {name: Category(name, weight) for name, weight in CATEGORY_WEIGHTS.items()}

    # Security: only real vulnerabilities from the last scan; passes/unavailable checks never deduct.
    security = categories["Security"]
    if security_findings is None:
        security.assessed = False
        security.note = "Run a Security Scan to include this category."
    else:
        for finding in security_findings:
            if finding.get("status", "issue") != "issue":
                continue
            severity = finding.get("severity", "Informational")
            if severity not in SECURITY_DEDUCTIONS:
                continue
            security.add(("security", finding.get("check", ""), finding.get("name", "").casefold()),
                         f"{severity}: {finding.get('name', '')}", SECURITY_DEDUCTIONS[severity],
                         finding.get("recommendation", "Review this finding in the Security page."))

    performance = categories["Performance"]
    if cpu_average is None and ram is None:
        performance.assessed = False
        performance.note = "Waiting for performance samples."
    else:
        if cpu_average is not None:
            if cpu_average > 90:
                performance.add("cpu", f"Sustained CPU load {cpu_average:.0f}% (last {cpu_samples} samples)", 40,
                                "Open Task Manager to find the process using the CPU.")
            elif cpu_average > 75:
                performance.add("cpu", f"High sustained CPU load {cpu_average:.0f}%", 20,
                                "Close heavy background applications you are not using.")
        if ram is not None:
            if ram > 90:
                performance.add("ram", f"Memory almost full ({ram:.0f}%)", 40,
                                "Close memory-heavy applications or add more RAM.")
            elif ram > 80:
                performance.add("ram", f"High memory use ({ram:.0f}%)", 20, "Close applications you are not using.")

    hardware = categories["Hardware & Storage"]
    if disk_percent is None:
        hardware.assessed = False
        hardware.note = "System drive usage could not be read."
    elif disk_percent > 95:
        hardware.add("disk", f"System drive {disk_percent:.0f}% full", 60,
                     "Free space now: run Quick Cleanup and remove unused applications.")
    elif disk_percent > 90:
        hardware.add("disk", f"System drive {disk_percent:.0f}% full", 40, "Run Quick Cleanup and move large files.")
    elif disk_percent > 80:
        hardware.add("disk", f"System drive {disk_percent:.0f}% full", 15, "Plan to free space on the system drive.")

    maintenance = categories["Maintenance"]
    if reboot_pending is None and app_update is None:
        maintenance.assessed = False
        maintenance.note = "Maintenance state could not be read."
    else:
        if reboot_pending:
            maintenance.add("reboot", "Restart pending to finish updates or changes", 30,
                            "Restart the computer to complete pending changes.")
        if app_update:
            maintenance.add("app_update", "Ghosty Tools update available", 15, "Install the latest Ghosty Tools release.")

    assessed = [category for category in categories.values() if category.assessed]
    total_weight = sum(category.weight for category in assessed)
    overall = round(sum(category.score * category.weight for category in assessed) / total_weight) if total_weight else None
    status, color = band(overall)
    rows = []
    for category in categories.values():
        label, category_color = band(category.score)
        rows.append({"name": category.name, "weight": category.weight, "assessed": category.assessed,
                     "score": category.score, "status": label, "color": category_color, "note": category.note,
                     "deductions": [vars(item) | {"key": list(item.key) if isinstance(item.key, tuple) else item.key}
                                    for item in category.deductions],
                     "recommendations": list(dict.fromkeys(item.recommendation for item in category.deductions))})
    headline = next((item.name for category in categories.values() for item in category.deductions), "")
    return {"score": overall, "status": status, "color": color, "categories": rows, "headline": headline,
            "excluded": [category.name for category in categories.values() if not category.assessed]}


def explanation(result: dict) -> str:
    lines = [f"System Health Score: {result['score'] if result['score'] is not None else 'Not available'} "
             f"({result['status']})", "",
             "How it is calculated: each category starts at 100 and loses a fixed number of points for each "
             "distinct problem found. The overall score is the weighted average of the categories that could be "
             "assessed. Applying optimisations does not raise the score; only real system state does.", ""]
    for row in result["categories"]:
        score = "Not assessed" if row["score"] is None else f"{row['score']}/100"
        lines.append(f"{row['name']} (weight {row['weight']}%): {score}")
        if row["note"]:
            lines.append(f"    {row['note']}")
        for item in row["deductions"]:
            lines.append(f"    -{item['points']}  {item['name']}")
            lines.append(f"          Recommendation: {item['recommendation']}")
        if row["assessed"] and not row["deductions"]:
            lines.append("    No problems found.")
        lines.append("")
    if result["excluded"]:
        lines.append("Not included in the overall score: " + ", ".join(result["excluded"]))
    return "\n".join(lines)
