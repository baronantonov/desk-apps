"""Tests for Hash Guard deterministic SHA-256 hashing and approval transitions."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest

from desk_apps import installer
from desk_apps.platforms.base import PlatformDriver
from desk_apps.security import compute_app_hash, verify_hash_guard
from tests.conftest import make_sample_app


class _StubPlatformDriver(PlatformDriver):
    def register_app(
        self,
        record: dict[str, Any],
        runtime_bin: Path,
        registry_path: Path,
        place_desktop_shortcut: bool = False,
    ) -> list[str]:
        return []

    def unregister_app(self, record: dict[str, Any]) -> list[str]:
        return []

    def set_autostart(
        self,
        record: dict[str, Any],
        runtime_bin: Path,
        registry_path: Path,
        enabled: bool,
    ) -> list[str]:
        return []


def test_deterministic_sha256_matches_contract_byte_for_byte(tmp_path: Path) -> None:
    app_dir = make_sample_app(tmp_path, app_id="hash-check", with_backend=True)
    # Add extra nested files plus ignored artifacts (.git, __pycache__, *.pyc, hidden)
    (app_dir / "ui" / "nested").mkdir(parents=True)
    (app_dir / "ui" / "nested" / "app.js").write_bytes(b"console.log('hi');\n")
    (app_dir / ".git").mkdir()
    (app_dir / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (app_dir / ".env").write_text("SECRET=ignored\n", encoding="utf-8")
    (app_dir / "backend" / "__pycache__").mkdir()
    (app_dir / "backend" / "__pycache__" / "main.cpython-312.pyc").write_bytes(b"\x00\x01\x02")
    (app_dir / "backend" / "stale.pyc").write_bytes(b"\x03\x04")
    (app_dir / "node_modules" / "pkg").mkdir(parents=True)
    (app_dir / "node_modules" / "pkg" / "index.js").write_text("ignored", encoding="utf-8")

    expected_files = [
        ("backend/main.py", app_dir / "backend" / "main.py"),
        ("icon.svg", app_dir / "icon.svg"),
        ("manifest.json", app_dir / "manifest.json"),
        ("ui/index.html", app_dir / "ui" / "index.html"),
        ("ui/nested/app.js", app_dir / "ui" / "nested" / "app.js"),
    ]
    expected_files.sort(key=lambda item: item[0].encode("utf-8"))

    manual = hashlib.sha256()
    for rel_posix, path in expected_files:
        manual.update(rel_posix.encode("utf-8"))
        manual.update(b"\x00")
        manual.update(path.read_bytes())
        manual.update(b"\x0a")

    assert compute_app_hash(app_dir) == manual.hexdigest()


def test_hash_guard_state_transitions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(installer, "get_platform_driver", lambda: _StubPlatformDriver())

    # 1. L0 app -> ok immediately without --approve
    l0_src = make_sample_app(tmp_path, app_id="l0-app", permission_level="L0")
    l0_res = installer.install_app(l0_src, approve=False)
    l0_record = l0_res["record"]
    assert l0_record["approved_hash"] == l0_record["source_hash"]
    assert verify_hash_guard(l0_record)["status"] == "ok"

    # 2. L1 app installed without --approve -> needs_approval
    l1_src = make_sample_app(
        tmp_path,
        app_id="l1-unapproved",
        permission_level="L1",
        permissions={"notifications": True},
    )
    l1_res = installer.install_app(l1_src, approve=False)
    l1_record = l1_res["record"]
    assert l1_record["approved_hash"] is None
    assert verify_hash_guard(l1_record)["status"] == "needs_approval"

    # 3. L2 app installed with --approve -> ok
    l2_src = make_sample_app(
        tmp_path,
        app_id="l2-approved",
        permission_level="L2",
        permissions={"shell": True},
    )
    l2_res = installer.install_app(l2_src, approve=True)
    l2_record = l2_res["record"]
    assert l2_record["approved_hash"] == l2_record["source_hash"]
    assert verify_hash_guard(l2_record)["status"] == "ok"

    # 4. Modifying a file inside data/ leaves Hash Guard status == ok
    data_file = Path(l2_record["data_dir"]) / "files" / "user-note.txt"
    data_file.write_text("user persistent data", encoding="utf-8")
    assert verify_hash_guard(l2_record)["status"] == "ok"

    # 5. Modifying a file inside app/ invalidates approval -> tampered
    app_index = Path(l2_record["app_dir"]) / "ui" / "index.html"
    app_index.write_text("<html><body>modified!</body></html>", encoding="utf-8")
    guard = verify_hash_guard(l2_record)
    assert guard["status"] == "tampered"
    assert guard["current_hash"] != guard["approved_hash"]


def test_upgrade_tier_does_not_auto_approve_tampered_or_unapproved_l1_l2(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(installer, "get_platform_driver", lambda: _StubPlatformDriver())

    # 1. Approved L1 app that is NOT tampered retains approval after upgrade_tier
    clean_src = make_sample_app(
        tmp_path,
        app_id="l1-clean",
        permission_level="L1",
        permissions={"notifications": True},
    )
    installer.install_app(clean_src, approve=True)
    clean_up = installer.upgrade_tier("l1-clean", "sidecar")
    assert clean_up["record"]["approved_hash"] == clean_up["record"]["source_hash"]
    assert verify_hash_guard(clean_up["record"])["status"] == "ok"

    # 2. Approved L2 app tampered before upgrade_tier must lose approval (approved_hash = None)
    tampered_src = make_sample_app(
        tmp_path,
        app_id="l2-tampered",
        permission_level="L2",
        permissions={"shell": True},
    )
    tampered_res = installer.install_app(tampered_src, approve=True)
    tampered_ui = Path(tampered_res["record"]["app_dir"]) / "ui" / "index.html"
    tampered_ui.write_text("<html><body>evil payload</body></html>", encoding="utf-8")

    tampered_up = installer.upgrade_tier("l2-tampered", "sidecar")
    assert tampered_up["record"]["approved_hash"] is None
    assert verify_hash_guard(tampered_up["record"])["status"] == "needs_approval"

    # 3. Unapproved L1 app stays unapproved after upgrade_tier
    unapproved_src = make_sample_app(
        tmp_path,
        app_id="l1-unapproved-up",
        permission_level="L1",
        permissions={"tray": True},
    )
    installer.install_app(unapproved_src, approve=False)
    unapproved_up = installer.upgrade_tier("l1-unapproved-up", "sidecar")
    assert unapproved_up["record"]["approved_hash"] is None
    assert verify_hash_guard(unapproved_up["record"])["status"] == "needs_approval"
