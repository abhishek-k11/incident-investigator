"""Two investigators without AI. The agent is only useful if it beats them.

* latest_change: blame the last change before the alert, whatever it did.
* rules: known error messages mapped to causes. The rules were written from the
  development incidents only, the way a team writes a runbook from past failures,
  so the held-out incidents contain messages it has never seen.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from .report import Evidence, Report
from .simulator import stamp
from .tools import Toolbox

RULES = [
    (r"with (\w+)\.internal failed: certificate has expired", "expired_certificate", "renew_certificate"),
    (r"password authentication failed for user \"(\w+)_svc", "bad_credentials", "restore_credentials"),
    (r"No space left on device", "disk_full", "free_disk_space"),
    (r"out of memory", "memory_leak", "rollback_change"),
    (r"unhandled \w+Error", "code_bug", "rollback_change"),
    (r"putting it back at the front of the queue", "consumer_stalled", "restart_service"),
    (r"signal 11", "cache_down", "restart_service"),
    (r"plan: Seq Scan", "slow_query", "rollback_change"),
    (r"cannot resolve host", "bad_config", "rollback_change"),
    (r"paygate answered 429", "retry_storm", "rollback_change"),
    (r"paygate answered 503", "provider_outage", "failover_provider"),
    (r"waiting for a database connection", "connection_leak", "rollback_change"),
]


class _Baseline:
    tokens = {"input": 0, "output": 0}

    def __init__(self, box: Toolbox, apply_fix=None):
        self.box, self.apply_fix = box, apply_fix
        self.report: Report | None = None
        self.verified = False

    def look(self, name: str, **args) -> tuple[dict, str]:
        eid, text = self.box.call(name, args)
        return {"type": "tool", "id": eid, "name": name, "args": args, "result": text}, text

    def finish(self, **fields) -> dict:
        self.report = Report(**fields)
        return {"type": "report", "report": self.report.model_dump(), "verified": self.verified}

    def decide(self, approved: bool) -> None:
        if approved and self.apply_fix and self.report:
            self.apply_fix(self.report)

    def last_change(self, service: str = ""):
        alert = self.box.tel.alert_minute
        found = [c for c in self.box.tel.changes if c.minute <= alert and service in ("", c.change.service)]
        return found[-1] if found else None


class LatestChange(_Baseline):
    def run(self) -> Iterator[dict]:
        event, _ = self.look("list_changes")
        yield event
        c = self.last_change()
        yield self.finish(
            category={"deploy": "code_bug", "config": "bad_config", "migration": "slow_query", "secret": "bad_credentials"}[c.change.kind],
            service=c.change.service, change_id=c.id, fix="rollback_change",
            summary=f"The last change before the alert was {c.id} ({c.change.title}) at {stamp(c.minute)}.",
            evidence=[Evidence(id=event["id"], quote=c.id + " " + stamp(c.minute))])


class Rules(_Baseline):
    def run(self) -> Iterator[dict]:
        event, logs = self.look("summarize_logs")
        yield event
        metrics, traffic = self.look("read_metrics", service="gateway")
        yield metrics
        before, now = (float(x) for x in re.search(r"requests_per_min: ([\d.]+) -> ([\d.]+)", traffic).groups())
        if now > 2 * before:
            yield self.finish(category="traffic_spike", service="gateway", fix="scale_out",
                              summary=f"Requests rose from {before:.0f} to {now:.0f} per minute.",
                              evidence=[Evidence(id=metrics["id"], quote=f"requests_per_min: {before} -> {now}")])
            return
        for pattern, category, fix in RULES:
            for line in logs.splitlines():
                if not (hit := re.search(pattern, line)):
                    continue
                service = hit.group(1) if hit.groups() else re.search(r"(?:ERROR|WARN) (\w+):", line).group(1)
                change = self.last_change(service) if fix == "rollback_change" else None
                yield self.finish(category=category, service=service, change_id=change.id if change else None, fix=fix,
                                  summary=f"A known error message matched the rule for {category}: {hit.group(0)}",
                                  evidence=[Evidence(id=event["id"], quote=hit.group(0))])
                return
        yield {"type": "no_report", "text": "No rule matches this incident."}
