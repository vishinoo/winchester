# Winchester

<img width="1024" height="1024" alt="image" src="https://github.com/user-attachments/assets/0ee0d54a-8410-48e3-80f6-4b6922564784" />

A private assistant that runs on your Mac. You describe a goal, it asks what it must, shows you a plan, then a small team of agents researches, drafts and organises the work. Progress is measured only by results you record.

Models run locally through [Ollama](https://ollama.com) by default. Anything that would send, publish or change something outside Winchester waits for your approval.

## Start

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), Node 20.19 or newer, and Ollama with one model.

```bash
git clone https://github.com/vishinoo/winchester.git
cd winchester
ollama pull qwen2.5:3b    # skip if you already have a model
./winch start
```

The first start installs what it needs, then opens http://127.0.0.1:8420. Press Control-C to stop.

## Update

```bash
./winch update
```

This backs up your data, pulls the latest version from GitHub, rebuilds and restarts. If the new version does not build, it puts the previous one back. It stops if you have uncommitted changes.

## Commands

| Command | What it does |
|---|---|
| `./winch start` | Run Winchester and open the browser |
| `./winch service on` | Keep it running in the background from login, so schedules fire |
| `./winch service off` | Stop running in the background |
| `./winch update` | Back up, pull, rebuild and restart |
| `./winch backup` | Save a copy of your data |
| `./winch restore FILE` | Go back to a saved copy; the current data is backed up first |
| `./winch test` | Run every check |
| `./winch dev` | Run with live reload while changing the code |

Schedules only run while Winchester is running and the Mac is awake. Each schedule has its own rule for missed times.

## Getting better results

A 3B model fits an 8 GB Mac, but it is a weak writer and researcher. Treat its work as a first draft. These help most:

1. **Better search.** The built-in search needs no account but only covers Wikipedia and Hacker News links. Add a Brave Search key or your own SearXNG address in Settings.
2. **A stronger model.** Settings lets you pick a different model for planning, doing and checking. "Measure" there tests speed, memory and basic skill on your Mac.
3. **A cloud model for hard jobs.** Turn off "Use only models on this Mac" and add a Claude key. Sensitive memories still never leave the Mac.

## Your data

Everything is in `~/.winchester`: the database, documents, workspace files and backups. Keys are in the macOS Keychain and are not part of backups. Never commit that folder.

## More

- [How it is built, and why](docs/architecture.md)
- [Security and known limits](docs/security.md)
- [Audit of related projects](docs/recon.md)
