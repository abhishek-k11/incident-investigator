"""Web page: pick an incident, watch the investigation live, approve or reject the fix.

    python -m investigator.web      then open http://localhost:8000
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from collections import OrderedDict, deque
from pathlib import Path
from typing import Literal

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from . import llm
from .agent import LLMInvestigator
from .baselines import Rules
from .report import Report
from .scenarios import BY_PUBLIC_ID, CATEGORIES, Scenario
from .simulator import START, Telemetry, culprit_id, fix_resolves, simulate
from .tools import Toolbox

log = logging.getLogger(__name__)
app = FastAPI(title="AI Incident Investigator")
MAX_OPEN_RUNS = 100
LLM_RUNS_PER_HOUR = int(os.getenv("LLM_RUNS_PER_HOUR", "30"))  # protects your API bill on a public demo
_llm_runs: deque[float] = deque()


class Run:
    def __init__(self, scenario: Scenario, engine: str):
        self.scenario = scenario
        self.telemetry = simulate(scenario)
        self.after: Telemetry | None = None
        self.started = self.decided = False
        worker = LLMInvestigator if engine == "llm" else Rules
        args = (llm.connect(),) if engine == "llm" else ()
        self.worker = worker(*args, Toolbox(self.telemetry), self.apply)

    def apply(self, report: Report) -> None:
        self.after = simulate(self.scenario, (report.fix, report.change_id))


_runs: OrderedDict[str, Run] = OrderedDict()


class NewRun(BaseModel):
    incident: str
    engine: Literal["llm", "rules"]


class Decision(BaseModel):
    approved: bool


def _charts(tel: Telemetry) -> dict:
    first = 20
    return {
        "start_minute": START.hour * 60 + START.minute + first,
        "alert_index": tel.alert_minute - first,
        "errors": tel.metrics["gateway"]["error_pct"][first:],
        "latency": tel.metrics["gateway"]["p95_ms"][first:],
        "queue": tel.metrics["worker"]["queue_depth"][first:],
    }


def _scenario(incident: str) -> Scenario:
    if incident not in BY_PUBLIC_ID:
        raise HTTPException(404, "Unknown incident")
    return BY_PUBLIC_ID[incident]


def _run(run_id: str) -> Run:
    if run_id not in _runs:
        raise HTTPException(404, "This investigation has expired. Start a new one.")
    return _runs[run_id]


@app.get("/")
def page() -> FileResponse:
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/api/info")
def info() -> dict:
    return {"incidents": list(BY_PUBLIC_ID), "model": llm.model_name() if llm.configured() else None}


@app.get("/api/incidents/{incident}")
def incident_view(incident: str) -> dict:
    tel = simulate(_scenario(incident))
    return {"id": incident, "alert": tel.alert, "charts": _charts(tel)}


@app.post("/api/runs")
def new_run(body: NewRun) -> dict:
    scenario = _scenario(body.incident)
    if body.engine == "llm":
        if not llm.configured():
            raise HTTPException(400, "No AI model is connected yet. See the README.")
        while _llm_runs and _llm_runs[0] < time.time() - 3600:
            _llm_runs.popleft()
        if len(_llm_runs) >= LLM_RUNS_PER_HOUR:
            raise HTTPException(429, "This demo reached its hourly limit. Please try again later.")
        _llm_runs.append(time.time())
    run_id = uuid.uuid4().hex
    _runs[run_id] = Run(scenario, body.engine)
    while len(_runs) > MAX_OPEN_RUNS:
        _runs.popitem(last=False)
    return {"run": run_id}


@app.get("/api/runs/{run_id}/events")
def events(run_id: str) -> StreamingResponse:
    run = _run(run_id)
    if run.started:
        raise HTTPException(409, "This investigation is already running.")
    run.started = True

    def stream():
        try:
            for event in run.worker.run():
                yield f"data: {json.dumps(event)}\n\n"
        except Exception:
            log.exception("investigation failed")  # details stay in the server log
            event = {"type": "error", "text": "The AI model could not be reached or gave an invalid answer. See the server log."}
            yield f"data: {json.dumps(event)}\n\n"
        yield 'data: {"type": "end"}\n\n'

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.post("/api/runs/{run_id}/decision")
def decision(run_id: str, body: Decision) -> dict:
    run = _run(run_id)
    report = run.worker.report
    if report is None or run.decided:
        raise HTTPException(409, "There is no open decision for this investigation.")
    run.decided = True
    run.worker.decide(body.approved)
    sc, tel = run.scenario, run.telemetry
    return {
        "resolved": body.approved and fix_resolves(sc, tel, report.fix, report.change_id),
        "charts": _charts(run.after or tel),
        "fix_index": tel.now - 20 if run.after else None,
        "diagnosis_correct": (report.category, report.service) == (sc.category, sc.service),
        "answer": {"category": sc.category, "meaning": CATEGORIES[sc.category], "service": sc.service, "change_id": culprit_id(sc, tel)},
    }


def main() -> None:
    uvicorn.run(app, host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8000")))


if __name__ == "__main__":
    main()
