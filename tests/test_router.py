"""Tests for the 3-tier execution router (instant / sidecar / standalone)."""

from __future__ import annotations

from pathlib import Path

import pytest

from desk_apps.manifest import load_manifest
from desk_apps.router import resolve_tier
from tests.conftest import make_sample_app


def test_auto_selects_instant_for_pure_ui_app(tmp_path: Path) -> None:
    app_dir = make_sample_app(tmp_path, app_id="pure-ui", tier="auto", with_backend=False)
    manifest = load_manifest(app_dir / "manifest.json")

    res = resolve_tier(manifest=manifest, app_dir=app_dir, cargo_available=False)

    assert res["tier"] == "instant"
    assert res["requested_tier"] == "auto"
    assert res["fallback_warning"] is None


def test_auto_selects_sidecar_when_backend_exists(tmp_path: Path) -> None:
    app_dir = make_sample_app(tmp_path, app_id="py-sidecar", tier="auto", with_backend=True)
    manifest = load_manifest(app_dir / "manifest.json")

    res = resolve_tier(manifest=manifest, app_dir=app_dir, cargo_available=False)

    assert res["tier"] == "sidecar"
    assert res["requested_tier"] == "auto"
    assert res["fallback_warning"] is None


def test_explicit_sidecar_tier_selected(tmp_path: Path) -> None:
    app_dir = make_sample_app(tmp_path, app_id="explicit-sidecar", tier="sidecar", with_backend=False)
    manifest = load_manifest(app_dir / "manifest.json")

    res = resolve_tier(manifest=manifest, app_dir=app_dir, cargo_available=True)

    assert res["tier"] == "sidecar"
    assert res["requested_tier"] == "sidecar"
    assert res["fallback_warning"] is None


def test_standalone_selected_when_cargo_available(tmp_path: Path) -> None:
    app_dir = make_sample_app(tmp_path, app_id="native-standalone", tier="standalone")
    manifest = load_manifest(app_dir / "manifest.json")

    res = resolve_tier(manifest=manifest, app_dir=app_dir, cargo_available=True)

    assert res["tier"] == "standalone"
    assert res["requested_tier"] == "standalone"
    assert res["fallback_warning"] is None


def test_standalone_falls_back_to_sidecar_when_cargo_missing(tmp_path: Path) -> None:
    app_dir = make_sample_app(
        tmp_path,
        app_id="fallback-app",
        tier="auto",
        extra_manifest={"standalone": {"bundle_targets": ["deb"], "max_ram_mb": 40}},
    )
    manifest = load_manifest(app_dir / "manifest.json")

    res_explicit = resolve_tier(
        manifest=manifest,
        app_dir=app_dir,
        cargo_available=False,
        requested_tier="standalone",
    )
    assert res_explicit["tier"] == "sidecar"
    assert res_explicit["requested_tier"] == "standalone"
    assert res_explicit["fallback_warning"] is not None
    assert "cargo" in res_explicit["fallback_warning"].lower()
    assert "sidecar" in res_explicit["fallback_warning"].lower()

    res_auto = resolve_tier(manifest=manifest, app_dir=app_dir, cargo_available=False)
    assert res_auto["tier"] == "sidecar"
    assert res_auto["fallback_warning"] is not None


def test_unsupported_tier_raises_value_error(tmp_path: Path) -> None:
    app_dir = make_sample_app(tmp_path, app_id="bad-tier")
    manifest = load_manifest(app_dir / "manifest.json")

    with pytest.raises(ValueError, match="Unsupported tier"):
        resolve_tier(manifest=manifest, app_dir=app_dir, cargo_available=True, requested_tier="wasm")
