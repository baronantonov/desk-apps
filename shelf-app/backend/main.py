# /// script
# requires-python = ">=3.10"
# dependencies = ["fastapi", "uvicorn", "httpx"]
# ///

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

VALID_APP_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}\Z")
VALID_TIERS = {"instant", "sidecar", "standalone"}
DESK_APP_SIDECAR_TOKEN = os.environ.get("DESK_APP_SIDECAR_TOKEN")

SKIP_NAMES = {"__pycache__", "node_modules", "target"}
SKIP_SUFFIXES = (".pyc", ".pyo")


class AutostartRequest(BaseModel):
    enabled: bool


class UpgradeTierRequest(BaseModel):
    tier: str


def get_desk_apps_home() -> Path:
    env_home = os.environ.get("DESK_APPS_HOME")
    if env_home:
        return Path(env_home).expanduser()
    return Path.home() / ".desk-apps"


def get_bridge_url() -> str:
    return os.environ.get("DESK_APPS_BRIDGE_URL", "http://127.0.0.1:47821").rstrip("/")


def validate_app_id(app_id: str) -> str:
    if not VALID_APP_ID.match(app_id):
        raise HTTPException(status_code=400, detail=f"Invalid app id: {app_id!r}")
    return app_id


def find_desk_app_bin() -> str | None:
    found = shutil.which("desk-app")
    if found:
        return found
    exe_name = "desk-app.exe" if os.name == "nt" else "desk-app"
    candidates = [
        Path.home() / ".local" / "bin" / exe_name,
        Path(sys.executable).parent / exe_name,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def run_desk_app_cli(args: list[str], timeout: float = 30.0) -> dict[str, Any]:
    cli_bin = find_desk_app_bin()
    if not cli_bin:
        raise HTTPException(
            status_code=500,
            detail="desk-app CLI not found on PATH or ~/.local/bin",
        )
    cmd = [cli_bin, *args]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(
            status_code=504,
            detail=f"CLI command timed out: {' '.join(cmd)}",
        ) from exc
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to execute desk-app CLI: {exc}",
        ) from exc

    stdout = proc.stdout.strip()
    stderr = proc.stderr.strip()

    parsed: dict[str, Any] | None = None
    if stdout:
        try:
            loaded = json.loads(stdout)
            if isinstance(loaded, dict):
                parsed = loaded
        except json.JSONDecodeError:
            parsed = None

    if proc.returncode != 0:
        detail = (
            (parsed or {}).get("error")
            or (parsed or {}).get("message")
            or stderr
            or stdout
            or f"Command exited with code {proc.returncode}"
        )
        raise HTTPException(status_code=400, detail=detail)

    if parsed is not None:
        return parsed
    return {"ok": True, "output": stdout}


def read_registry(home: Path) -> dict[str, Any]:
    registry_path = home / "registry.json"
    if not registry_path.is_file():
        return {"schema_version": "1.0", "apps": {}}
    try:
        data = json.loads(registry_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("apps"), dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"schema_version": "1.0", "apps": {}}


def _should_skip_name(name: str) -> bool:
    return (
        name.startswith(".")
        or name in SKIP_NAMES
        or name.endswith(SKIP_SUFFIXES)
    )


def compute_app_hash(app_dir: Path) -> str:
    """Compute the deterministic SHA-256 hash of app_dir matching security.py."""
    root = app_dir.resolve()
    collected: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not _should_skip_name(d))
        cur_dir = Path(dirpath)
        for fname in filenames:
            if _should_skip_name(fname):
                continue
            full_path = cur_dir / fname
            if not full_path.is_file() or full_path.is_symlink():
                continue
            rel_posix = full_path.relative_to(root).as_posix()
            collected.append((rel_posix, full_path))

    collected.sort(key=lambda item: item[0].encode("utf-8"))

    digest = hashlib.sha256()
    for rel_posix, full_path in collected:
        digest.update(rel_posix.encode("utf-8"))
        digest.update(b"\x00")
        with full_path.open("rb") as fh:
            while chunk := fh.read(65536):
                digest.update(chunk)
        digest.update(b"\x0a")
    return digest.hexdigest()


