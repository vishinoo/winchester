"""Connectors: MCP servers, an OpenClaw gateway and outgoing webhooks, all behind the same policy."""
from __future__ import annotations

import asyncio
import shlex
from urllib.parse import urlparse

import httpx

from .. import db, events, secrets
from ..models import Connector
from ..settings import is_loopback
from .registry import OutcomeUnknown, ToolContext, ToolError, obj


def check_url(url: str) -> str:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("Enter a full http(s) address.")
    if p.scheme == "http" and not is_loopback(url):
        raise ValueError("Use https for anything that is not on this Mac.")
    return url.rstrip("/")


def secret_name(connector_id: str) -> str:
    return f"connector:{connector_id}"


# ---------------------------------------------------------------- MCP

def _mcp_client(kind: str, config: dict, token: str | None):
    import httpx2
    from mcp import Client, StdioServerParameters
    from mcp.client.streamable_http import streamable_http_client

    if kind == "mcp_stdio":
        argv = shlex.split(config["command"])
        # The SDK passes only a minimal environment, so server processes do not inherit our secrets.
        env = {config["secret_env"]: token} if token and config.get("secret_env") else None
        return Client(StdioServerParameters(command=argv[0], args=argv[1:], env=env), read_timeout_seconds=60)
    if token:
        http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=60)
        return Client(streamable_http_client(config["url"], http_client=http), read_timeout_seconds=60)
    return Client(config["url"], read_timeout_seconds=60)


async def mcp_list(kind: str, config: dict, token: str | None) -> list[dict]:
    async with asyncio.timeout(60):
        async with _mcp_client(kind, config, token) as c:
            listed = await c.list_tools()
    return [{"name": t.name, "description": t.description or "", "input_schema": t.input_schema} for t in listed.tools]


async def mcp_call(kind: str, config: dict, token: str | None, name: str, args: dict, limit: int) -> dict:
    started = False
    try:
        async with asyncio.timeout(180):
            async with _mcp_client(kind, config, token) as c:
                started = True
                r = await c.call_tool(name, args)
    except Exception as e:
        cause = e.exceptions[0] if isinstance(e, ExceptionGroup) else e
        if started:
            raise OutcomeUnknown(f"The connection dropped during the call ({type(cause).__name__}).") from e
        raise ToolError(f"Could not start the MCP server ({type(cause).__name__}).") from e
    text = "\n".join(getattr(b, "text", f"[{b.type}]") for b in r.content)
    if r.is_error:
        raise ToolError(text[:500] or "The tool reported an error.")
    return {"text": text[:limit], "truncated": len(text) > limit}


# ---------------------------------------------------------------- OpenClaw

async def openclaw_health(config: dict, token: str | None) -> str:
    async with httpx.AsyncClient(timeout=8, trust_env=False) as c:
        r = await c.get(f"{config['url']}/readyz", headers=_bearer(token))
    if r.status_code != 200:
        raise ToolError(f"The gateway answered {r.status_code}, so it is not ready.")
    return "Gateway is ready."


async def openclaw_call(config: dict, token: str | None, name: str, args: dict, key: str, limit: int) -> dict:
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=5), trust_env=False) as c:
            r = await c.post(f"{config['url']}/tools/invoke", headers=_bearer(token),
                             json={"tool": name, "args": args, "idempotencyKey": key})
    except (httpx.ConnectError, httpx.ConnectTimeout) as e:
        raise ToolError("The OpenClaw gateway is not running.") from e
    except httpx.HTTPError as e:
        raise OutcomeUnknown("The OpenClaw gateway stopped responding during the call.") from e
    if r.status_code == 404:
        raise ToolError("OpenClaw's own policy does not allow this tool.")
    if r.status_code in (401, 403):
        raise ToolError("OpenClaw refused the saved token.")
    if r.status_code >= 500:
        raise OutcomeUnknown(f"OpenClaw failed during the call ({r.status_code}).")
    if r.status_code >= 400:
        raise ToolError(f"OpenClaw rejected the call ({r.status_code}).")
    return {"text": r.text[:limit], "truncated": len(r.text) > limit}


