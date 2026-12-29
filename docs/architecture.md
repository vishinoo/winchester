# How Winchester is built

One Python process serves the API, runs the agents, fires schedules and serves the built interface. One SQLite database holds all state.

```
Browser (React) ── HTTP + live events ── FastAPI on 127.0.0.1:8420
                                          ├─ planner     request → questions → typed plan
                                          ├─ engine      runs tasks, pauses, resumes, recovers
                                          ├─ policy      decides what needs approval
                                          ├─ tools       web, files, memory, MCP, OpenClaw, webhooks
                                          ├─ scheduler   due times, missed runs, event triggers
                                          ├─ providers   Ollama, OpenAI-compatible, Claude, mock
                                          └─ SQLite      state, events, search index
```

| Code | Purpose |
|---|---|
| `backend/winchester/planner.py` | Questions, the business validation template, plan repair |
| `backend/winchester/engine.py` | Run and task states, approvals, crash recovery, verification |
| `backend/winchester/policy.py` | Risk levels and approval rules |
| `backend/winchester/effects.py` | Source checking, calculations, saved documents |
| `backend/winchester/tools/` | Built-in tools and connectors |
| `backend/winchester/scheduler.py` | Schedules and triggers |
| `backend/winchester/migrations/` | Database changes, applied at start |
| `frontend/src/pages/` | One file per screen |

## Decisions

### 1. Winchester owns its run state, not a framework

LangGraph has durable checkpoints, but pausing, approvals, schedules and the audit log would then live in two places that can disagree after a crash. A small state machine in the same database as everything else can be recovered with one read. The cost is that we maintain it, so it has the most tests.

### 2. Models propose, code decides

Small local models word things well and get structure wrong. In testing, `qwen2.5:3b` invented task dependencies, wrote 5% as `0.05` and named a goal "Request Restatement". So amounts, dates, plan limits, dependency repair, unit economics, citation checks and approvals are all code. Business goals use a fixed nine-task template, and your change requests steer that template instead of replacing it.

### 3. One local generation at a time

Two generations at once on an 8 GB Mac swap memory and finish later. Tasks overlap on web and tool work, and take turns on the model.

### 4. OpenClaw is an optional tool provider

It covers many channels and tools, but its gateway token is an owner credential with no approval step of its own. Winchester calls one named tool at a time through its HTTP API and applies its own policy first. Nothing depends on OpenClaw being installed.

### 5. Actions happen at most once

Each external call is recorded before it is sent. If Winchester stops in between, the call is marked "outcome unknown" and is never retried without you.

### 6. Real progress is separate from activity

Goal progress reads only the outcomes table, which only you write to. Runs, tasks and documents are shown as activity.

### 7. Text search, no embeddings yet

Memory uses SQLite full-text search. An embedding model would compete for memory on this Mac. Meaning-based search is not built.

### 8. Changes from the original brief

- The brief assumed a 2019 Intel MacBook Air with 16 GB. This was built and tested on an M2 with 8 GB.
- Interface components are written in the repository in the shadcn style. The shadcn package itself is not used.
- The browser tool is Microsoft's Playwright MCP server, added from Integrations when you want it.

## Changing the database

Edit `backend/winchester/models.py`, add a numbered file next to `migrations/versions/0001_initial_schema.py` that makes the same change, and run `./winch test`. Migrations run when Winchester starts. `./winch update` backs up the database first.