def compute_hash_status(entry: dict[str, Any]) -> str:
    app_dir = Path(entry.get("app_dir", ""))
    if not app_dir.is_dir():
        return "missing"
    live_hash = compute_app_hash(app_dir)
    level = entry.get("permission_level", "L0")
    source_hash = entry.get("source_hash")
    approved_hash = entry.get("approved_hash")
    if level == "L0":
        baseline = approved_hash if approved_hash is not None else source_hash
        if not baseline:
            return "unknown"
        return "recorded" if live_hash == baseline else "tampered"
    if not approved_hash:
        return "pending_approval"
    return "approved" if live_hash == approved_hash else "tampered"


def load_icon_data_url(entry: dict[str, Any]) -> str | None:
    app_dir = Path(entry.get("app_dir", ""))
    svg_path = app_dir / "icon.svg"
    if svg_path.is_file() and svg_path.stat().st_size <= 65536:
        raw = svg_path.read_bytes()
        b64 = base64.b64encode(raw).decode("ascii")
        return f"data:image/svg+xml;base64,{b64}"

    for png_candidate in (app_dir / "icon.png", Path(entry.get("icon_dir", "")) / "icon.png"):
        if png_candidate.is_file() and png_candidate.stat().st_size <= 262144:
            raw = png_candidate.read_bytes()
            b64 = base64.b64encode(raw).decode("ascii")
            return f"data:image/png;base64,{b64}"
    return None


