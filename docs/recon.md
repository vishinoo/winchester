# Audit of related projects

Checked on 29 December 2026 from each project's GitHub data and published docs. Numbers are what GitHub showed that day. None of these is bundled with Winchester except the MCP Python SDK.

"Not checked" means exactly that. Install size and runtime network traffic were not measured for any project.

| Project | Licence | Stars | Open issues | Latest release | Published advisories | Decision |
|---|---|---|---|---|---|---|
| [OpenClaw](https://github.com/openclaw/openclaw) | MIT | 397k | 10,268 | v2026.12.23 | 100 or more | Optional connector |
| [LangGraph](https://github.com/langchain-ai/langgraph) | MIT | 47k | 568 | Not checked | 14 | Not used |
| [Codex](https://github.com/openai/codex) | Apache-2.0 | 140k | 31,515 | rust-v0.180.0 | 1 | Not used |
| [OpenHands](https://github.com/OpenHands/OpenHands) | MIT | 97k | 1,552 | v1.60.0 | 1 | Not used |
| [Ollama](https://github.com/ollama/ollama) | MIT | 192k | 5,428 | v0.40.26 | 0 | Default model runner |
| [Letta](https://github.com/letta-ai/letta) | Apache-2.0 | 26k | 0 | 0.16.8, May 2026 | Not checked | Not used |
| [n8n](https://github.com/n8n-io/n8n) | Custom, not open source | 216k | Not checked | v3.7.6 | 100 or more | Reachable by webhook |
| [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) | MIT | Not checked | Not checked | v2.4.1 | 12 | Used |
| [Playwright](https://github.com/microsoft/playwright) | Apache-2.0 | 104k | Not checked | v1.66.1 | 0 | Optional, through MCP |
| [browser-use](https://github.com/browser-use/browser-use) | MIT | 125k | Not checked | 1.0.12 | 1 | Not used |

GitHub's advisory count stops at 100 per page, so "100 or more" is a floor. Many advisories can also mean a project is well examined.

## What each project says it sends home

| Project | Documented behaviour |
|---|---|
| OpenClaw | Daily update check, installation count and update outcome are on by default. Feature statistics are off. It says none include messages, prompts or credentials. |
| Ollama | Says it does not see prompts when models run locally. Cloud models do process them. `OLLAMA_NO_CLOUD=1` turns cloud features off. |
| Letta | Basic anonymous telemetry, with an opt-out setting. |
| browser-use | Anonymous usage statistics with an opt-out, including visited addresses without their query strings. |
| n8n | Has telemetry. Its contents and settings were not checked. |
| Others | Not checked. |

## Reasons

- **OpenClaw** is the widest set of channels and tools, and it is a privileged gateway: its token gives full owner access. It stays outside Winchester, off by default, behind Winchester's own approvals. Its repository is about 24 GB, so nothing is vendored.
- **LangGraph** would add a second store of run state. See decision 1 in [architecture](architecture.md).
- **Codex and OpenHands** are coding agents. Winchester does not run code.
- **Letta** would replace the memory that you can read and edit directly. Its last push was in October 2026.
- **n8n** has a fair-code licence, so it cannot be bundled. A webhook reaches it.
- **browser-use** needs a stronger model than a small local one to be reliable.
