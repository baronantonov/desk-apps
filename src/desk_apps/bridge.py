"""Lazy Local AI Bridge server, keyring provider config, and lifecycle helpers."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import keyring
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from keyring.errors import KeyringError
from pydantic import BaseModel, Field

from desk_apps.paths import ensure_base_dirs, get_bridge_path, get_logs_dir

DEFAULT_BRIDGE_HOST = "127.0.0.1"
DEFAULT_BRIDGE_PORT = 47821
DEFAULT_IDLE_TIMEOUT = 900
KEYRING_SERVICE = "desk-apps"

PROVIDERS = ("gemini", "openrouter", "openai", "anthropic", "ollama")

PROVIDER_ENV_VARS: dict[str, str] = {
    "gemini": "GEMINI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
}

DEFAULT_MODELS: dict[str, str] = {
    "gemini": "gemini-2.5-flash",
    "openrouter": "openai/gpt-4o-mini",
    "openai": "gpt-4o-mini",
    "anthropic": "claude-sonnet-4-20250514",
    "ollama": "llama3.2",
}


class ChatMessage(BaseModel):
    role: str = "user"
    content: str


class ChatRequest(BaseModel):
    provider: str = "gemini"
    model: str | None = None
    messages: list[ChatMessage] = Field(default_factory=list)
    prompt: str | None = None
    system: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None


def get_bridge_port(port: int | None = None) -> int:
    if port is not None:
        return port
    env_port = os.environ.get("DESK_APPS_BRIDGE_PORT")
    return int(env_port) if env_port else DEFAULT_BRIDGE_PORT


def get_idle_timeout(idle_timeout: int | None = None) -> int:
    if idle_timeout is not None:
        return idle_timeout
    env_timeout = os.environ.get("DESK_APPS_BRIDGE_IDLE_TIMEOUT")
    return int(env_timeout) if env_timeout else DEFAULT_IDLE_TIMEOUT


def get_bridge_url(port: int | None = None) -> str:
    return f"http://{DEFAULT_BRIDGE_HOST}:{get_bridge_port(port)}"


def _validate_provider(provider: str) -> str:
    norm = provider.strip().lower()
    if norm not in PROVIDERS:
        raise ValueError(
            f"Unknown provider '{provider}'. Supported providers: {', '.join(PROVIDERS)}"
        )
    return norm


def set_provider_key(provider: str, api_key: str) -> str:
    """Store a provider API key in OS keyring under service 'desk-apps'."""
    norm = _validate_provider(provider)
    cleaned = api_key.strip()
    if not cleaned:
        raise ValueError("API key must not be empty.")
    keyring.set_password(KEYRING_SERVICE, f"provider:{norm}", cleaned)
    return norm


def get_provider_key(provider: str) -> tuple[str | None, str]:
    """Return (secret, source) from OS keyring or env var fallback."""
    norm = _validate_provider(provider)
    if norm == "ollama":
        host = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
        return host, "local"

    try:
        stored = keyring.get_password(KEYRING_SERVICE, f"provider:{norm}")
        if stored:
            return stored, "keyring"
    except KeyringError:
        pass

    env_name = PROVIDER_ENV_VARS.get(norm)
    if env_name:
        env_val = os.environ.get(env_name)
        if env_val:
            return env_val, "env"

    return None, "none"


def list_provider_statuses() -> dict[str, dict[str, Any]]:
    """Return configuration status for all providers without exposing secrets."""
    statuses: dict[str, dict[str, Any]] = {}
    for provider in PROVIDERS:
        val, source = get_provider_key(provider)
        statuses[provider] = {
            "configured": bool(val),
            "source": source,
            "default_model": DEFAULT_MODELS[provider],
            "env_var": PROVIDER_ENV_VARS.get(provider),
        }
    return statuses


async def _call_gemini(
    client: httpx.AsyncClient,
    api_key: str,
    model: str,
    messages: list[ChatMessage],
    temperature: float | None,
    max_tokens: int | None,
) -> dict[str, Any]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    system_parts: list[dict[str, str]] = []
    contents: list[dict[str, Any]] = []

    for msg in messages:
        if msg.role == "system":
            system_parts.append({"text": msg.content})
        else:
            role = "model" if msg.role == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": msg.content}]})

    payload: dict[str, Any] = {"contents": contents}
    if system_parts:
        payload["systemInstruction"] = {"parts": system_parts}

    gen_cfg: dict[str, Any] = {}
    if temperature is not None:
        gen_cfg["temperature"] = temperature
    if max_tokens is not None:
        gen_cfg["maxOutputTokens"] = max_tokens
    if gen_cfg:
        payload["generationConfig"] = gen_cfg

    resp = await client.post(
        url,
        headers={
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        },
        json=payload,
    )
    if resp.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"Gemini error ({resp.status_code}): {resp.text}")
    data = resp.json()
    candidates = data.get("candidates") or []
    text = ""
    if candidates:
        parts = candidates[0].get("content", {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts)
    return {"provider": "gemini", "model": model, "content": text, "raw": data}


async def _call_openai_compatible(
    client: httpx.AsyncClient,
    provider: str,
    url: str,
    api_key: str,
    model: str,
    messages: list[ChatMessage],
    temperature: float | None,
    max_tokens: int | None,
    extra_headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if extra_headers:
        headers.update(extra_headers)

    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": m.role, "content": m.content} for m in messages],
    }
    if temperature is not None:
        payload["temperature"] = temperature
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens

    resp = await client.post(url, headers=headers, json=payload)
    if resp.status_code >= 400:
        raise HTTPException(
            status_code=502,
            detail=f"{provider} error ({resp.status_code}): {resp.text}",
        )
    data = resp.json()
    choices = data.get("choices") or []
    text = choices[0].get("message", {}).get("content", "") if choices else ""
    return {"provider": provider, "model": model, "content": text, "raw": data}


async def _call_anthropic(
    client: httpx.AsyncClient,
    api_key: str,
    model: str,
    messages: list[ChatMessage],
    temperature: float | None,
    max_tokens: int | None,
) -> dict[str, Any]:
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }
    system_text = "\n".join(m.content for m in messages if m.role == "system")
    chat_msgs = [
        {"role": "assistant" if m.role == "assistant" else "user", "content": m.content}
        for m in messages
        if m.role != "system"
    ]

    payload: dict[str, Any] = {
        "model": model,
        "messages": chat_msgs,
        "max_tokens": max_tokens or 1024,
    }
    if system_text:
        payload["system"] = system_text
    if temperature is not None:
        payload["temperature"] = temperature

    resp = await client.post("https://api.anthropic.com/v1/messages", headers=headers, json=payload)
    if resp.status_code >= 400:
        raise HTTPException(
            status_code=502,
            detail=f"Anthropic error ({resp.status_code}): {resp.text}",
        )
    data = resp.json()
    blocks = data.get("content") or []
    text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
    return {"provider": "anthropic", "model": model, "content": text, "raw": data}


async def _call_ollama(
    client: httpx.AsyncClient,
    host: str,
    model: str,
    messages: list[ChatMessage],
    temperature: float | None,
    max_tokens: int | None,
) -> dict[str, Any]:
    url = f"{host.rstrip('/')}/api/chat"
    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": m.role, "content": m.content} for m in messages],
        "stream": False,
    }
    options: dict[str, Any] = {}
    if temperature is not None:
        options["temperature"] = temperature
    if max_tokens is not None:
        options["num_predict"] = max_tokens
    if options:
        payload["options"] = options

    try:
        resp = await client.post(url, json=payload)
    except httpx.ConnectError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Cannot connect to local Ollama at {host}: {exc}",
        ) from exc

    if resp.status_code >= 400:
        raise HTTPException(status_code=502, detail=f"Ollama error ({resp.status_code}): {resp.text}")
    data = resp.json()
    text = data.get("message", {}).get("content", "")
    return {"provider": "ollama", "model": model, "content": text, "raw": data}


def create_bridge_app(
    idle_timeout: int = DEFAULT_IDLE_TIMEOUT,
    shutdown_callback: Callable[[], None] | None = None,
) -> FastAPI:
    """Create the FastAPI Local AI Bridge application."""
    started_monotonic = time.monotonic()
    state: dict[str, Any] = {
        "last_activity": started_monotonic,
        "shutting_down": False,
    }

    async def _idle_watchdog() -> None:
        if idle_timeout <= 0:
            return
        poll_interval = min(5.0, max(0.2, idle_timeout / 2))
        while not state["shutting_down"]:
            await asyncio.sleep(poll_interval)
            if time.monotonic() - state["last_activity"] >= idle_timeout:
                state["shutting_down"] = True
                if shutdown_callback is not None:
                    shutdown_callback()
                break

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        watchdog_task = asyncio.create_task(_idle_watchdog())
        try:
            yield
        finally:
            state["shutting_down"] = True
            watchdog_task.cancel()
            try:
                await watchdog_task
            except asyncio.CancelledError:
                pass

    app = FastAPI(title="desk-apps Local AI Bridge", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "deskapp://localhost",
            "http://deskapp.localhost",
            "https://deskapp.localhost",
            "tauri://localhost",
            "http://tauri.localhost",
        ],
        allow_origin_regex=r"^http://(127\.0\.0\.1|localhost)(:\d+)?$",
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def _track_activity(request: Request, call_next):
        state["last_activity"] = time.monotonic()
        return await call_next(request)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "pid": os.getpid(),
            "uptime_s": round(time.monotonic() - started_monotonic, 2),
            "idle_timeout_s": idle_timeout,
        }

    @app.get("/v1/providers")
    async def providers() -> dict[str, Any]:
        return {"providers": list_provider_statuses()}

    @app.post("/v1/chat")
    async def chat(req: ChatRequest) -> dict[str, Any]:
        try:
            provider = _validate_provider(req.provider)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        messages = list(req.messages)
        if not messages and req.prompt:
            messages = [ChatMessage(role="user", content=req.prompt)]
        if not messages:
            raise HTTPException(status_code=400, detail="Either 'messages' or 'prompt' is required.")
        if req.system and not any(m.role == "system" for m in messages):
            messages.insert(0, ChatMessage(role="system", content=req.system))

        secret, _source = get_provider_key(provider)
        if not secret:
            raise HTTPException(
                status_code=401,
                detail=f"Provider '{provider}' is not configured. Run: desk-app config set-key {provider}",
            )

        model = req.model or DEFAULT_MODELS[provider]

        async with httpx.AsyncClient(timeout=120.0) as client:
            if provider == "gemini":
                return await _call_gemini(
                    client, secret, model, messages, req.temperature, req.max_tokens
                )
            if provider == "openrouter":
                return await _call_openai_compatible(
                    client,
                    "openrouter",
                    "https://openrouter.ai/api/v1/chat/completions",
                    secret,
                    model,
                    messages,
                    req.temperature,
                    req.max_tokens,
                    extra_headers={"X-Title": "desk-apps"},
                )
            if provider == "openai":
                return await _call_openai_compatible(
                    client,
                    "openai",
                    "https://api.openai.com/v1/chat/completions",
                    secret,
                    model,
                    messages,
                    req.temperature,
                    req.max_tokens,
                )
            if provider == "anthropic":
                return await _call_anthropic(
                    client, secret, model, messages, req.temperature, req.max_tokens
                )
            return await _call_ollama(
                client, secret, model, messages, req.temperature, req.max_tokens
            )

    @app.post("/shutdown")
    async def shutdown() -> dict[str, Any]:
        state["shutting_down"] = True
        if shutdown_callback is not None:
            loop = asyncio.get_running_loop()
            loop.call_later(0.05, shutdown_callback)
        return {"status": "shutting_down"}

    return app


def run_bridge_server(
    port: int | None = None,
    idle_timeout: int | None = None,
    home: Path | str | None = None,
) -> None:
    """Run the Local AI Bridge blocking uvicorn server and manage bridge.json."""
    ensure_base_dirs(home)
    eff_port = get_bridge_port(port)
    eff_timeout = get_idle_timeout(idle_timeout)
    bridge_file = get_bridge_path(home)

    server_holder: dict[str, uvicorn.Server] = {}

    def _trigger_shutdown() -> None:
        srv = server_holder.get("server")
        if srv is not None:
            srv.should_exit = True

    app = create_bridge_app(idle_timeout=eff_timeout, shutdown_callback=_trigger_shutdown)
    config = uvicorn.Config(
        app,
        host=DEFAULT_BRIDGE_HOST,
        port=eff_port,
        log_level="warning",
    )
    server = uvicorn.Server(config)
    server_holder["server"] = server

    meta = {
        "pid": os.getpid(),
        "host": DEFAULT_BRIDGE_HOST,
        "port": eff_port,
        "idle_timeout_s": eff_timeout,
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    bridge_file.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    try:
        server.run()
    finally:
        if bridge_file.is_file():
            try:
                existing = json.loads(bridge_file.read_text(encoding="utf-8"))
                if existing.get("pid") == os.getpid():
                    bridge_file.unlink(missing_ok=True)
            except (OSError, json.JSONDecodeError):
                bridge_file.unlink(missing_ok=True)


def get_bridge_status(
    port: int | None = None,
    home: Path | str | None = None,
) -> dict[str, Any]:
    """Probe Local AI Bridge /health and combine with bridge.json metadata."""
    bridge_file = get_bridge_path(home)
    meta: dict[str, Any] = {}
    if bridge_file.is_file():
        try:
            meta = json.loads(bridge_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            meta = {}

    eff_port = get_bridge_port(port or meta.get("port"))
    url = get_bridge_url(eff_port)

    try:
        resp = httpx.get(f"{url}/health", timeout=0.6)
        if resp.status_code == 200:
            health = resp.json()
            return {
                "running": True,
                "url": url,
                "port": eff_port,
                "pid": health.get("pid") or meta.get("pid"),
                "health": health,
            }
    except httpx.HTTPError:
        pass

    return {
        "running": False,
        "url": url,
        "port": eff_port,
        "pid": None,
        "health": None,
    }


def start_bridge_detached(
    port: int | None = None,
    idle_timeout: int | None = None,
    home: Path | str | None = None,
) -> dict[str, Any]:
    """Spawn Local AI Bridge in the background and wait up to 5s for /health."""
    ensure_base_dirs(home)
    eff_port = get_bridge_port(port)
    eff_timeout = get_idle_timeout(idle_timeout)

    status = get_bridge_status(port=eff_port, home=home)
    if status["running"]:
        return status

    log_path = get_logs_dir(home) / "bridge.log"
    cmd = [
        sys.executable,
        "-m",
        "desk_apps.cli",
        "bridge",
        "start",
        "--port",
        str(eff_port),
        "--idle-timeout",
        str(eff_timeout),
    ]
    env = os.environ.copy()
    if home is not None:
        env["DESK_APPS_HOME"] = str(Path(home).expanduser().resolve())

    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "env": env,
    }
    if sys.platform == "win32":
        popen_kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )
    else:
        popen_kwargs["start_new_session"] = True

    with log_path.open("ab") as log_fh:
        popen_kwargs["stdout"] = log_fh
        popen_kwargs["stderr"] = log_fh
        subprocess.Popen(cmd, **popen_kwargs)

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        status = get_bridge_status(port=eff_port, home=home)
        if status["running"]:
            return status
        time.sleep(0.15)

    raise RuntimeError(f"Local AI Bridge failed to start on {get_bridge_url(eff_port)} within 5s.")


def ensure_bridge_running(
    port: int | None = None,
    idle_timeout: int | None = None,
    home: Path | str | None = None,
) -> dict[str, Any]:
    """Ensure Local AI Bridge is running (lazy-start if down)."""
    status = get_bridge_status(port=port, home=home)
    if status["running"]:
        return status
    return start_bridge_detached(port=port, idle_timeout=idle_timeout, home=home)


def stop_bridge(
    port: int | None = None,
    home: Path | str | None = None,
) -> dict[str, Any]:
    """Stop running Local AI Bridge gracefully via /shutdown or PID signal."""
    status = get_bridge_status(port=port, home=home)
    eff_port = status["port"]
    bridge_file = get_bridge_path(home)

    if not status["running"]:
        bridge_file.unlink(missing_ok=True)
        return {"stopped": True, "was_running": False, "port": eff_port}

    pid = status.get("pid")
    try:
        httpx.post(f"{status['url']}/shutdown", timeout=1.5)
    except httpx.HTTPError:
        if isinstance(pid, int):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass

    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if not get_bridge_status(port=eff_port, home=home)["running"]:
            break
        time.sleep(0.1)

    bridge_file.unlink(missing_ok=True)
    return {"stopped": True, "was_running": True, "port": eff_port, "pid": pid}
