"""Model adapters and the router. Every model call in Winchester goes through `complete`."""
from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx

from . import policy, secrets
from .settings import RoleModel, Settings, is_loopback

DEFAULT_CLAUDE = "claude-opus-5-6"
# USD per million tokens (input, output). Models not listed report an unknown cost, never zero.
PRICES = {
    "claude-opus-5-6": (4.0, 20.0), "claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-6": (2.0, 10.0),
    "claude-sonnet-5-5": (2.0, 10.0), "claude-fable-5-2": (8.0, 40.0), "claude-haiku-5-5": (0.1, 0.5),
}


class ProviderError(Exception):
    """A model call failed; the message is safe to show to the user."""


@dataclass
class Completion:
    text: str
    data: dict | None
    provider: str
    model: str
    is_local: bool
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = 0.0
    seconds: float = 0.0
    simulated: bool = False
    stats: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Target:
    provider: str
    model: str
    is_local: bool
    context_chars: int  # how much prompt text we allow ourselves

    @property
    def label(self) -> str:
        return f"{self.provider}/{self.model}"


def parse_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError as e:
        raise ProviderError("The model returned text that is not valid JSON.") from e
    if not isinstance(value, dict):
        raise ProviderError("The model returned JSON that is not an object.")
    return value


# ---------------------------------------------------------------- Ollama

def _is_ollama_cloud(entry: dict) -> bool:
    """Ollama can proxy hosted models through localhost. Those are cloud models, whatever the URL says."""
    name = entry.get("name") or entry.get("model") or ""
    return bool(entry.get("remote_host") or entry.get("remote_model")) or name.endswith((":cloud", "-cloud"))


async def ollama_models(settings: Settings) -> list[dict]:
    async with httpx.AsyncClient(timeout=5, trust_env=False) as c:
        r = await c.get(f"{settings.ollama_url}/api/tags")
        r.raise_for_status()
    server_local = is_loopback(settings.ollama_url)
    return [{"name": m["name"], "size": m.get("size", 0), "local": server_local and not _is_ollama_cloud(m),
             "family": m.get("details", {}).get("family", ""),
             "parameters": m.get("details", {}).get("parameter_size", ""),
             "quantization": m.get("details", {}).get("quantization_level", "")} for m in r.json().get("models", [])]


