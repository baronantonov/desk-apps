"""Security and contract tests for shelf-app/backend/main.py."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest
from fastapi.testclient import TestClient

from desk_apps import installer
from desk_apps.platforms.base import PlatformDriver
from tests.conftest import make_sample_app


class _StubPlatformDriver(PlatformDriver):
    def register_app(self, record, runtime_bin, registry_path, place_desktop_shortcut=False):
        return []

    def unregister_app(self, record):
        return []

    def set_autostart(self, record, runtime_bin, registry_path, enabled):
        return []


def _load_shelf_backend(repo_root: Path) -> ModuleType:
    backend_path = repo_root / "shelf-app" / "backend" / "main.py"
    spec = importlib.util.spec_from_file_location("shelf_backend_main", backend_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_shelf_bearer_auth_and_unauthenticated_health(
    repo_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shelf_mod = _load_shelf_backend(repo_root)
    monkeypatch.setenv("DESK_APP_SIDECAR_TOKEN", "top-secret-sidecar-token")

    app = shelf_mod.create_app()
    with TestClient(app) as client:
        # /health stays unauthenticated for runtime readiness probe
        health_resp = client.get("/health")
        assert health_resp.status_code == 200
        assert health_resp.json()["status"] == "ok"

        # /api/* rejects missing or invalid bearer tokens
        no_auth = client.get("/api/apps")
        assert no_auth.status_code == 401

        bad_auth = client.get("/api/apps", headers={"Authorization": "Bearer wrong-token"})
        assert bad_auth.status_code == 401

        good_auth = client.get(
            "/api/apps",
            headers={"Authorization": "Bearer top-secret-sidecar-token"},
        )
        assert good_auth.status_code == 200
        assert "apps" in good_auth.json()


def test_shelf_strict_cors_and_newline_app_id_rejection(
    repo_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shelf_mod = _load_shelf_backend(repo_root)
    monkeypatch.delenv("DESK_APP_SIDECAR_TOKEN", raising=False)
    monkeypatch.setattr(shelf_mod, "DESK_APP_SIDECAR_TOKEN", None)

    app = shelf_mod.create_app()
    with TestClient(app) as client:
        ok_cors = client.get("/health", headers={"Origin": "deskapp://localhost"})
        assert ok_cors.headers.get("access-control-allow-origin") == "deskapp://localhost"
        assert ok_cors.headers.get("access-control-allow-credentials") is None

        bad_localhost = client.get("/health", headers={"Origin": "http://127.0.0.1:9999"})
        assert bad_localhost.headers.get("access-control-allow-origin") is None

        evil_origin = client.get("/health", headers={"Origin": "https://evil.example"})
        assert evil_origin.headers.get("access-control-allow-origin") is None

        # Trailing newline in app_id must be rejected (\Z, not $)
        nl_resp = client.get("/api/apps/valid-app%0A/logs")
        assert nl_resp.status_code == 400


def test_shelf_live_source_hash_detects_tampering(
    repo_root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shelf_mod = _load_shelf_backend(repo_root)
    monkeypatch.delenv("DESK_APP_SIDECAR_TOKEN", raising=False)
    monkeypatch.setattr(shelf_mod, "DESK_APP_SIDECAR_TOKEN", None)
    monkeypatch.setattr(installer, "get_platform_driver", lambda: _StubPlatformDriver())

    src = make_sample_app(
        tmp_path,
        app_id="tamper-shelf-test",
        permission_level="L1",
        permissions={"notifications": True},
    )
    res = installer.install_app(src, approve=True)
    app_dir = Path(res["record"]["app_dir"])

    app = shelf_mod.create_app()
    with TestClient(app) as client:
        clean_payload = client.get("/api/apps").json()
        clean_item = next(a for a in clean_payload["apps"] if a["id"] == "tamper-shelf-test")
        assert clean_item["hash_status"] == "approved"

        # Tamper file on disk without updating registry.json
        (app_dir / "ui" / "index.html").write_text("<html><body>tampered</body></html>", encoding="utf-8")

        tampered_payload = client.get("/api/apps").json()
        tampered_item = next(a for a in tampered_payload["apps"] if a["id"] == "tamper-shelf-test")
        assert tampered_item["hash_status"] == "tampered"
