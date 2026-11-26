"""App validation, installation, tier upgrade, execution, and removal."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from desk_apps import bridge
from desk_apps.doctor import detect_display_server, detect_nvidia_gpu, detect_os
from desk_apps.icons import generate_icons
from desk_apps.manifest import ManifestError, load_manifest
from desk_apps.paths import (
    ensure_base_dirs,
    get_app_dir,
    get_app_root,
    get_data_dir,
    get_icons_dir,
    get_log_path,
    get_registry_path,
    get_runtime_binary_path,
    resolve_runtime_binary,
)
from desk_apps.platforms import get_platform_driver
from desk_apps.registry import delete_app, get_app, update_app_fields, upsert_app
from desk_apps.router import resolve_tier
from desk_apps.security import SKIP_NAMES, SKIP_SUFFIXES, compute_app_hash, scan_for_secrets, verify_hash_guard

MINIMAL_SIDECAR_TEMPLATE = '''"""Minimal Tier 2 Python sidecar for desk-apps."""

from __future__ import annotations

import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class SidecarHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/health":
            payload = json.dumps({"status": "ok"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        payload = json.dumps({"error": "not_found"}).encode("utf-8")
        self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        return


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=int(os.environ.get("DESK_APP_PORT", "8000")))
    parser.add_argument("--data-dir", default=os.environ.get("DESK_APP_DATA_DIR", "."))
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), SidecarHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
'''


class AppError(RuntimeError):
    """Base error for installer, upgrade, and runtime lifecycle operations."""


def _copy_ignore(_directory: str, names: list[str]) -> set[str]:
    ignored: set[str] = set()
    for name in names:
        if name.startswith(".") or name in SKIP_NAMES or name.endswith(SKIP_SUFFIXES):
            ignored.add(name)
    return ignored


def validate_app_dir(source_dir: Path | str) -> dict[str, Any]:
    """Validate app structure, manifest schema/permissions, and secret leaks."""
    src = Path(source_dir).expanduser().resolve()
    errors: list[str] = []
    warnings: list[str] = []
    manifest: dict[str, Any] | None = None

    if not src.is_dir():
        return {
            "valid": False,
            "path": str(src),
            "errors": [f"Source directory does not exist: {src}"],
            "warnings": [],
            "secrets": [],
            "manifest": None,
        }

    manifest_path = src / "manifest.json"
    ui_index = src / "ui" / "index.html"
    icon_svg = src / "icon.svg"

    if not ui_index.is_file():
        errors.append(f"Missing required frontend entrypoint: {ui_index}")
    if not icon_svg.is_file():
        errors.append(f"Missing required vector icon: {icon_svg}")

    try:
        manifest = load_manifest(manifest_path)
    except ManifestError as exc:
        errors.extend(exc.errors)

    secrets = scan_for_secrets(src)
    for finding in secrets:
        errors.append(
            f"Hardcoded secret detected in {finding['file']}:{finding['line']} (rule: {finding['rule']})"
        )

    if manifest is not None:
        sidecar_entry = (manifest.get("sidecar") or {}).get("entry") or "backend/main.py"
        if manifest.get("tier") == "sidecar" and not (src / sidecar_entry).is_file():
            warnings.append(
                f"Manifest specifies tier='sidecar', but '{sidecar_entry}' was not found."
            )

    return {
        "valid": len(errors) == 0,
        "path": str(src),
        "errors": errors,
        "warnings": warnings,
        "secrets": secrets,
        "manifest": manifest,
    }


def _sync_app_source(source_dir: Path, dest_app_dir: Path) -> None:
    """Copy source_dir into dest_app_dir atomically without touching sibling data/."""
    dest_app_dir.parent.mkdir(parents=True, exist_ok=True)
    stage_dir = Path(
        tempfile.mkdtemp(prefix=".app-stage-", dir=str(dest_app_dir.parent))
    )
    backup_dir: Path | None = None
    try:
        staged_target = stage_dir / "app"
        shutil.copytree(source_dir, staged_target, ignore=_copy_ignore)
        if dest_app_dir.exists():
            backup_dir = dest_app_dir.parent / f".app-old-{os.getpid()}"
            if backup_dir.exists():
                shutil.rmtree(backup_dir)
            dest_app_dir.rename(backup_dir)
        staged_target.rename(dest_app_dir)
        if backup_dir is not None and backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
    except BaseException:
        if backup_dir is not None and backup_dir.exists() and not dest_app_dir.exists():
            backup_dir.rename(dest_app_dir)
        raise
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)


def install_app(
    source_dir: Path | str,
    approve: bool = False,
    tier_override: str | None = None,
    autostart: bool = False,
    home: Path | str | None = None,
    place_desktop_shortcut: bool = False,
) -> dict[str, Any]:
    """Validate, install, generate icons, hash, and register an app."""
    src = Path(source_dir).expanduser().resolve()
    validation = validate_app_dir(src)
    if not validation["valid"] or validation["manifest"] is None:
        raise AppError("; ".join(validation["errors"]))

    manifest = validation["manifest"]
    app_id = manifest["id"]
    cargo_available = shutil.which("cargo") is not None
    tier_info = resolve_tier(
        manifest=manifest,
        app_dir=src,
        cargo_available=cargo_available,
        requested_tier=tier_override,
    )

    resolved_home = ensure_base_dirs(home)
    app_root = get_app_root(app_id, resolved_home)
    app_dir = get_app_dir(app_id, resolved_home)
    data_dir = get_data_dir(app_id, resolved_home)
    icons_dir = get_icons_dir(app_id, resolved_home)

    app_root.mkdir(parents=True, exist_ok=True)
    _sync_app_source(src, app_dir)

    # Preserve persistent user data directories across installs/updates
    (data_dir / "files").mkdir(parents=True, exist_ok=True)
    (data_dir / "webview").mkdir(parents=True, exist_ok=True)

    generate_icons(
        svg_path=app_dir / "icon.svg",
        icons_dir=icons_dir,
        app_icon_png_path=app_dir / "icon.png",
    )

    source_hash = compute_app_hash(app_dir)
    perm_level = manifest["permission_level"]
    if perm_level == "L0":
        approved_hash: str | None = source_hash
    else:
        approved_hash = source_hash if approve else None

    existing = get_app(app_id, resolved_home)
    now_iso = datetime.now(timezone.utc).isoformat()
    installed_at = existing["installed_at"] if existing and "installed_at" in existing else now_iso

    effective_autostart = bool(autostart or manifest["permissions"].get("autostart", False))
    runtime_bin = resolve_runtime_binary(resolved_home) or get_runtime_binary_path(resolved_home)
    registry_path = get_registry_path(resolved_home)

    record: dict[str, Any] = {
        "id": app_id,
        "name": manifest["name"],
        "version": manifest["version"],
        "description": manifest.get("description", ""),
        "tier": tier_info["tier"],
        "requested_tier": tier_info["requested_tier"],
        "permission_level": perm_level,
        "permissions": manifest["permissions"],
        "window": manifest["window"],
        "app_dir": str(app_dir),
        "data_dir": str(data_dir),
        "icon_dir": str(icons_dir),
        "source_hash": source_hash,
        "approved_hash": approved_hash,
        "autostart": effective_autostart,
        "installed_at": installed_at,
        "updated_at": now_iso,
        "platform_artifacts": [],
    }

    driver = get_platform_driver()
    artifacts = driver.register_app(
        record=record,
        runtime_bin=runtime_bin,
        registry_path=registry_path,
        place_desktop_shortcut=place_desktop_shortcut,
    )
    autostart_artifacts = driver.set_autostart(
        record=record,
        runtime_bin=runtime_bin,
        registry_path=registry_path,
        enabled=effective_autostart,
    )
    record["platform_artifacts"] = sorted(set(artifacts + autostart_artifacts))

    upsert_app(record, resolved_home)
    return {
        "status": "installed",
        "record": record,
        "tier_resolution": tier_info,
        "fallback_warning": tier_info["fallback_warning"],
        "warnings": validation["warnings"],
    }


def upgrade_tier(
    app_id: str,
    target_tier: str,
    home: Path | str | None = None,
) -> dict[str, Any]:
    """Upgrade/change an installed app's tier while preserving ui/ and data/."""
    if target_tier not in ("instant", "sidecar", "standalone"):
        raise AppError(f"Invalid target tier '{target_tier}'. Choose instant, sidecar, or standalone.")

    resolved_home = ensure_base_dirs(home)
    record = get_app(app_id, resolved_home)
    if record is None:
        raise AppError(f"App '{app_id}' is not installed.")

    pre_guard = verify_hash_guard(record)
    app_dir = Path(record["app_dir"])
    manifest_path = app_dir / "manifest.json"
    manifest = load_manifest(manifest_path)

    cargo_available = shutil.which("cargo") is not None
    tier_info = resolve_tier(
        manifest=manifest,
        app_dir=app_dir,
        cargo_available=cargo_available,
        requested_tier=target_tier,
    )
    effective_tier = tier_info["tier"]
    scaffolded_backend = False

    if effective_tier == "sidecar":
        sidecar_rel = (manifest.get("sidecar") or {}).get("entry") or "backend/main.py"
        sidecar_path = app_dir / sidecar_rel
        if not sidecar_path.is_file():
            sidecar_path.parent.mkdir(parents=True, exist_ok=True)
            sidecar_path.write_text(MINIMAL_SIDECAR_TEMPLATE, encoding="utf-8")
            scaffolded_backend = True

    raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw_manifest["tier"] = effective_tier
    manifest_path.write_text(json.dumps(raw_manifest, indent=2) + "\n", encoding="utf-8")

    new_hash = compute_app_hash(app_dir)
    perm_level = record.get("permission_level", "L0")
    if perm_level == "L0":
        approved_hash: str | None = new_hash
    elif pre_guard["status"] == "ok":
        approved_hash = new_hash
    else:
        approved_hash = None

    runtime_bin = resolve_runtime_binary(resolved_home) or get_runtime_binary_path(resolved_home)
    registry_path = get_registry_path(resolved_home)

    updated = update_app_fields(
        app_id,
        {
            "tier": effective_tier,
            "requested_tier": target_tier,
            "source_hash": new_hash,
            "approved_hash": approved_hash,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        },
        resolved_home,
    )

    driver = get_platform_driver()
    artifacts = driver.register_app(updated, runtime_bin, registry_path)
    autostart_artifacts = driver.set_autostart(
        updated, runtime_bin, registry_path, bool(updated.get("autostart", False))
    )
    updated = update_app_fields(
        app_id,
        {"platform_artifacts": sorted(set(artifacts + autostart_artifacts))},
        resolved_home,
    )

    return {
        "status": "upgraded",
        "record": updated,
        "tier_resolution": tier_info,
        "fallback_warning": tier_info["fallback_warning"],
        "scaffolded_backend": scaffolded_backend,
    }


