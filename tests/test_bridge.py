"""Tests for the FastAPI Local AI Bridge (/health, /v1/providers, /v1/chat)."""

from __future__ import annotations

import os
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from desk_apps import bridge


@pytest.fixture
def clean_provider_env(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Isolate keyring and provider env vars for deterministic bridge tests."""
    for env_var in bridge.PROVIDER_ENV_VARS.values():
        monkeypatch.delenv(env_var, raising=False)
    monkeypatch.delenv("OLLAMA_HOST", raising=False)

    fake_keyring: dict[str, str] = {}
    monkeypatch.setattr(
        bridge.keyring,
        "get_password",
        lambda service, account: fake_keyring.get(f"{service}:{account}"),
    )
    monkeypatch.setattr(
        bridge.keyring,
        "set_password",
        lambda service, account, secret: fake_keyring.__setitem__(f"{service}:{account}", secret),
    )
    return fake_keyring


def test_bridge_health_and_providers_without_secret_leaks(
    clean_provider_env: dict[str, str],
) -> None:
    secret_value = "super-secret-gemini-token-123456"
    bridge.set_provider_key("gemini", secret_value)

    app = bridge.create_bridge_app(idle_timeout=0)
    with TestClient(app) as client:
        health_resp = client.get("/health")
        assert health_resp.status_code == 200
        health_data = health_resp.json()
        assert health_data["status"] == "ok"
        assert health_data["pid"] == os.getpid()
        assert isinstance(health_data["uptime_s"], (int, float))

        prov_resp = client.get("/v1/providers")
        assert prov_resp.status_code == 200
        providers = prov_resp.json()["providers"]
        assert set(providers.keys()) == {"gemini", "openrouter", "openai", "anthropic", "ollama"}
        assert providers["gemini"]["configured"] is True
        assert providers["gemini"]["source"] == "keyring"
        assert providers["openai"]["configured"] is False
        assert providers["openai"]["source"] == "none"
        assert providers["ollama"]["configured"] is True
        assert providers["ollama"]["source"] == "local"
        assert secret_value not in prov_resp.text


@pytest.mark.parametrize(
    ("provider", "expected_url_part", "mock_json", "expected_content"),
    [
        (
            "gemini",
            "generativelanguage.googleapis.com/v1beta/models/",
            {"candidates": [{"content": {"parts": [{"text": "gemini-reply"}]}}]},
            "gemini-reply",
        ),
        (
            "openrouter",
            "https://openrouter.ai/api/v1/chat/completions",
            {"choices": [{"message": {"content": "openrouter-reply"}}]},
            "openrouter-reply",
        ),
        (
            "openai",
            "https://api.openai.com/v1/chat/completions",
            {"choices": [{"message": {"content": "openai-reply"}}]},
            "openai-reply",
        ),
        (
            "anthropic",
            "https://api.anthropic.com/v1/messages",
            {"content": [{"type": "text", "text": "anthropic-reply"}]},
            "anthropic-reply",
        ),
        (
            "ollama",
            "http://127.0.0.1:11434/api/chat",
            {"message": {"content": "ollama-reply"}},
            "ollama-reply",
        ),
    ],
)
def test_bridge_chat_routes_all_providers(
    clean_provider_env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    expected_url_part: str,
    mock_json: dict[str, Any],
    expected_content: str,
) -> None:
    if provider != "ollama":
        bridge.set_provider_key(provider, f"test-secret-for-{provider}")

    captured: list[dict[str, Any]] = []

    async def fake_post(self, url: str, **kwargs: Any) -> httpx.Response:
        captured.append({"url": str(url), "kwargs": kwargs})
        return httpx.Response(
            status_code=200,
            json=mock_json,
            request=httpx.Request("POST", str(url)),
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    app = bridge.create_bridge_app(idle_timeout=0)
    with TestClient(app) as client:
        resp = client.post(
            "/v1/chat",
            json={
                "provider": provider,
                "messages": [
                    {"role": "system", "content": "Be concise."},
                    {"role": "user", "content": "Hello"},
                ],
                "temperature": 0.2,
                "max_tokens": 128,
            },
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["provider"] == provider
    assert body["model"] == bridge.DEFAULT_MODELS[provider]
    assert body["content"] == expected_content
    assert body["raw"] == mock_json

    assert len(captured) == 1
    call = captured[0]
    assert expected_url_part in call["url"]
    if provider == "gemini":
        assert call["kwargs"]["headers"]["x-goog-api-key"] == "test-secret-for-gemini"
        assert "key" not in (call["kwargs"].get("params") or {})
        assert "key=" not in call["url"]
        assert "test-secret-for-gemini" not in call["url"]
        assert call["kwargs"]["json"]["systemInstruction"] == {"parts": [{"text": "Be concise."}]}
    elif provider == "anthropic":
        assert call["kwargs"]["headers"]["x-api-key"] == "test-secret-for-anthropic"
        assert call["kwargs"]["json"]["system"] == "Be concise."
    elif provider == "openrouter":
        assert call["kwargs"]["headers"]["X-Title"] == "desk-apps"
        assert call["kwargs"]["headers"]["Authorization"] == "Bearer test-secret-for-openrouter"
    elif provider == "openai":
        assert call["kwargs"]["headers"]["Authorization"] == "Bearer test-secret-for-openai"
    elif provider == "ollama":
        assert call["kwargs"]["json"]["stream"] is False


@pytest.mark.parametrize("provider", ["gemini", "openrouter", "openai", "anthropic", "ollama"])
def test_bridge_chat_forwards_top_level_system_across_all_providers(
    clean_provider_env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
) -> None:
    if provider != "ollama":
        bridge.set_provider_key(provider, f"sys-secret-{provider}")

    captured: list[dict[str, Any]] = []

    async def fake_post(self, url: str, **kwargs: Any) -> httpx.Response:
        captured.append({"url": str(url), "kwargs": kwargs})
        mock_json = {
            "candidates": [{"content": {"parts": [{"text": "ok"}]}}],
            "choices": [{"message": {"content": "ok"}}],
            "content": [{"type": "text", "text": "ok"}],
            "message": {"content": "ok"},
        }
        return httpx.Response(
            status_code=200,
            json=mock_json,
            request=httpx.Request("POST", str(url)),
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    app = bridge.create_bridge_app(idle_timeout=0)
    with TestClient(app) as client:
        resp = client.post(
            "/v1/chat",
            json={
                "provider": provider,
                "prompt": "Polish this note.",
                "system": "System instruction",
            },
        )

    assert resp.status_code == 200
    assert len(captured) == 1
    payload = captured[0]["kwargs"]["json"]
    if provider == "gemini":
        assert payload["systemInstruction"] == {"parts": [{"text": "System instruction"}]}
        assert payload["contents"] == [{"role": "user", "parts": [{"text": "Polish this note."}]}]
    elif provider == "anthropic":
        assert payload["system"] == "System instruction"
        assert payload["messages"] == [{"role": "user", "content": "Polish this note."}]
    else:
        assert payload["messages"][0] == {"role": "system", "content": "System instruction"}
        assert payload["messages"][1] == {"role": "user", "content": "Polish this note."}


def test_bridge_cors_allows_only_desk_origins(
    clean_provider_env: dict[str, str],
) -> None:
    app = bridge.create_bridge_app(idle_timeout=0)
    with TestClient(app) as client:
        ok_resp = client.get("/health", headers={"Origin": "deskapp://localhost"})
        assert ok_resp.headers.get("access-control-allow-origin") == "deskapp://localhost"
        assert ok_resp.headers.get("access-control-allow-credentials") is None

        local_resp = client.get("/health", headers={"Origin": "http://127.0.0.1:4123"})
        assert local_resp.headers.get("access-control-allow-origin") == "http://127.0.0.1:4123"

        evil_resp = client.get("/health", headers={"Origin": "https://evil.example"})
        assert evil_resp.headers.get("access-control-allow-origin") is None


def test_bridge_chat_validation_and_missing_key_errors(
    clean_provider_env: dict[str, str],
) -> None:
    app = bridge.create_bridge_app(idle_timeout=0)
    with TestClient(app) as client:
        unknown = client.post("/v1/chat", json={"provider": "unknown", "prompt": "hi"})
        assert unknown.status_code == 400

        empty = client.post("/v1/chat", json={"provider": "gemini"})
        assert empty.status_code == 400

        unconfigured = client.post("/v1/chat", json={"provider": "openai", "prompt": "hi"})
        assert unconfigured.status_code == 401
