"""Built-in tools."""
from __future__ import annotations

import ast
import hashlib
import html
import operator
import os
import re
import tempfile
from pathlib import Path

import httpx
from sqlalchemy import func, select

from .. import db, events, memory, net, secrets
from ..models import Evidence, Run, Task
from .registry import ToolContext, ToolError, obj, tool

STR = {"type": "string", "minLength": 1, "maxLength": 300}


# ---------------------------------------------------------------- web

def record_source(ctx: ToolContext, url: str, title: str, text: str, fetched: bool) -> str:
    """Add a page to the run's evidence ledger and return its short reference, such as S3."""
    with db.session() as s:
        row = s.scalar(select(Evidence).where(Evidence.run_id == ctx.run_id, Evidence.url == url))
        if row is None:
            n = s.scalar(select(func.count()).select_from(Evidence).where(Evidence.run_id == ctx.run_id)) or 0
            row = Evidence(run_id=ctx.run_id, task_id=ctx.task_id, ref=f"S{n + 1}", url=url)
            s.add(row)
            events.emit(s, "source.found", title or url, ctx.run_id, ref=row.ref, url=url)
        if fetched or not row.fetched:
            row.title, row.text, row.fetched = title or row.title or url, text, fetched or bool(row.fetched)
            row.content_hash = hashlib.sha256(text.encode()).hexdigest()
            row.retrieved_at = db.now()
        return row.ref


_STOP = set("the and for with from that this how what who why are can does best top guide about into your their our web search market markets".split())


def _terms(text: str) -> list[str]:
    """Rough word stems, enough to tell whether a result is about the query."""
    return list(dict.fromkeys(re.sub(r"(ings?|ies|es|s|ed|y)$", "", w) for w in re.findall(r"[a-z][a-z0-9]{2,}", text.lower()) if w not in _STOP))


def on_topic(query: str, hits: list[dict]) -> list[dict]:
    """Encyclopedia search matches stray words deep in long pages. Keep a hit only if its title or snippet is about the query."""
    want = _terms(query)
    need = min(2, len(want))
    return [h for h in hits if sum(any(t.startswith(w) for t in _terms(f"{h['title']} {h['text']}")) for w in want) >= need]


async def _search_open(c: httpx.AsyncClient, query: str) -> list[dict]:
    """No-key search: Wikipedia for background and Hacker News for practitioner discussion."""
    out: list[dict] = []
    query = " ".join(re.findall(r"[\w'-]+", query)[:6])  # models paste keyword lists, which match everything
    r = await c.get("https://en.wikipedia.org/w/api.php", params={
        "action": "query", "list": "search", "srsearch": query, "format": "json", "srlimit": 8})
    r.raise_for_status()
    for h in r.json().get("query", {}).get("search", []):
        out.append({"url": "https://en.wikipedia.org/wiki/" + h["title"].replace(" ", "_"), "title": h["title"],
                    "text": html.unescape(re.sub(r"<[^>]+>", "", h["snippet"]))})
    out = on_topic(query, out)[:4]
    words = [w for w in re.findall(r"[\w-]+", query) if w.lower() not in _STOP]
    for q in dict.fromkeys([" ".join(words), " ".join(words[:2])]):  # it needs every word to match, so retry shorter
        r = await c.get("https://hn.algolia.com/api/v1/search", params={"query": q, "tags": "story", "hitsPerPage": 5})
        hits = [h | {"text": ""} for h in r.json().get("hits", []) if h.get("url") and h.get("title")] if r.is_success else []
        hits = on_topic(query, hits)
        if hits:
            for h in hits:
                out.append({"url": h["url"], "title": h["title"],
                            "text": f"Linked on Hacker News, {h.get('points') or 0} points, {h.get('created_at', '')[:10]}"})
            break
    return out


async def _search_searxng(c: httpx.AsyncClient, ctx: ToolContext, query: str) -> list[dict]:
    r = await c.get(f"{ctx.settings.searxng_url}/search", params={"q": query, "format": "json"})
    r.raise_for_status()
    return [{"url": h["url"], "title": h.get("title", ""), "text": h.get("content", "")}
            for h in r.json().get("results", [])[:8]]