def run_app(
    app_id: str,
    start_bridge: bool = True,
    detach: bool = False,
    home: Path | str | None = None,
) -> dict[str, Any]:
    """Run an installed app via desk-runtime with Hash Guard & AI bridge hooks."""
    resolved_home = ensure_base_dirs(home)
    record = get_app(app_id, resolved_home)
    if record is None:
        raise AppError(f"App '{app_id}' is not installed.")

    hash_guard = verify_hash_guard(record)

    runtime_bin = resolve_runtime_binary(resolved_home)
    if runtime_bin is None:
        expected = get_runtime_binary_path(resolved_home)
        raise AppError(
            f"desk-runtime binary not found at {expected} or on PATH. "
            "Build or download desk-runtime first."
        )

    bridge_status: dict[str, Any] | None = None
    if start_bridge and (record.get("permissions") or {}).get("ai"):
        bridge_status = bridge.ensure_bridge_running(home=resolved_home)

    registry_path = get_registry_path(resolved_home)
    log_path = get_log_path(app_id, resolved_home)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        str(runtime_bin),
        "--app",
        str(record["app_dir"]),
        "--data",
        str(record["data_dir"]),
        "--registry",
        str(registry_path),
    ]
    if bridge_status is not None:
        cmd.extend(["--bridge-url", bridge_status["url"]])

    env = os.environ.copy()
    env["DESK_APPS_HOME"] = str(resolved_home)
    if detect_os() == "linux" and detect_display_server("linux") == "wayland" and detect_nvidia_gpu("linux"):
        env["WEBKIT_DISABLE_DMABUF_RENDERER"] = "1"

    if detach:
        popen_kwargs: dict[str, Any] = {"stdin": subprocess.DEVNULL, "env": env}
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
            proc = subprocess.Popen(cmd, **popen_kwargs)
        return {
            "status": "launched",
            "app_id": app_id,
            "pid": proc.pid,
            "log_path": str(log_path),
            "hash_guard": hash_guard,
            "bridge": bridge_status,
        }

    with log_path.open("ab") as log_fh:
        proc = subprocess.run(cmd, env=env, stdout=log_fh, stderr=log_fh, check=False)

    return {
        "status": "exited",
        "app_id": app_id,
        "exit_code": proc.returncode,
        "log_path": str(log_path),
        "hash_guard": hash_guard,
        "bridge": bridge_status,
    }


