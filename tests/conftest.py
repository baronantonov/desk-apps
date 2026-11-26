"""Shared pytest fixtures and deterministic app builders for desk-apps tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

SAMPLE_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">
  <rect width="64" height="64" rx="14" fill="#1e293b"/>
  <circle cx="32" cy="32" r="16" fill="#38bdf8"/>
</svg>
"""

SAMPLE_HTML = """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Sample App</title></head>
<body><h1>Hello Desk App</h1></body>
</html>
"""

SAMPLE_BACKEND = """from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import argparse, json

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"status": "ok"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--data-dir", default=".")
    args = p.parse_args()
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
"""


def make_sample_app(
    base_dir: Path,
    *,
    app_id: str = "sample-app",
    name: str = "Sample App",
    version: str = "0.1.0",
    tier: str = "auto",
    permission_level: str = "L0",
    permissions: dict[str, Any] | None = None,
    with_backend: bool = False,
    with_ui: bool = True,
    with_icon: bool = True,
    extra_manifest: dict[str, Any] | None = None,
) -> Path:
    """Create a deterministic micro-app directory under base_dir."""
    app_dir = base_dir / app_id
    app_dir.mkdir(parents=True, exist_ok=True)

    manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "id": app_id,
        "name": name,
        "version": version,
        "description": "Deterministic test micro-app",
        "tier": tier,
        "permission_level": permission_level,
        "permissions": permissions or {},
    }
    if extra_manifest:
        manifest.update(extra_manifest)

    (app_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )

    if with_icon:
        (app_dir / "icon.svg").write_text(SAMPLE_SVG, encoding="utf-8")

    if with_ui:
        ui_dir = app_dir / "ui"
        ui_dir.mkdir(parents=True, exist_ok=True)
        (ui_dir / "index.html").write_text(SAMPLE_HTML, encoding="utf-8")

    if with_backend:
        backend_dir = app_dir / "backend"
        backend_dir.mkdir(parents=True, exist_ok=True)
        (backend_dir / "main.py").write_text(SAMPLE_BACKEND, encoding="utf-8")

    return app_dir


@pytest.fixture(autouse=True)
def isolated_desk_apps_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate DESK_APPS_HOME, HOME, and XDG dirs so tests never touch real OS state."""
    desk_home = tmp_path / "desk-apps-home"
    user_home = tmp_path / "user-home"
    user_home.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("DESK_APPS_HOME", str(desk_home))
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("XDG_DATA_HOME", str(user_home / ".local" / "share"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(user_home / ".config"))
    monkeypatch.delenv("DESK_RUNTIME_BIN", raising=False)
    return desk_home


@pytest.fixture
def repo_root() -> Path:
    """Return the desk-apps repository root path."""
    return Path(__file__).resolve().parents[1]
