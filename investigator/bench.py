"""Scores investigators against the known answers.

    python -m investigator.bench --engine rules
    python -m investigator.bench --engine llm --split dev
    python -m investigator.bench --engine llm            # held-out test incidents
    python -m investigator.bench --table                 # compare saved results
"""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

from openai import APITimeoutError

from . import llm
from .agent import LLMInvestigator
from .baselines import LatestChange, Rules
from .scenarios import SCENARIOS, Scenario
from .simulator import culprit_id, fix_resolves, simulate
from .tools import Toolbox

RESULTS = Path(__file__).resolve().parent.parent / "results"


def grade(sc: Scenario, tel, report) -> dict:
    if report is None:
        return {"cause": False, "change": False, "fix": False}
    return {
        "cause": report.category == sc.category and report.service == sc.service,
        "change": report.change_id == culprit_id(sc, tel),
        "fix": fix_resolves(sc, tel, report.fix, report.change_id),
    }


def run_one(engine: str, sc: Scenario) -> dict:
    tel = simulate(sc)
    box = Toolbox(tel)
    if engine == "llm":
        worker = LLMInvestigator(llm.connect(), box)
    else:
        worker = {"rules": Rules, "latest_change": LatestChange}[engine](box)
    began = time.perf_counter()
    events = []
    try:
        for event in worker.run():
            events.append(event)
    except APITimeoutError:  # counts as a miss; other errors, such as rate limits, stop the run so it can be resumed
        events.append({"type": "no_report", "text": "The model did not answer in time."})
    return {
        "id": sc.id, "incident": sc.public_id, "split": sc.split, **grade(sc, tel, worker.report),
        "verified": worker.verified, "sent_back": sum(e["type"] == "sent_back" for e in events),
        "tool_calls": len(box.evidence), "seconds": round(time.perf_counter() - began, 1), "tokens": dict(worker.tokens),
        "expected": {"category": sc.category, "service": sc.service, "change_id": culprit_id(sc, tel)},
        "report": worker.report.model_dump() if worker.report else None, "events": events,
    }


def summary(runs: list[dict]) -> dict:
    n = len(runs)
    return {
        "incidents": n, "cause": sum(r["cause"] for r in runs), "change": sum(r["change"] for r in runs),
        "fix": sum(r["fix"] for r in runs), "tool_calls": round(sum(r["tool_calls"] for r in runs) / n, 1),
        "seconds": round(sum(r["seconds"] for r in runs) / n, 1),
        "tokens": round(sum(sum(r["tokens"].values()) for r in runs) / n),
    }


def table(split: str) -> str:
    lines = [f"| Investigator | Root cause | Right change | Fix works | Tool calls | Seconds | Tokens |  <!-- {split} -->",
             "|---|---|---|---|---|---|---|"]
    for path in sorted(RESULTS.glob(f"*.{split}.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        s = summary(data["runs"])
        share = [f"{s[k]}/{s['incidents']} ({100 * s[k] / s['incidents']:.0f}%)" for k in ("cause", "change", "fix")]
        lines.append(f"| {data['name']} | {' | '.join(share)} | {s['tool_calls']} | {s['seconds']} | {s['tokens']:,} |")
    return "\n".join(lines)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--engine", choices=["llm", "rules", "latest_change"], default="llm")
    p.add_argument("--split", choices=["dev", "test"], default="test")
    p.add_argument("--limit", type=int, help="only the first N incidents, for a quick try")
    p.add_argument("--fresh", action="store_true", help="ignore saved progress")
    p.add_argument("--table", action="store_true")
    a = p.parse_args()
    if a.table:
        print(table(a.split))
        return
    name = llm.model_name() if a.engine == "llm" else a.engine
    if a.engine == "llm":
        llm.connect()  # fail early when no model is set up
    tag = re.sub(r"[^\w.-]+", "-", name) + (f".first{a.limit}" if a.limit else "")
    path = RESULTS / f"{tag}.{a.split}.json"
    RESULTS.mkdir(exist_ok=True)
    runs = [] if a.fresh or not path.exists() else json.loads(path.read_text(encoding="utf-8"))["runs"]
    todo = [s for s in SCENARIOS.values() if s.split == a.split][: a.limit]
    for sc in todo:
        if any(r["id"] == sc.id for r in runs):
            continue  # saved earlier, so a run stopped by a rate limit can be resumed
        r = run_one(a.engine, sc)
        runs.append(r)
        path.write_text(json.dumps({"name": name, "split": a.split, "runs": runs}, indent=1), encoding="utf-8")
        print(f"{sc.public_id}  cause {'ok  ' if r['cause'] else 'MISS'}  fix {'ok  ' if r['fix'] else 'MISS'}  {sc.id}", flush=True)
    print(json.dumps(summary(runs), indent=1), f"\nSaved to {path}")


if __name__ == "__main__":
    main()
