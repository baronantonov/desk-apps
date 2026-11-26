"""3-Tier Auto-Router for desk-apps (instant / sidecar / standalone)."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def resolve_tier(
    manifest: dict[str, Any],
    app_dir: Path,
    cargo_available: bool,
    requested_tier: str | None = None,
) -> dict[str, Any]:
    """Resolve effective execution tier and handle standalone->sidecar fallback."""
    req = requested_tier or manifest.get("tier", "auto")
    standalone_cfg = manifest.get("standalone") or {}
    sidecar_cfg = manifest.get("sidecar") or {}
    sidecar_entry = sidecar_cfg.get("entry") or "backend/main.py"

    has_backend = (
        (app_dir / "backend" / "main.py").is_file()
        or (app_dir / sidecar_entry).is_file()
    )
    wants_standalone = bool(
        standalone_cfg.get("bundle_targets")
        or standalone_cfg.get("custom_rust_plugins")
        or standalone_cfg.get("max_ram_mb") is not None
    )

    fallback_warning: str | None = None

    if req == "standalone":
        target = "standalone"
        reason = "Explicitly requested standalone tier."
    elif req == "sidecar":
        target = "sidecar"
        reason = "Explicitly requested sidecar tier."
    elif req == "instant":
        target = "instant"
        reason = "Explicitly requested instant tier."
    elif req == "auto":
        if wants_standalone:
            target = "standalone"
            reason = "Standalone config fields detected in manifest."
        elif has_backend:
            target = "sidecar"
            reason = "Python sidecar entrypoint detected."
        else:
            target = "instant"
            reason = "Pure UI frontend detected with no backend sidecar."
    else:
        raise ValueError(f"Unsupported tier: {req!r}")

    if target == "standalone" and not cargo_available:
        fallback_warning = (
            "Standalone tier selected, but Rust 'cargo' toolchain is not installed. "
            "Gracefully falling back to Tier 2 ('sidecar')."
        )
        target = "sidecar"

    return {
        "tier": target,
        "requested_tier": req,
        "fallback_warning": fallback_warning,
        "reason": reason,
    }