def _bearer(token: str | None) -> dict:
    return {"Authorization": f"Bearer {token}"} if token else {}


# ---------------------------------------------------------------- webhook

WEBHOOK_TOOL = {"name": "send", "description": "Send a short text message to this webhook.", "enabled": True,
                "tier": "external", "input_schema": obj(text={"type": "string", "minLength": 1, "maxLength": 4000})}


async def webhook_send(url: str | None, config: dict, args: dict) -> dict:
    if not url:
        raise ToolError("This webhook has no address saved.")
    try:
        async with httpx.AsyncClient(timeout=30, trust_env=False) as c:
            r = await c.post(url, json={config.get("field") or "text": args["text"]})
    except (httpx.ConnectError, httpx.ConnectTimeout) as e:
        raise ToolError("Could not reach the webhook.") from e
    except httpx.HTTPError as e:
        raise OutcomeUnknown("The webhook stopped responding, so the message may have been sent.") from e
    if r.status_code >= 500:
        raise OutcomeUnknown(f"The webhook failed ({r.status_code}), so the message may have been sent.")
    if not r.is_success:
        raise ToolError(f"The webhook refused the message ({r.status_code}).")
    return {"status": r.status_code, "readback": f"The webhook accepted the message ({r.status_code})."}


# ---------------------------------------------------------------- dispatch

def runner_for(connector_id: str, tool_name: str):
    async def run(ctx: ToolContext, args: dict) -> dict:
        with db.session() as s:
            c = s.get(Connector, connector_id)
            if c is None or not c.enabled:
                raise ToolError("This connector is turned off.")
            kind, config = c.kind, dict(c.config)
        secret = secrets.get(secret_name(connector_id))
        if kind == "webhook":
            return await webhook_send(secret, config, args)
        if kind == "openclaw":
            from ..policy import action_hash
            return await openclaw_call(config, secret, tool_name, args,
                                       f"{ctx.task_id}:{action_hash(tool_name, args)[:24]}", ctx.result_chars)
        return await mcp_call(kind, config, secret, tool_name, args, ctx.result_chars)
    return run


async def check(connector_id: str) -> None:
    """Test a connector and refresh its tool list. New tools start disabled and in the strictest usable tier."""
    with db.session() as s:
        c = s.get(Connector, connector_id)
        kind, config, existing = c.kind, dict(c.config), {t["name"]: t for t in c.tools}
    secret = secrets.get(secret_name(connector_id))
    tools, health, detail = list(existing.values()), "ok", ""
    try:
        if kind == "webhook":
            tools = [WEBHOOK_TOOL]
            detail = "Address saved. It is only contacted when you approve a message." if secret else ""
            if not secret:
                raise ToolError("No address saved.")
        elif kind == "openclaw":
            detail = await openclaw_health(config, secret)
        else:
            found = await mcp_list(kind, config, secret)
            tools = []
            for t in found:
                old = existing.get(t["name"])
                same = old and old.get("input_schema") == t["input_schema"] and old.get("description") == t["description"]
                # A tool that changed its description or inputs must be reviewed again before use.
                tools.append({**t, "tier": old["tier"] if same else "external", "enabled": bool(same and old["enabled"])})
            detail = f"{len(tools)} tools available."
    except Exception as e:
        cause = e.exceptions[0] if isinstance(e, ExceptionGroup) else e
        health = "error"
        detail = str(cause)[:300] if isinstance(cause, ToolError) else f"Could not connect ({type(cause).__name__})."
    with db.session() as s:
        c = s.get(Connector, connector_id)
        if c is None:
            return
        c.tools, c.health, c.health_detail, c.checked_at = tools, health, detail, db.now()
        events.emit(s, "connector.checked", f"{c.name}: {detail}", connector_id=c.id, health=health)
