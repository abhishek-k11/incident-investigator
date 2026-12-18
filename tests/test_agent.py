"""Agent tests with a scripted stand-in for the LLM. They prove the machinery works.
They say nothing about how good a real model is; the benchmark measures that."""

import json

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from investigator.agent import MAX_TURNS, LLMInvestigator
from investigator.scenarios import SCENARIOS
from investigator.simulator import culprit_id, simulate
from investigator.tools import Toolbox


class Scripted(BaseChatModel):
    script: list
    seen: list = []

    @property
    def _llm_type(self):
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(messages)
        calls = self.script[min(len(self.seen) - 1, len(self.script) - 1)]
        message = AIMessage("", tool_calls=[{"name": n, "args": a, "id": f"{len(self.seen)}-{i}"} for i, (n, a) in enumerate(calls)])
        return ChatResult(generations=[ChatGeneration(message=message)])


def setup(script, applied=None):
    sc = SCENARIOS["leak-a"]
    tel = simulate(sc)
    cid = culprit_id(sc, tel)
    llm = Scripted(script=[[(n, {k: cid if v == "CID" else v for k, v in a.items()}) for n, a in turn] for turn in script], seen=[])
    return LLMInvestigator(llm, Toolbox(tel), applied.append if applied is not None else None), llm, cid


def report(quote="waiting for a database connection", **changes):
    return ("submit_report", {"category": "connection_leak", "service": "checkout", "change_id": "CID", "summary": "Connections leak.",
                              "fix": "rollback_change", "evidence": [{"id": "E1", "quote": quote}, {"id": "E2", "quote": "conn = pool.getconn()"}], **changes})


LOOK = [("summarize_logs", {}), ("read_change", {"change_id": "CID"})]


def test_waits_for_a_person_then_applies_the_fix():
    applied = []
    agent, _, cid = setup([LOOK, [report()]], applied)
    events = list(agent.run())
    assert [e["type"] for e in events] == ["tool", "tool", "report"]
    assert agent.verified and agent.report.change_id == cid
    assert applied == []
    agent.decide(True)
    assert [r.change_id for r in applied] == [cid]


def test_rejecting_changes_nothing():
    applied = []
    agent, _, _ = setup([LOOK, [report()]], applied)
    list(agent.run())
    agent.decide(False)
    assert applied == []


def test_invented_quote_is_sent_back():
    agent, llm, _ = setup([LOOK, [report(quote="database is on fire")], [report()]])
    events = list(agent.run())
    assert [e["type"] for e in events][-2:] == ["sent_back", "report"]
    assert "not in that tool result" in llm.seen[-1][-1].content
    assert agent.verified


def test_stubborn_invention_is_marked_unverified():
    agent, _, _ = setup([LOOK, [report(quote="database is on fire")]])
    list(agent.run())
    assert agent.report and not agent.verified


def test_cannot_blame_a_change_it_never_read():
    agent, _, _ = setup([[("summarize_logs", {}), ("list_changes", {})], [report()], LOOK])
    assert any("before blaming it" in e.get("text", "") for e in agent.run())


def test_bad_tool_calls_do_not_crash_and_turns_are_limited():
    agent, llm, _ = setup([[("read_metrics", {"service": "moon"}), ("no_such_tool", {}), ("read_metrics", {"wrong": 1})]])
    events = list(agent.run())
    assert events[-1]["type"] == "no_report"
    assert len(llm.seen) <= MAX_TURNS
    assert events[0]["result"].startswith("Error")


def test_service_must_match_the_blamed_change():
    agent, llm, _ = setup([LOOK, [report(service="gateway")], [report()]])
    list(agent.run())
    assert "the service is checkout" in llm.seen[-1][-1].content
    assert agent.verified and agent.report.service == "checkout"


def test_repeated_call_points_to_the_first_result():
    agent, llm, _ = setup([[("list_services", {})], [("list_services", {})], LOOK])
    list(agent.run())
    assert "already have this result, see E1" in llm.seen[2][-1].content
    assert list(agent.box.evidence)[:2] == ["E1", "E2"]


def test_going_in_circles_ends_the_investigation_and_still_gets_a_report():
    agent, llm, cid = setup([LOOK, LOOK, LOOK, LOOK])
    good = dict(report()[1], change_id=cid)

    class ThenJson(Scripted):  # ignores the forced tool call, then answers in the fixed format
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            if "response_format" in kwargs.get("extra_body", {}):
                return ChatResult(generations=[ChatGeneration(message=AIMessage(json.dumps(good)))])
            return super()._generate(messages, stop, run_manager, **kwargs)

    llm = ThenJson(script=llm.script, seen=[])
    agent = LLMInvestigator(llm, agent.box)
    events = list(agent.run())
    assert events[-1]["type"] == "report" and agent.verified
    assert len(llm.seen) == 4  # look, repeat, repeat, then a refused call while closing
    assert len(agent.box.evidence) == 2


def test_wrong_metric_name_still_helps():
    agent, _, _ = setup([LOOK])
    assert "db_pool_in_use" in agent.box.read_metrics("checkout", "error_rate")