async def _search_brave(c: httpx.AsyncClient, query: str) -> list[dict]:
    key = secrets.get("search:brave")
    if not key:
        raise ToolError("Brave Search is selected but no key is saved in Settings.")
    r = await c.get("https://api.search.brave.com/res/v1/web/search", params={"q": query, "count": 8},
                    headers={"X-Subscription-Token": key})
    r.raise_for_status()
    return [{"url": h["url"], "title": h.get("title", ""), "text": re.sub(r"<[^>]+>", "", h.get("description", ""))}
            for h in r.json().get("web", {}).get("results", [])]


@tool("web.search", "Search the web. Returns numbered sources. Use 2 to 6 plain keywords.", obj(query=STR), "read",
      egress=True, untrusted=True)
async def web_search(ctx: ToolContext, args: dict) -> dict:
    try:
        async with httpx.AsyncClient(timeout=20, headers={"User-Agent": net.UA}) as c:
            if ctx.settings.search_backend == "searxng":
                hits = await _search_searxng(c, ctx, args["query"])
            elif ctx.settings.search_backend == "brave":
                hits = await _search_brave(c, args["query"])
            else:
                hits = await _search_open(c, args["query"])
    except httpx.HTTPError as e:
        raise ToolError(f"Search failed ({type(e).__name__}).") from e
    results = []
    for h in hits:
        if not h["url"].startswith(("http://", "https://")):
            continue
        ref = record_source(ctx, h["url"], h["title"], h["text"], fetched=False)
        results.append({"ref": ref, "title": h["title"][:120], "url": h["url"], "snippet": h["text"][:240]})
    return {"results": results, "note": "" if results else "Nothing found. Try fewer, simpler keywords."}


@tool("web.fetch", "Open one source from the search results and read its text.", obj(url=STR | {"maxLength": 2000}),
      "read", egress=True, untrusted=True)
async def web_fetch(ctx: ToolContext, args: dict) -> dict:
    url = args["url"]
    with db.session() as s:
        known = s.scalar(select(Evidence).where(Evidence.run_id == ctx.run_id, Evidence.url == url))
        run, task = s.get(Run, ctx.run_id), s.get(Task, ctx.task_id)
        # A model may only open links that search or the user supplied, so it cannot smuggle data out in a URL.
        if known is None and url not in f"{run.prompt} {task.mission}":
            raise ToolError("Only links from search results or from your own request can be opened.")
        if known is not None and known.fetched:
            return {"ref": known.ref, "title": known.title, "text": known.text[: ctx.result_chars], "cached": True}
    try:
        final, ctype, body = await net.fetch(url)
    except net.FetchError as e:
        raise ToolError(str(e)) from e
    title, text = net.to_text(body, ctype)
    if len(text) < 80:
        raise ToolError("The page has no readable text. It may need a browser.")
    text = re.sub(r"\A(?:Jump to content|From Wikipedia, the free encyclopedia|\s)+", "", text)
    ref = record_source(ctx, url, title, text[:60_000], fetched=True)
    return {"ref": ref, "title": title, "url": final, "text": text[: ctx.result_chars]}


# ---------------------------------------------------------------- calculation

_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.USub: operator.neg, ast.UAdd: operator.pos}


def calculate(expression: str) -> float:
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and type(n.value) in (int, float):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Pow):
            base, exp = ev(n.left), ev(n.right)
            if abs(exp) > 100 or abs(base) > 1e6:
                raise ValueError("power too large")
            return base ** exp
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.operand))
        raise ValueError("only numbers and + - * / // % ** ( ) are allowed")
    return ev(ast.parse(expression.replace(",", "").strip(), mode="eval"))


