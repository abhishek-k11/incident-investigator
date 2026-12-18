"""MCP server: lets Claude Desktop, VS Code or any MCP client investigate an incident
with the same read-only tools the agent uses. It cannot apply a fix.

    python -m investigator.mcp_server
"""

from __future__ import annotations

import functools

from mcp.server.mcpserver import MCPServer

from .report import Report, problems_with
from .scenarios import BY_PUBLIC_ID
from .simulator import simulate
from .tools import Toolbox

server = MCPServer("incident-investigator", instructions=(
    "Call open_incident first. Then use the other tools to find the root cause. Finish with check_report."))
_open: dict[str, Toolbox] = {}


def _box() -> Toolbox:
    if "box" not in _open:
        raise ValueError("Call open_incident first.")
    return _open["box"]


@server.tool()
def open_incident(incident_id: str) -> str:
    """Start investigating an incident, INC-101 to INC-139. Returns the alert."""
    if incident_id not in BY_PUBLIC_ID:
        raise ValueError("Unknown incident. Use INC-101 to INC-139.")
    _open["box"] = Toolbox(simulate(BY_PUBLIC_ID[incident_id]))
    return _open["box"].briefing


@server.tool()
def check_report(report: Report) -> str:
    """Check that every quote in a report really appears in the tool results."""
    issues = problems_with(report, _box())
    return "Problems:\n- " + "\n- ".join(issues) if issues else "All quotes are real. A person still has to approve the fix."


def _expose(name: str) -> None:
    @functools.wraps(getattr(Toolbox, name))
    def tool(self, **kwargs):
        eid, text = _box().call(name, kwargs)
        return f"[{eid}]\n{text}"

    # binding drops `self`, so clients only see the real arguments
    server.add_tool(tool.__get__(server), name=name)


for _name in ("list_services", "read_metrics", "summarize_logs", "search_logs", "list_changes", "read_change"):
    _expose(_name)


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