async def fetch_bridge_status(home: Path) -> dict[str, Any]:
    bridge_url = get_bridge_url()
    bridge_meta: dict[str, Any] = {}
    bridge_file = home / "bridge.json"
    if bridge_file.is_file():
        try:
            loaded = json.loads(bridge_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                bridge_meta = loaded
        except (OSError, json.JSONDecodeError):
            pass

    try:
        async with httpx.AsyncClient(timeout=1.5) as client:
            resp = await client.get(f"{bridge_url}/v1/providers")
        if resp.status_code == 200:
            payload = resp.json()
            return {
                "running": True,
                "url": bridge_url,
                "providers": payload.get("providers", payload)
                if isinstance(payload, dict)
                else payload,
                "meta": bridge_meta,
            }
    except (httpx.HTTPError, ValueError):
        pass

    return {
        "running": False,
        "url": bridge_url,
        "providers": [],
        "meta": bridge_meta,
    }


def fetch_doctor_summary(home: Path) -> dict[str, Any]:
    cli_bin = find_desk_app_bin()
    if cli_bin:
        try:
            proc = subprocess.run(
                [cli_bin, "doctor", "--json"],
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
            if proc.stdout.strip():
                loaded = json.loads(proc.stdout.strip())
                if isinstance(loaded, dict):
                    return loaded
        except (subprocess.SubprocessError, json.JSONDecodeError, OSError):
            pass

    runtime_name = "desk-runtime.exe" if os.name == "nt" else "desk-runtime"
    runtime_path = home / "bin" / runtime_name
    runtime_ready = runtime_path.is_file()
    return {
        "ok": bool(cli_bin and runtime_ready),
        "runtime_ready": runtime_ready,
        "os": platform.system().lower(),
        "arch": platform.machine().lower(),
        "desk_app_found": bool(cli_bin),
        "desk_runtime_found": runtime_ready,
    }


def _get_expected_sidecar_token() -> str | None:
    if "DESK_APP_SIDECAR_TOKEN" in os.environ:
        return os.environ.get("DESK_APP_SIDECAR_TOKEN") or None
    return DESK_APP_SIDECAR_TOKEN or None


async def require_sidecar_auth(authorization: str | None = Header(default=None)) -> None:
    expected = _get_expected_sidecar_token()
    if not expected:
        return
    prefix = "Bearer "
    if not authorization or not authorization.startswith(prefix):
        raise HTTPException(status_code=401, detail="Unauthorized")
    provided = authorization[len(prefix):]
    if not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Unauthorized")


def create_app() -> FastAPI:
    app = FastAPI(title="App Shelf Sidecar", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "deskapp://localhost",
            "http://deskapp.localhost",
            "https://deskapp.localhost",
            "tauri://localhost",
            "http://tauri.localhost",
        ],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "app-shelf"}

    api_router = APIRouter(prefix="/api", dependencies=[Depends(require_sidecar_auth)])

    @api_router.get("/apps")
    async def list_apps() -> dict[str, Any]:
        home = get_desk_apps_home()
        registry = read_registry(home)
        apps_map = registry.get("apps", {})

        items: list[dict[str, Any]] = []
        for app_id, entry in sorted(apps_map.items()):
            if not isinstance(entry, dict):
                continue
            item = dict(entry)
            item.setdefault("id", app_id)
            item["hash_status"] = compute_hash_status(item)
            item["icon_data_url"] = load_icon_data_url(item)
            items.append(item)

        bridge = await fetch_bridge_status(home)
        doctor = fetch_doctor_summary(home)
        return {
            "apps": items,
            "count": len(items),
            "desk_apps_home": str(home),
            "bridge": bridge,
            "doctor": doctor,
        }

    @api_router.post("/apps/{app_id}/launch")
    async def launch_app(app_id: str) -> dict[str, Any]:
        validate_app_id(app_id)
        home = get_desk_apps_home()
        registry = read_registry(home)
        if app_id not in registry.get("apps", {}):
            raise HTTPException(status_code=404, detail=f"App '{app_id}' is not installed")

        cli_bin = find_desk_app_bin()
        if not cli_bin:
            raise HTTPException(
                status_code=500,
                detail="desk-app CLI not found on PATH or ~/.local/bin",
            )

        popen_kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = (
                subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
            )
        else:
            popen_kwargs["start_new_session"] = True

        try:
            proc = subprocess.Popen([cli_bin, "run", app_id, "--json"], **popen_kwargs)
        except OSError as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Failed to launch '{app_id}': {exc}",
            ) from exc

        return {"status": "launched", "id": app_id, "pid": proc.pid}

    @api_router.post("/apps/{app_id}/autostart")
    async def set_autostart(app_id: str, body: AutostartRequest) -> dict[str, Any]:
        validate_app_id(app_id)
        flag = "--enable" if body.enabled else "--disable"
        return run_desk_app_cli(["autostart", app_id, flag, "--json"])

    @api_router.post("/apps/{app_id}/upgrade-tier")
    async def upgrade_tier(app_id: str, body: UpgradeTierRequest) -> dict[str, Any]:
        validate_app_id(app_id)
        if body.tier not in VALID_TIERS:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid tier {body.tier!r}. Must be one of: instant, sidecar, standalone",
            )
        return run_desk_app_cli(["upgrade-tier", app_id, "--to", body.tier, "--json"])

    @api_router.delete("/apps/{app_id}")
    async def remove_app(
        app_id: str,
        keep_data: bool = Query(default=False),
    ) -> dict[str, Any]:
        validate_app_id(app_id)
        args = ["remove", app_id]
        if keep_data:
            args.append("--keep-data")
        args.append("--json")
        return run_desk_app_cli(args)

    @api_router.get("/apps/{app_id}/logs")
    async def get_logs(
        app_id: str,
        lines: int = Query(default=200, ge=1, le=2000),
    ) -> dict[str, Any]:
        validate_app_id(app_id)
        home = get_desk_apps_home()
        log_file = home / "logs" / f"{app_id}.log"
        if not log_file.is_file():
            return {
                "id": app_id,
                "exists": False,
                "path": str(log_file),
                "lines": [],
                "content": "",
            }
        try:
            all_lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Failed to read log: {exc}") from exc

        tail = all_lines[-lines:]
        return {
            "id": app_id,
            "exists": True,
            "path": str(log_file),
            "lines": tail,
            "content": "\n".join(tail),
        }

    @api_router.get("/bridge/status")
    async def bridge_status() -> dict[str, Any]:
        return await fetch_bridge_status(get_desk_apps_home())

    app.include_router(api_router)
    return app


app = create_app()


def _watch_parent_stdin() -> None:
    """Exit cleanly when desk-runtime closes the piped stdin on shutdown or crash."""
    if not os.environ.get("DESK_APP_SIDECAR_TOKEN"):
        return
    if sys.stdin is None or sys.stdin.isatty():
        return

    def _wait_eof() -> None:
        try:
            while sys.stdin.buffer.read(1):
                pass
        except Exception:
            pass
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=_wait_eof, name="desk-parent-watch", daemon=True).start()


def main() -> None:
    parser = argparse.ArgumentParser(description="App Shelf FastAPI sidecar")
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("DESK_APP_PORT", "47900")),
    )
    parser.add_argument(
        "--host",
        type=str,
        default="127.0.0.1",
    )
    parser.add_argument(
        "--data-dir",
        type=str,
        default=os.environ.get("DESK_APP_DATA_DIR", ""),
    )
    args = parser.parse_args()
    if args.data_dir:
        os.environ["DESK_APP_DATA_DIR"] = args.data_dir

    _watch_parent_stdin()
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
