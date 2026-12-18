"""The report format and the check that its evidence is real."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from .scenarios import CATEGORIES, FIXES, SERVICES
from .tools import Toolbox


class Evidence(BaseModel):
    id: str = Field(description="Evidence id of the tool result, for example E3")
    quote: str = Field(description="A few words or one number with its label, copied exactly. Do not shorten or join parts")


class Report(BaseModel):
    """The finished diagnosis."""

    category: Literal[tuple(CATEGORIES)] = Field(description="Type of root cause")
    service: Literal[SERVICES] = Field(description="Service that has to be repaired, not the one that shows the error")
    change_id: str | None = Field(None, description="Id of the change that caused it, such as CHG-1234. Required for rollback_change. Null if no change caused it")
    summary: str = Field(description="Two or three plain sentences: what broke, why, and how that caused the alert")
    evidence: list[Evidence] = Field(description="Two to four quotes that prove it")
    fix: Literal[tuple(FIXES)] = Field(description="Action that removes the cause")


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _sample(source: str) -> str:
    line = source.strip().splitlines()[-1]
    return " ".join(line.split()[-6:])


def problems_with(report: Report, box: Toolbox) -> list[str]:
    """Reasons to send a report back. This checks facts by string comparison, with no
    second LLM. It cannot tell whether the diagnosis is right, only whether the evidence exists."""
    found = []
    if len(report.evidence) < 2:
        found.append("Give at least two pieces of evidence.")
    for e in report.evidence:
        source = box.evidence.get(e.id)
        if source is None:
            found.append(f"{e.id} does not exist.")
        elif len(_flat(e.quote)) < 8:
            found.append(f"The quote for {e.id} is too short.")
        elif _flat(e.quote) not in _flat(source):
            found.append(f"The quote for {e.id} is not in that tool result. Copy a short piece exactly, for example: {_sample(source)}")
    if report.change_id:
        if report.change_id not in {c.id for c in box.tel.changes}:
            found.append(f"{report.change_id} is not a real change.")
        elif report.change_id not in box.changes_read:
            found.append(f"Read {report.change_id} with read_change before blaming it.")
        else:
            changed = next(c.change.service for c in box.tel.changes if c.id == report.change_id)
            if changed != report.service:
                found.append(f"{report.change_id} changed {changed}, but you name {report.service}. If this change is the cause, "
                             f"the service is {changed}. If it is not, set change_id to null.")
    if report.fix == "rollback_change" and not report.change_id:
        found.append("rollback_change needs a change_id.")
    return found