def bound(schema: dict, chars: int) -> dict:
    """Give every string a length limit so that a complete answer always fits in `chars`.

    Small models can fall into repeating themselves until they hit the token cap, which wastes minutes and yields
    nothing. The local runner enforces maxLength while generating, so this turns a lost answer into a short one.
    """
    def weight(name: str, s: dict) -> int:
        kind = s.get("type")
        if "enum" in s or kind in ("number", "integer", "boolean", "null") or "enum" in s.get("items", {}):
            return 0
        return 3 if kind == "array" or name == "body" else 1

    if "anyOf" in schema:
        return schema | {"anyOf": [bound(x, chars) for x in schema["anyOf"]]}
    if schema.get("type") == "object" or "properties" in schema:
        props = schema.get("properties", {})
        total = sum(weight(k, v) for k, v in props.items()) or 1
        return schema | {"properties": {k: bound(v, chars * (weight(k, v) or 1) // total) for k, v in props.items()}}
    if schema.get("type") == "array" and isinstance(schema.get("items"), dict):
        most = min(schema.get("maxItems", 8), 8 if schema.get("minItems", 0) <= 8 else schema["minItems"])
        return schema | {"maxItems": most, "items": bound(schema["items"], chars // max(most, 1))}
    if schema.get("type") == "string" and "enum" not in schema:
        room = max(60, min(chars, 1800))  # the runner rejects very long limits
        return schema | {"maxLength": max(min(schema.get("maxLength", room), room), schema.get("minLength", 0))}
    return schema


async def _ollama(settings: Settings, target: Target, system: str, prompt: str, schema: dict | None,
                  max_tokens: int) -> Completion:
    body: dict = {
        "model": target.model, "stream": False, "keep_alive": "10m",
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        "options": {"num_ctx": settings.ollama_context, "num_predict": max_tokens, "temperature": 0.2,
                    "repeat_penalty": 1.12},
    }
    if schema:
        body["format"] = bound(schema, max_tokens * 3)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(900, connect=5), trust_env=False) as c:
            r = await c.post(f"{settings.ollama_url}/api/chat", json=body)
    except httpx.ConnectError as e:
        raise ProviderError("Ollama is not running. Start it, then retry.") from e
    except httpx.HTTPError as e:
        raise ProviderError(f"Ollama request failed: {type(e).__name__}.") from e
    if r.status_code == 404:
        raise ProviderError(f"The model {target.model} is not installed. Run: ollama pull {target.model}")
    if r.status_code >= 400:
        raise ProviderError(f"Ollama returned {r.status_code}: {r.text[:200]}")
    d = r.json()
    text = d["message"].get("content", "")
    if d.get("done_reason") == "length" and schema:
        raise ProviderError("The model ran out of room before finishing its answer.")
    eval_s = d.get("eval_duration", 0) / 1e9
    return Completion(text, parse_json(text) if schema else None, "ollama", target.model, target.is_local,
                      d.get("prompt_eval_count", 0), d.get("eval_count", 0),
                      0.0 if target.is_local else None,
                      stats={"load_seconds": d.get("load_duration", 0) / 1e9,
                             "tokens_per_second": round(d.get("eval_count", 0) / eval_s, 1) if eval_s else None})


# ---------------------------------------------------------------- OpenAI-compatible (LM Studio, llama.cpp, vLLM…)

async def _openai(settings: Settings, target: Target, system: str, prompt: str, schema: dict | None,
                  max_tokens: int) -> Completion:
    headers = {}
    if key := secrets.get("provider:openai"):
        headers["Authorization"] = f"Bearer {key}"
    body: dict = {"model": target.model, "max_tokens": max_tokens,
                  "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
    if schema:
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "output", "schema": schema}}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(900, connect=5), trust_env=not target.is_local) as c:
            r = await c.post(f"{settings.openai_url}/chat/completions", json=body, headers=headers)
    except httpx.HTTPError as e:
        raise ProviderError(f"Could not reach {settings.openai_url}: {type(e).__name__}.") from e
    if r.status_code >= 400:
        raise ProviderError(f"{settings.openai_url} returned {r.status_code}: {secrets.redact(r.text[:200])}")
    d = r.json()
    text = d["choices"][0]["message"].get("content") or ""
    usage = d.get("usage") or {}
    return Completion(text, parse_json(text) if schema else None, "openai", target.model, target.is_local,
                      usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0),
                      0.0 if target.is_local else None)


# ---------------------------------------------------------------- Anthropic

_UNSUPPORTED = {"minLength", "maxLength", "minimum", "maximum", "minItems", "maxItems", "pattern", "default",
                "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "uniqueItems", "$schema", "title", "examples"}


def strict_schema(schema: dict) -> dict:
    """Reduce a JSON Schema to the strict subset. Free-form objects become JSON-encoded strings."""
    out = {k: v for k, v in schema.items() if k not in _UNSUPPORTED}
    if "properties" in out or out.get("type") == "object":
        if not out.get("properties"):
            return {"type": "string", "description": (out.get("description", "") + " (JSON object as a string)").strip()}
        out["properties"] = {k: strict_schema(v) for k, v in out["properties"].items()}
        out["additionalProperties"] = False
    if isinstance(out.get("items"), dict):
        out["items"] = strict_schema(out["items"])
    for key in ("anyOf", "allOf"):
        if key in out:
            out[key] = [strict_schema(x) for x in out[key]]
    return out


def anthropic_client():
    import anthropic

    return anthropic.AsyncAnthropic(api_key=secrets.get("provider:anthropic"), timeout=600)


async def _anthropic(settings: Settings, target: Target, system: str, prompt: str, schema: dict | None,
                     max_tokens: int) -> Completion:
    import anthropic

    if not secrets.has("provider:anthropic"):
        raise ProviderError("No Anthropic API key is saved. Add one in Settings.")
    output_config: dict = {"effort": "medium"}
    if schema:
        output_config["format"] = {"type": "json_schema", "schema": strict_schema(schema)}
    try:
        async with anthropic_client() as client:
            r = await client.beta.messages.create(
                model=target.model, max_tokens=16000, system=system,
                messages=[{"role": "user", "content": prompt}], output_config=output_config,
                betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    except anthropic.AuthenticationError as e:
        raise ProviderError("Anthropic rejected the saved API key.") from e
    except anthropic.RateLimitError as e:
        raise ProviderError("Anthropic rate limit reached. Try again shortly.") from e
    except anthropic.APIStatusError as e:
        raise ProviderError(f"Anthropic returned {e.status_code}: {secrets.redact(str(e.message))[:200]}") from e
    except anthropic.APIConnectionError as e:
        raise ProviderError("Could not reach Anthropic.") from e
    if r.stop_reason != "end_turn":
        raise ProviderError(f"Claude stopped without a usable answer ({r.stop_reason}).")
    text = next((b.text for b in reversed(r.content) if b.type == "text"), "")
    price = PRICES.get(r.model) or PRICES.get(target.model)
    cost = (r.usage.input_tokens * price[0] + r.usage.output_tokens * price[1]) / 1e6 if price else None
    return Completion(text, parse_json(text) if schema else None, "anthropic", r.model, False,
                      r.usage.input_tokens, r.usage.output_tokens, cost)


# ---------------------------------------------------------------- Mock

MockScript = Callable[[str, str, dict | None], dict | str | None]
_mock_script: MockScript | None = None


def script_mock(fn: MockScript | None) -> None:
    """Tests install a function here to steer the mock model."""
    global _mock_script
    _mock_script = fn


def sample(schema: dict, name: str = "value"):
    """Smallest value that satisfies a schema, with text clearly marked as simulated."""
    if "const" in schema:
        return schema["const"]
    if "enum" in schema:
        return schema["enum"][0]
    if "anyOf" in schema:
        return sample(schema["anyOf"][-1], name)
    t = schema.get("type")
    if isinstance(t, list):
        t = t[0]
    if t == "object" or "properties" in schema:
        return {k: sample(v, k) for k, v in schema.get("properties", {}).items()}
    if t == "array":
        return [sample(schema.get("items", {"type": "string"}), name) for _ in range(schema.get("minItems", 0))]
    if t in ("number", "integer"):
        return schema.get("minimum", 1)
    if t == "boolean":
        return True
    if t == "null":
        return None
    return f"[simulated {name.replace('_', ' ')}]"


async def _mock(settings: Settings, target: Target, system: str, prompt: str, schema: dict | None,
                max_tokens: int) -> Completion:
    await asyncio.sleep(0)
    value = _mock_script(system, prompt, schema) if _mock_script else None
    if asyncio.iscoroutine(value):
        value = await value
    if value is None:
        value = sample(schema) if schema else "[simulated answer]"
    text = value if isinstance(value, str) else json.dumps(value)
    return Completion(text, parse_json(text) if schema else None, "mock", "mock", True,
                      len(system + prompt) // 4, len(text) // 4, 0.0, simulated=True)


# ---------------------------------------------------------------- Router

ADAPTERS = {"ollama": _ollama, "openai": _openai, "anthropic": _anthropic, "mock": _mock}
_local_gate: tuple[object, asyncio.Semaphore] | None = None


def _gate() -> asyncio.Semaphore:
    """One local generation at a time: this Mac has a single small GPU and limited memory."""
    global _local_gate
    loop = asyncio.get_running_loop()
    if _local_gate is None or _local_gate[0] is not loop:
        _local_gate = (loop, asyncio.Semaphore(1))
    return _local_gate[1]


async def resolve(settings: Settings, role: RoleModel) -> Target:
    if role.provider == "mock":
        return Target("mock", "mock", True, 60_000)
    if role.provider == "anthropic":
        return Target("anthropic", role.model or DEFAULT_CLAUDE, False, 400_000)
    if role.provider == "openai":
        if not role.model:
            raise ProviderError("Choose a model name for the OpenAI-compatible server in Settings.")
        return Target("openai", role.model, is_loopback(settings.openai_url), 24_000)
    chars = int(settings.ollama_context * 2.6)  # leaves room for the answer
    try:
        models = await ollama_models(settings)
    except httpx.HTTPError as e:
        raise ProviderError("Ollama is not running. Open the Ollama app or run `ollama serve`, then retry.") from e
    if role.model:
        entry = next((m for m in models if m["name"] in (role.model, f"{role.model}:latest")), None)
        if entry is None:
            raise ProviderError(f"The model {role.model} is not installed. Run: ollama pull {role.model}")
        return Target("ollama", entry["name"], entry["local"], chars)
    entry = next((m for m in models if m["local"] and "embed" not in m["name"] and "bert" not in m["family"]), None)
    if entry is None:
        raise ProviderError("No local model is installed. Run: ollama pull qwen2.5:3b")
    return Target("ollama", entry["name"], True, chars)


async def complete(settings: Settings, target: Target, *, system: str, prompt: str, schema: dict | None = None,
                   max_tokens: int = 1500) -> Completion:
    policy.check_model(settings, is_local=target.is_local, label=target.label)
    adapter = ADAPTERS[target.provider]
    system, prompt = secrets.redact(system), secrets.redact(prompt)
    if target.is_local and target.provider != "mock":
        async with _gate():
            start = time.monotonic()
            result = await adapter(settings, target, system, prompt, schema, max_tokens)
    else:
        start = time.monotonic()
        result = await adapter(settings, target, system, prompt, schema, max_tokens)
    result.seconds = time.monotonic() - start
    return result
