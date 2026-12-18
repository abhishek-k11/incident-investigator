import json

import pytest
from fastapi.testclient import TestClient

from investigator import llm
from investigator.mcp_server import server
from investigator.scenarios import SCENARIOS
from investigator.web import app

client = TestClient(app)


def start(sid):
    run = client.post("/api/runs", json={"incident": SCENARIOS[sid].public_id, "engine": "rules"}).json()["run"]
    lines = client.get(f"/api/runs/{run}/events").text.strip().split("\n\n")
    return run, [json.loads(x.removeprefix("data: ")) for x in lines]


def test_web_flow_from_alert_to_recovery():
    run, events = start("leak-a")
    assert [e["type"] for e in events] == ["tool", "tool", "report", "end"]
    result = client.post(f"/api/runs/{run}/decision", json={"approved": True}).json()
    assert result["resolved"] and result["charts"]["errors"][-1] < 2
    assert client.post(f"/api/runs/{run}/decision", json={"approved": True}).status_code == 409


def test_rejected_fix_changes_nothing():
    run, _ = start("leak-a")
    result = client.post(f"/api/runs/{run}/decision", json={"approved": False}).json()
    assert not result["resolved"] and result["fix_index"] is None


def test_web_errors(monkeypatch):
    monkeypatch.setattr(llm, "configured", lambda: False)
    assert client.get("/api/incidents/INC-999").status_code == 404
    assert client.post("/api/runs", json={"incident": "INC-101", "engine": "llm"}).status_code == 400
    assert client.get("/").status_code == 200


@pytest.mark.anyio
async def test_mcp_server():
    from mcp.client import Client

    async with Client(server) as mcp:
        tools = {t.name: t for t in (await mcp.list_tools()).tools}
        assert set(tools) == {"open_incident", "check_report", "list_services", "read_metrics", "summarize_logs",
                              "search_logs", "list_changes", "read_change"}
        assert "self" not in json.dumps(tools["read_metrics"].input_schema)
        opened = await mcp.call_tool("open_incident", {"incident_id": "INC-112"})
        assert "Alert at" in opened.content[0].text
        logs = await mcp.call_tool("summarize_logs", {"last_minutes": 10})
        assert logs.content[0].text.startswith("[E1]")


@pytest.fixture
def anyio_backend():
    return "asyncio"