@tool("calculate", "Do exact arithmetic, for example 1000000 / (49 * 12).", obj(expression=STR), "read")
async def calc(ctx: ToolContext, args: dict) -> dict:
    try:
        return {"expression": args["expression"], "result": calculate(args["expression"])}
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError, RecursionError) as e:
        raise ToolError(f"Could not calculate that: {e}") from e


# ---------------------------------------------------------------- memory

@tool("memory.search", "Look up what Winchester remembers about the user, goals and past work.", obj(query=STR), "read")
async def memory_search(ctx: ToolContext, args: dict) -> dict:
    with db.session() as s:
        task = s.get(Task, ctx.task_id)
        used, withheld = memory.select_context(s, ctx.settings, args["query"], task, limit=6)
    return {"memories": [{"title": m["title"], "content": m["content"], "standing": m["standing"]} for m in used],
            "withheld": len(withheld)}


@tool("memory.suggest", "Suggest something worth remembering. It is saved as unconfirmed until the user confirms it.",
      obj(title=STR, content=STR | {"maxLength": 1000}), "draft")
async def memory_suggest(ctx: ToolContext, args: dict) -> dict:
    with db.session() as s:
        m = memory.create(s, title=args["title"], content=args["content"], scope="knowledge", source="agent",
                          source_ref=ctx.run_id, standing="inferred", confidence=0.4)
        return {"saved": m.id, "standing": "inferred"}


# ---------------------------------------------------------------- workspace files

def workspace_path(ctx: ToolContext, relative: str) -> Path:
    root = Path(ctx.settings.workspace_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    path = (root / relative).resolve()
    if path != root and root not in path.parents:
        raise ToolError("That path is outside the workspace folder.")
    if any(part.startswith(".") for part in path.relative_to(root).parts):
        raise ToolError("Hidden files are off limits.")
    return path


@tool("workspace.list", "List files in the workspace folder.", obj(folder={"type": "string", "maxLength": 300}), "read")
async def ws_list(ctx: ToolContext, args: dict) -> dict:
    path = workspace_path(ctx, args["folder"] or ".")
    if not path.is_dir():
        raise ToolError("No such folder in the workspace.")
    items = sorted(p for p in path.iterdir() if not p.name.startswith("."))[:100]
    return {"files": [{"name": p.name + ("/" if p.is_dir() else ""), "bytes": p.stat().st_size} for p in items]}


@tool("workspace.read", "Read a text file from the workspace folder.", obj(path=STR), "read", untrusted=True)
async def ws_read(ctx: ToolContext, args: dict) -> dict:
    path = workspace_path(ctx, args["path"])
    if not path.is_file():
        raise ToolError("No such file in the workspace.")
    if path.stat().st_size > 2_000_000:
        raise ToolError("That file is too large to read.")
    try:
        text = path.read_text("utf-8")
    except UnicodeDecodeError as e:
        raise ToolError("That is not a text file.") from e
    return {"path": args["path"], "text": text[: ctx.result_chars], "truncated": len(text) > ctx.result_chars}


@tool("workspace.write", "Create or replace a text file in the workspace folder. The old version is kept.",
      obj(path=STR, content={"type": "string", "maxLength": 200_000}), "reversible_write")
async def ws_write(ctx: ToolContext, args: dict) -> dict:
    path = workspace_path(ctx, args["path"])
    if path.is_dir():
        raise ToolError("That is a folder.")
    path.parent.mkdir(parents=True, exist_ok=True)
    data = args["content"].encode()
    backup = None
    if path.exists():
        root = Path(ctx.settings.workspace_dir).resolve()
        folder = root / ".winchester-backups"
        folder.mkdir(exist_ok=True)
        backup = folder / f"{db.now():%Y%m%dT%H%M%S%f}-{path.name}"
        backup.write_bytes(path.read_bytes())
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".winchester-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except OSError:
        Path(tmp).unlink(missing_ok=True)
        raise
    if path.read_bytes() != data:
        raise ToolError("The file on disk does not match what was written.")
    return {"path": args["path"], "bytes": len(data), "backup": str(backup) if backup else None,
            "readback": f"Read back {len(data)} bytes; contents match."}
