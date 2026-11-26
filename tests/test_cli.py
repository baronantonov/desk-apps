"""End-to-end CLI tests using typer.testing.CliRunner with isolated DESK_APPS_HOME."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from desk_apps import cli, installer
from desk_apps.platforms.base import PlatformDriver
from tests.conftest import make_sample_app


class _RecordingPlatformDriver(PlatformDriver):
    def __init__(self) -> None:
        self.registered: list[str] = []
        self.unregistered: list[str] = []
        self.autostart_calls: list[tuple[str, bool]] = []

    def register_app(
        self,
        record: dict[str, Any],
        runtime_bin: Path,
        registry_path: Path,
        place_desktop_shortcut: bool = False,
    ) -> list[str]:
        self.registered.append(record["id"])
        return [f"mock://desktop/{record['id']}"]

    def unregister_app(self, record: dict[str, Any]) -> list[str]:
        self.unregistered.append(record["id"])
        return [f"mock://desktop/{record['id']}"]

    def set_autostart(
        self,
        record: dict[str, Any],
        runtime_bin: Path,
        registry_path: Path,
        enabled: bool,
    ) -> list[str]:
        self.autostart_calls.append((record["id"], enabled))
        return [f"mock://autostart/{record['id']}"] if enabled else []


def test_cli_full_lifecycle_json(
    tmp_path: Path,
    isolated_desk_apps_home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    driver = _RecordingPlatformDriver()
    monkeypatch.setattr(installer, "get_platform_driver", lambda: driver)

    runner = CliRunner()

    # 1. doctor --json
    doc_res = runner.invoke(cli.app, ["doctor", "--json"])
    assert doc_res.exit_code == 0, doc_res.output
    doc_json = json.loads(doc_res.stdout)
    assert Path(doc_json["home"]) == isolated_desk_apps_home.resolve()
    assert doc_json["installed_apps"] == 0
    assert "desk_runtime" in doc_json
    assert isinstance(doc_json["ok"], bool)
    assert isinstance(doc_json["runtime_ready"], bool)

    # 2. validate <dir> --json (valid & invalid)
    app_src = make_sample_app(
        tmp_path,
        app_id="cli-note",
        name="CLI Note",
        tier="auto",
        permission_level="L1",
        permissions={"notifications": True},
        with_backend=False,
    )
    val_ok = runner.invoke(cli.app, ["validate", str(app_src), "--json"])
    assert val_ok.exit_code == 0, val_ok.output
    assert json.loads(val_ok.stdout)["valid"] is True

    bad_src = make_sample_app(tmp_path, app_id="bad-note", with_ui=False)
    val_bad = runner.invoke(cli.app, ["validate", str(bad_src), "--json"])
    assert val_bad.exit_code == 1
    assert json.loads(val_bad.stdout)["valid"] is False

    # 3. install <dir> --approve --json (verify app/ vs data/ separation)
    inst_res = runner.invoke(cli.app, ["install", str(app_src), "--approve", "--json"])
    assert inst_res.exit_code == 0, inst_res.output
    inst_json = json.loads(inst_res.stdout)
    assert inst_json["status"] == "installed"

    record = inst_json["record"]
    app_dir = Path(record["app_dir"])
    data_dir = Path(record["data_dir"])
    assert app_dir.parent == data_dir.parent
    assert app_dir.name == "app"
    assert data_dir.name == "data"
    assert (app_dir / "ui" / "index.html").is_file()
    assert (data_dir / "files").is_dir()
    assert (data_dir / "webview").is_dir()
    assert record["approved_hash"] == record["source_hash"]
    assert record["tier"] == "instant"
    assert driver.registered == ["cli-note"]

    # Add persistent user data and custom UI marker before upgrading tier
    user_data_file = data_dir / "files" / "user_state.json"
    user_data_file.write_text('{"saved": true}\n', encoding="utf-8")
    custom_ui_marker = app_dir / "ui" / "custom.txt"
    custom_ui_marker.write_text("keep-me\n", encoding="utf-8")

    # 4. list --json
    list_res = runner.invoke(cli.app, ["list", "--json"])
    assert list_res.exit_code == 0, list_res.output
    apps = json.loads(list_res.stdout)["apps"]
    assert len(apps) == 1
    assert apps[0]["id"] == "cli-note"

    # 5. upgrade-tier <id> --to sidecar --json (verify ui/ and data/ preserved!)
    up_sidecar = runner.invoke(cli.app, ["upgrade-tier", "cli-note", "--to", "sidecar", "--json"])
    assert up_sidecar.exit_code == 0, up_sidecar.output
    up_sidecar_json = json.loads(up_sidecar.stdout)
    assert up_sidecar_json["status"] == "upgraded"
    assert up_sidecar_json["record"]["tier"] == "sidecar"
    assert up_sidecar_json["scaffolded_backend"] is True
    assert (app_dir / "backend" / "main.py").is_file()
    assert custom_ui_marker.read_text(encoding="utf-8") == "keep-me\n"
    assert user_data_file.read_text(encoding="utf-8") == '{"saved": true}\n'

    # 6. upgrade-tier <id> --to standalone --json with cargo absent -> fallback to sidecar
    orig_which = shutil.which
    monkeypatch.setattr(
        installer.shutil,
        "which",
        lambda name: None if name == "cargo" else orig_which(name),
    )
    up_standalone = runner.invoke(
        cli.app, ["upgrade-tier", "cli-note", "--to", "standalone", "--json"]
    )
    assert up_standalone.exit_code == 0, up_standalone.output
    up_standalone_json = json.loads(up_standalone.stdout)
    assert up_standalone_json["record"]["tier"] == "sidecar"
    assert up_standalone_json["record"]["requested_tier"] == "standalone"
    assert up_standalone_json["fallback_warning"] is not None
    assert "sidecar" in up_standalone_json["fallback_warning"].lower()

    # 7. remove <id> --json
    rem_res = runner.invoke(cli.app, ["remove", "cli-note", "--json"])
    assert rem_res.exit_code == 0, rem_res.output
    rem_json = json.loads(rem_res.stdout)
    assert rem_json["status"] == "removed"
    assert driver.unregistered == ["cli-note"]
    assert not app_dir.exists()
    assert not data_dir.exists()

    list_after = runner.invoke(cli.app, ["list", "--json"])
    assert list_after.exit_code == 0
    assert json.loads(list_after.stdout)["apps"] == []
