"""Read-only tools for looking at an incident.

Each call is stored under an evidence id (E1, E2, ...). A report must quote these
results word for word, which is how invented evidence gets caught (see report.py).
"""

from __future__ import annotations

import re
from collections import OrderedDict

from .scenarios import SERVICES
from .simulator import START, TOPOLOGY, Telemetry, stamp

NORMAL_MINUTES = 30  # the first half hour is always healthy
_VARIABLE = re.compile(r"\b\d+(\.\d+)?\b|'[A-Z]{3}'")


class Toolbox:
    def __init__(self, telemetry: Telemetry):
        self.tel = telemetry
        self.evidence: OrderedDict[str, str] = OrderedDict()
        self.changes_read: set[str] = set()
        self.functions = [self.list_services, self.read_metrics, self.summarize_logs,
                          self.search_logs, self.list_changes, self.read_change]

    @property
    def briefing(self) -> str:
        t = self.tel
        return (f"Incident {t.incident_id}. Alert at {stamp(t.alert_minute)}: {t.alert}\n"
                f"Data runs from {stamp(0)} to {stamp(t.now)} (now).")

    def call(self, name: str, args: dict) -> tuple[str, str]:
        """Run a tool by name. Returns (evidence id, result text)."""
        tool = next((f for f in self.functions if f.__name__ == name), None)
        if tool is None:
            result = f"Error: there is no tool named {name}."
        else:
            try:
                result = tool(**args)
            except (TypeError, ValueError) as exc:
                result = f"Error: {exc}"
        for old, text in self.evidence.items():
            if text == result:
                return old, f"You already have this result, see {old}. Check something else or submit your report."
        eid = f"E{len(self.evidence) + 1}"
        self.evidence[eid] = result
        return eid, result

    # --- the tools -----------------------------------------------------------

    def list_services(self) -> str:
        """List all services, what each one calls, and which metrics each one has."""
        return "\n".join(
            f"{s}: calls {', '.join(TOPOLOGY[s]) or 'nothing'}. Metrics: {', '.join(self.tel.metrics[s])}"
            for s in SERVICES)

    def read_metrics(self, service: str, metric: str = "", last_minutes: int = 30) -> str:
        """Read metrics of one service. Without `metric`: every metric, normal value against
        the last 5 minutes. With `metric`: its value for each of the last minutes."""
        self._check(service)
        series = self.tel.metrics[service]
        if not metric:
            rows = [f"{service}: metric, normal average -> average of last 5 minutes"]
            for name, values in series.items():
                normal = sum(values[:NORMAL_MINUTES]) / NORMAL_MINUTES
                rows.append(f"{name}: {normal:.1f} -> {sum(values[-5:]) / 5:.1f}")
            return "\n".join(rows)
        if metric not in series:
            return f"There is no metric {metric}. Here is what exists.\n{self.read_metrics(service)}"
        first = max(0, self.tel.now - max(1, min(int(last_minutes), 60)))
        points = [f"{stamp(m)[:5]}={series[metric][m]:g}" for m in range(first, self.tel.now)]
        return f"{service} {metric}: " + " ".join(points)

    def summarize_logs(self, service: str = "", last_minutes: int = 20) -> str:
        """Group similar warnings and errors, with how often and since when each appears.
        Leave `service` empty for all services. Good first look."""
        if service:
            self._check(service)
        since = self.tel.now - max(1, int(last_minutes))
        groups: dict[tuple[str, str, str], list] = {}
        for x in self.tel.logs:
            if x.level == "INFO" or (service and x.service != service):
                continue
            groups.setdefault((x.level, x.service, _VARIABLE.sub("#", x.message)), []).append(x)
        rows = []
        for (level, svc, _), found in groups.items():
            recent = [x for x in found if x.minute >= since]
            if recent:
                rows.append((len(recent), f"{len(recent)}x {level} {svc}: {recent[-1].message} (first seen {stamp(found[0].minute)})"))
        rows.sort(key=lambda r: -r[0])
        return "\n".join(text for _, text in rows[:25]) or "No warnings or errors."

    def search_logs(self, text: str = "", service: str = "", level: str = "", before: str = "", limit: int = 15) -> str:
        """Show the newest log lines that contain `text`. Optional: one service, one level
        (INFO, WARN, ERROR), and only lines before a time such as 13:45."""
        if service:
            self._check(service)
        until = self._minute(before) if before else self.tel.now
        found = [x for x in self.tel.logs
                 if text.lower() in x.message.lower() and x.minute < until
                 and (not service or x.service == service) and (not level or x.level == level.upper())]
        shown = found[-max(1, min(int(limit), 40)):]
        return f"{len(found)} matching lines, newest {len(shown)} shown\n" + "\n".join(x.line() for x in shown)

    def list_changes(self) -> str:
        """List recent deploys, config changes, migrations and secret rotations."""
        return "\n".join(f"{c.id} {stamp(c.minute)} {c.change.kind} on {c.change.service}: {c.change.title}"
                         for c in self.tel.changes)

    def read_change(self, change_id: str) -> str:
        """Show exactly what one change did, as a diff."""
        for c in self.tel.changes:
            if c.id == change_id:
                self.changes_read.add(c.id)
                return f"{c.id} {stamp(c.minute)} {c.change.kind} on {c.change.service}: {c.change.title}\n{c.change.diff}"
        raise ValueError(f"no change {change_id}")

    # --- helpers -------------------------------------------------------------

    @staticmethod
    def _check(service: str) -> None:
        if service not in SERVICES:
            raise ValueError(f"unknown service {service}. Services: {', '.join(SERVICES)}")

    @staticmethod
    def _minute(clock: str) -> float:
        try:
            hour, minute = (int(x) for x in clock.split(":")[:2])
        except ValueError:
            raise ValueError("time must look like 13:45") from None
        return (hour - START.hour) * 60 + minute - START.minute
