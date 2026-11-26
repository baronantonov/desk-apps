"""Manifest loading, normalization, JSON Schema validation, and permission checks."""

from __future__ import annotations

import copy
import json
from importlib import resources
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

L1_PERMISSIONS = (
    "tray",
    "notifications",
    "always_on_top",
    "clipboard",
    "fs_sandbox",
    "global_shortcut",
)

L2_PERMISSIONS = (
    "fs_full",
    "shell",
    "shell_allowlist",
    "autostart",
)

DEFAULT_MANIFEST_FIELDS: dict[str, Any] = {
    "schema_version": "1.0",
    "description": "",
    "tier": "auto",
    "permission_level": "L0",
    "permissions": {
        "ai": False,
        "tray": False,
        "notifications": False,
        "always_on_top": False,
        "clipboard": False,
        "fs_sandbox": False,
        "global_shortcut": None,
        "fs_full": False,
        "shell": False,
        "shell_allowlist": [],
        "autostart": False,
    },
    "window": {
        "width": 960,
        "height": 680,
        "min_width": 320,
        "min_height": 240,
        "resizable": True,
        "always_on_top": False,
        "start_hidden": False,
        "decorations": True,
        "transparent": False,
        "tray_only": False,
    },
    "tray": {
        "enabled": False,
        "tooltip": "",
    },
    "sidecar": {
        "entry": "backend/main.py",
        "health_path": "/health",
        "startup_timeout_ms": 8000,
    },
    "standalone": {
        "bundle_targets": [],
        "custom_rust_plugins": [],
        "max_ram_mb": None,
    },
    "ai": {
        "default_provider": "gemini",
        "default_model": None,
    },
}


class ManifestError(ValueError):
    """Raised when manifest.json fails parsing, schema, or permission checks."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("; ".join(errors))


def load_schema() -> dict[str, Any]:
    """Load the bundled Draft 2020-12 manifest JSON schema."""
    schema_text = (
        resources.files("desk_apps.schemas")
        .joinpath("manifest.schema.json")
        .read_text(encoding="utf-8")
    )
    return json.loads(schema_text)


def normalize_manifest(raw: dict[str, Any]) -> dict[str, Any]:
    """Return a deep-copied manifest dictionary with all contract defaults applied."""
    normalized = copy.deepcopy(raw)
    for key, default_val in DEFAULT_MANIFEST_FIELDS.items():
        if isinstance(default_val, dict):
            existing = normalized.get(key)
            merged = copy.deepcopy(default_val)
            if isinstance(existing, dict):
                merged.update(copy.deepcopy(existing))
            normalized[key] = merged
        else:
            normalized.setdefault(key, copy.deepcopy(default_val))
    return normalized


def check_permission_hierarchy(manifest: dict[str, Any]) -> list[str]:
    """Enforce L0/L1/L2 permission-level restrictions."""
    level = manifest.get("permission_level", "L0")
    perms = manifest.get("permissions", {})
    errors: list[str] = []

    if level == "L0":
        forbidden = L1_PERMISSIONS + L2_PERMISSIONS
        for perm in forbidden:
            val = perms.get(perm)
            if _is_permission_enabled(val):
                errors.append(
                    f"Permission '{perm}' requires L1/L2, but manifest declares permission_level='L0'."
                )
    elif level == "L1":
        for perm in L2_PERMISSIONS:
            val = perms.get(perm)
            if _is_permission_enabled(val):
                errors.append(
                    f"Permission '{perm}' requires L2, but manifest declares permission_level='L1'."
                )

    return errors


def _is_permission_enabled(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return len(value) > 0
    return value is not None


def validate_manifest_dict(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate raw manifest dict against JSON Schema and permission rules."""
    if not isinstance(raw, dict):
        raise ManifestError(["Manifest root must be a JSON object."])

    schema = load_schema()
    validator = Draft202012Validator(schema)
    schema_errors = sorted(validator.iter_errors(raw), key=lambda e: list(e.path))
    if schema_errors:
        formatted = []
        for err in schema_errors:
            loc = ".".join(str(p) for p in err.path) or "<root>"
            formatted.append(f"{loc}: {err.message}")
        raise ManifestError(formatted)

    normalized = normalize_manifest(raw)
    perm_errors = check_permission_hierarchy(normalized)
    if perm_errors:
        raise ManifestError(perm_errors)

    return normalized


def load_manifest(manifest_path: Path) -> dict[str, Any]:
    """Read, validate, and normalize manifest.json from disk."""
    if not manifest_path.is_file():
        raise ManifestError([f"Manifest file not found: {manifest_path}"])

    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ManifestError([f"Invalid JSON in {manifest_path}: {exc}"]) from exc

    return validate_manifest_dict(raw)