def set_app_autostart(
    app_id: str,
    enabled: bool,
    home: Path | str | None = None,
) -> dict[str, Any]:
    """Enable or disable login autostart for an installed app."""
    resolved_home = ensure_base_dirs(home)
    record = get_app(app_id, resolved_home)
    if record is None:
        raise AppError(f"App '{app_id}' is not installed.")

    runtime_bin = resolve_runtime_binary(resolved_home) or get_runtime_binary_path(resolved_home)
    registry_path = get_registry_path(resolved_home)
    driver = get_platform_driver()
    autostart_artifacts = driver.set_autostart(record, runtime_bin, registry_path, enabled)

    existing_artifacts = set(record.get("platform_artifacts", []))
    if enabled:
        existing_artifacts.update(autostart_artifacts)
    else:
        existing_artifacts = {a for a in existing_artifacts if "autostart" not in a and "LaunchAgents" not in a}

    updated = update_app_fields(
        app_id,
        {
            "autostart": enabled,
            "platform_artifacts": sorted(existing_artifacts),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        },
        resolved_home,
    )
    return {"status": "updated", "app_id": app_id, "autostart": enabled, "record": updated}


def remove_app(
    app_id: str,
    keep_data: bool = False,
    home: Path | str | None = None,
) -> dict[str, Any]:
    """Unregister OS shortcuts and remove an installed app from DESK_APPS_HOME."""
    resolved_home = ensure_base_dirs(home)
    record = get_app(app_id, resolved_home)
    if record is None:
        raise AppError(f"App '{app_id}' is not installed.")

    driver = get_platform_driver()
    removed_artifacts = driver.unregister_app(record)

    app_root = get_app_root(app_id, resolved_home)
    if keep_data:
        shutil.rmtree(get_app_dir(app_id, resolved_home), ignore_errors=True)
        shutil.rmtree(get_icons_dir(app_id, resolved_home), ignore_errors=True)
    else:
        shutil.rmtree(app_root, ignore_errors=True)

    delete_app(app_id, resolved_home)
    return {
        "status": "removed",
        "app_id": app_id,
        "kept_data": keep_data,
        "removed_artifacts": removed_artifacts,
    }
