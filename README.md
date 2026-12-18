# AI Incident Investigator

An LLM agent that finds out why a service broke. It reads logs, metrics and recent changes, names the root cause with quoted evidence, and asks a person before it fixes anything.

![Web page with the shop error rate, the diagnosis, its evidence, and the recovery after the fix](docs/screenshot.png)

*The AI agent (`qwen3.5:4b`, running locally) on incident INC-136: a migration dropped two indexes, and the symptom was a full connection pool in checkout. The page replays the agent's saved run from `results/qwen3.5-4b.dev.json`.*

### Demo video

https://github.com/user-attachments/assets/b4623a7f-17f8-46f3-8886-b0e1551bdf30

*A 71-second walkthrough of the same saved run on INC-136, sped up, with subtitles. Music: "Tech House | Space Jam" by TurtleBeats (Pixabay).*

## Why this is hard

The loudest error is often far from the cause. When a database index is lost, checkout reports "no free connections", payments time out and the shop shows error 500. Nothing says "index". An engineer has to follow the calls between services, and so does this agent.

## How it works

```mermaid
flowchart LR
  A[Alert] --> T[Think: LLM picks the next check]
  T --> C[Act: read-only tools]
  C --> T
  C -->|report| V{Are all quotes real?}
  V -->|no, send back| T
  V -->|yes| P{Person approves?}
  P -->|yes| F[Apply the fix]
  P -->|no| S[Stop, nothing changed]
```

- **Agent:** a [LangGraph](investigator/agent.py) loop with a limit of 14 turns. If the model goes in circles, the tools are closed and it has to report.
- **Tools:** six [read-only tools](investigator/tools.py) for service links, metrics, logs and changes.
- **Evidence check:** every claim must quote a tool result word for word. [Plain code](investigator/report.py) compares the strings, and a report with an invented quote goes back to the agent, up to two times. After that it is accepted but marked as unchecked. This proves that the evidence exists, not that the conclusion is right. The benchmark measures that.
- **Human approval:** the graph pauses before any fix. No tool can change the system.
- **MCP server:** the same tools work in Claude Desktop, VS Code and other MCP clients.

## The test shop

The incidents come from a [simulated online shop](investigator/simulator.py) with seven services. It is a simulation, not real production data. A fault changes one mechanism, such as a connection pool or a certificate, and the symptoms then follow from how the services depend on each other. Every incident also has unrelated changes and harmless warnings as distractions.

There are 39 incidents: 13 kinds of fault in 3 versions each. Version "a" (13 incidents) is for development. Versions "b" and "c" (26 incidents) are held out for testing, and "c" hides an unrelated change right before the failure.

## Results on the 26 held-out incidents

<!-- results:start -->
| Investigator | Root cause | Right change | Fix works | Tool calls | Seconds | Tokens |
|---|---|---|---|---|---|---|
| latest_change | 7/26 (27%) | 13/26 (50%) | 12/26 (46%) | 1.0 | 0.0 | 0 |
| qwen3.5:4b | 20/26 (77%) | 24/26 (92%) | 24/26 (92%) | 10.3 | 260.4 | 31,689 |
| rules | 21/26 (81%) | 21/26 (81%) | 21/26 (81%) | 2.0 | 0.0 | 0 |
<!-- results:end -->

- **Root cause:** the fault type and the service are both right.
- **Right change:** it names the exact change, or correctly says that no change was responsible.
- **Fix works:** applying the suggested fix makes the simulated shop recover.

`latest_change` blames whatever changed last. `rules` matches known error messages, written from the 13 development incidents only. The AI agent is `qwen3.5:4b` (4B parameters, 4-bit), running for free on a laptop (RTX 3050, 16 GB RAM) through Ollama. Seconds and tokens are averages per incident.

**What this shows**

- **The fix is what matters, and there the agent is ahead:** it suggested a working fix for 24 of 26 incidents, against 21 for the rules. It found the cause of 3 incidents that the rules got wrong.
- **It is slightly worse at naming the exact fault type:** 20 of 26 against 21. It confuses neighbouring faults, such as a cache that is down with one that cannot be reached, or a traffic spike with the slow database it causes. In 5 of those 6 misses it still chose a fix that worked.
- **Two answers would not have helped:** once it called a wrong cache address a dead cache, and once it found the right fault but left out the change to roll back. Both times the fix would not have helped, and a person reviewing the evidence should catch it before approving.
- **Its evidence held up:** in 23 of 26 reports every quote was found in the tool results. The other 3 reports are marked as unchecked on the page.
- **It is slow on this hardware:** about 4 minutes per incident, against no time at all for the rules.

**How the test was kept fair.** The agent's prompts and checks were changed only after looking at the 13 development incidents. The 26 test incidents were run once, after the last change, and nothing was changed afterwards.

**Development set (13 incidents)**

| Investigator | Root cause | Right change | Fix works | Tool calls | Seconds | Tokens |
|---|---|---|---|---|---|---|
| latest_change | 4/13 (31%) | 7/13 (54%) | 6/13 (46%) | 1.0 | 0.0 | 0 |
| qwen3.5:4b | 11/13 (85%) | 12/13 (92%) | 13/13 (100%) | 9.5 | 192.1 | 23,750 |
| rules | 13/13 (100%) | 12/13 (92%) | 13/13 (100%) | 2.0 | 0.0 | 0 |

The rules score 13 of 13 here because they were written from these incidents.

**Earlier attempts.** A 2B model (`qwen3.5:2b`) found the exact cause in 1 of 7 development incidents before that run was stopped, and often gave no report at all. Running that model is what led to most of the safeguards in the agent: sending back reports whose evidence does not match, stopping repeated tool calls, and forcing a report when the model goes in circles. The raw results are in `results/history/`.

## Run it

You need Python 3.11 or newer. On Windows, double-click `start.bat`. Anywhere else:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env        # then fill in LLM_MODEL and LLM_API_KEY
python -m investigator.web  # http://localhost:8000
```

Without an AI model, the page still works with the keyword rules.

**Free local model.** Install [Ollama](https://ollama.com), run `ollama pull qwen3.5:4b`, and set the context length in Ollama's settings to 16K or more. Then use the Ollama lines from `.env.example` in your `.env`. This is the setup behind the results above.

**Docker.** Inside a container, `localhost` is the container itself, so `.env.docker` reaches Ollama on your computer through `host.docker.internal`. On Windows, `docker_test.bat` does the same and writes its output to `docker_test.log`.

```bash
docker build -t incident-investigator .
docker run --rm -p 8001:8000 --env-file .env.docker incident-investigator   # http://localhost:8001
```

For a cloud model, use `--env-file .env` instead.

**Benchmark.** Progress is saved, so a run stopped by a rate limit continues where it left off.

```bash
python -m investigator.bench --split dev --limit 3   # quick try
python -m investigator.bench                         # 26 held-out incidents
python -m investigator.bench --table                 # comparison table
```

**MCP.** Add this to your MCP client, using the full path to the Python in `.venv`:

```json
{"mcpServers": {"incidents": {"command": "/path/to/.venv/bin/python", "args": ["-m", "investigator.mcp_server"]}}}
```

On Windows the command is `C:\path\to\.venv\Scripts\python.exe`.

## Limits

- The shop is simulated and its logs are cleaner than real ones, so scores here will not carry over directly to production.
- Every incident has exactly one cause. Real ones can have several.
- The web page keeps investigations in memory, so a restart clears them.
- On a laptop the local model takes about 4 minutes per incident.

## License

MIT
