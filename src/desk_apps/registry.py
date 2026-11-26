"""Atomic JSON registry CRUD for installed desk-apps."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from desk_apps.paths import ensure_base_dirs, get_registry_path

REGISTRY_SCHEMA_VERSION = "1.0"


def _empty_registry() -> dict[str, Any]:
    return {"schema_version": REGISTRY_SCHEMA_VERSION, "apps": {}}


def load_registry(home: Path | str | None = None) -> dict[str, Any]:
    """Load registry.json or return an empty registry structure."""
    reg_path = get_registry_path(home)
    if not reg_path.is_file():
        return _empty_registry()

    data = json.loads(reg_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("apps"), dict):
        return _empty_registry()
    data.setdefault("schema_version", REGISTRY_SCHEMA_VERSION)
    return data


def save_registry(data: dict[str, Any], home: Path | str | None = None) -> Path:
    """Atomically write registry.json using a temp file and os.replace."""
    ensure_base_dirs(home)
    reg_path = get_registry_path(home)
    payload = {
        "schema_version": data.get("schema_version", REGISTRY_SCHEMA_VERSION),
        "apps": data.get("apps", {}),
    }
    encoded = json.dumps(payload, indent=2, sort_keys=False) + "\n"

    fd, tmp_name = tempfile.mkstemp(
        prefix=".registry.",
        suffix=".tmp",
        dir=str(reg_path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(encoded)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, reg_path)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise

    return reg_path


def get_app(app_id: str, home: Path | str | None = None) -> dict[str, Any] | None:
    """Retrieve a single app record from registry.json."""
    return load_registry(home)["apps"].get(app_id)


def list_apps(home: Path | str | None = None) -> list[dict[str, Any]]:
    """Return all installed app records sorted by id."""
    apps = load_registry(home)["apps"]
    return [apps[k] for k in sorted(apps.keys())]


def upsert_app(record: dict[str, Any], home: Path | str | None = None) -> dict[str, Any]:
    """Insert or update an app record atomically."""
    reg = load_registry(home)
    reg["apps"][record["id"]] = record
    save_registry(reg, home)
    return record


def update_app_fields(
    app_id: str,
    updates: dict[str, Any],
    home: Path | str | None = None,
) -> dict[str, Any]:
    """Update specific fields of an existing app record atomically."""
    reg = load_registry(home)
    record = reg["apps"].get(app_id)
    if record is None:
        raise KeyError(f"App '{app_id}' is not installed.")
    record.update(updates)
    reg["apps"][app_id] = record
    save_registry(reg, home)
    return record


def delete_app(app_id: str, home: Path | str | None = None) -> dict[str, Any] | None:
    """Remove an app record from registry.json and return the removed record."""
    reg = load_registry(home)
    removed = reg["apps"].pop(app_id, None)
    if removed is not None:
        save_registry(reg, home)
    return removed
