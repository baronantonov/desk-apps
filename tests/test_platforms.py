"""Tests for Linux, macOS, and Windows OS integration drivers."""

from __future__ import annotations

import os
import plistlib
import stat
from pathlib import Path
from typing import Any

import pytest

from desk_apps.icons import generate_icons
from desk_apps.platforms import linux as linux_mod
from desk_apps.platforms import macos as macos_mod
from desk_apps.platforms import windows as windows_mod
from tests.conftest import make_sample_app


def _make_record(tmp_path: Path, *, app_id: str = "plat-app", tray_only: bool = False) -> tuple[dict[str, Any], Path, Path]:
    src = make_sample_app(tmp_path, app_id=app_id, name="Platform App")
    icons_dir = tmp_path / "icons"
    generate_icons(src / "icon.svg", icons_dir)

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    runtime_bin = tmp_path / "desk-runtime"
    runtime_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    registry_path = tmp_path / "registry.json"

    record: dict[str, Any] = {
        "id": app_id,
        "name": "Platform App",
        "version": "0.1.0",
        "description": "Test platform registration",
        "app_dir": str(src),
        "data_dir": str(data_dir),
        "icon_dir": str(icons_dir),
        "window": {"tray_only": tray_only},
        "platform_artifacts": [],
    }
    return record, runtime_bin, registry_path


def test_linux_driver_desktop_icons_autostart_and_nvidia_wayland_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_home = Path(os.environ["HOME"])
    record, runtime_bin, registry_path = _make_record(tmp_path, app_id="linux-demo")

    db_calls: list[list[str]] = []
    monkeypatch.setattr(linux_mod.shutil, "which", lambda name: "/usr/bin/update-desktop-database" if name == "update-desktop-database" else None)
    monkeypatch.setattr(linux_mod.subprocess, "run", lambda cmd, **kw: db_calls.append(list(cmd)))
    monkeypatch.setattr(linux_mod, "detect_display_server", lambda _os: "wayland")
    monkeypatch.setattr(linux_mod, "detect_nvidia_gpu", lambda _os: True)

    driver = linux_mod.LinuxPlatformDriver(user_home=user_home)
    artifacts = driver.register_app(record, runtime_bin, registry_path)
    autostart_artifacts = driver.set_autostart(record, runtime_bin, registry_path, enabled=True)
    record["platform_artifacts"] = artifacts + autostart_artifacts

    desktop_file = user_home / ".local" / "share" / "applications" / "desk-app-linux-demo.desktop"
    svg_icon = user_home / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps" / "desk-app-linux-demo.svg"
    png_icon = user_home / ".local" / "share" / "icons" / "hicolor" / "256x256" / "apps" / "desk-app-linux-demo.png"
    autostart_file = user_home / ".config" / "autostart" / "desk-app-linux-demo.desktop"

    assert desktop_file.is_file()
    assert svg_icon.is_file()
    assert png_icon.is_file()
    assert autostart_file.is_file()
    assert db_calls == [["/usr/bin/update-desktop-database", str(desktop_file.parent)]]

    desktop_text = desktop_file.read_text(encoding="utf-8")
    assert "StartupWMClass=desk-app-linux-demo" in desktop_text
    assert "Icon=desk-app-linux-demo" in desktop_text
    assert "Exec=env WEBKIT_DISABLE_DMABUF_RENDERER=1 " in desktop_text

    autostart_text = autostart_file.read_text(encoding="utf-8")
    assert "StartupWMClass=desk-app-linux-demo" in autostart_text
    assert "WEBKIT_DISABLE_DMABUF_RENDERER=1" in autostart_text

    # Without NVIDIA+Wayland, wrapper env is omitted
    monkeypatch.setattr(linux_mod, "detect_nvidia_gpu", lambda _os: False)
    driver.register_app(record, runtime_bin, registry_path)
    assert "WEBKIT_DISABLE_DMABUF_RENDERER=1" not in desktop_file.read_text(encoding="utf-8")

    # Disable autostart and unregister cleans up
    assert driver.set_autostart(record, runtime_bin, registry_path, enabled=False) == []
    assert not autostart_file.exists()

    removed = driver.unregister_app(record)
    assert str(desktop_file) in removed
    assert not desktop_file.exists()
    assert not svg_icon.exists()


def test_macos_driver_bundle_lsui_element_codesign_and_launch_agent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_home = Path(os.environ["HOME"])
    record_tray, runtime_bin, registry_path = _make_record(tmp_path / "t", app_id="mac-tray", tray_only=True)
    record_std, _, _ = _make_record(tmp_path / "s", app_id="mac-std", tray_only=False)

    codesign_calls: list[list[str]] = []
    monkeypatch.setattr(macos_mod.sys, "platform", "darwin")
    monkeypatch.setattr(macos_mod.shutil, "which", lambda name: "/usr/bin/codesign" if name == "codesign" else None)
    monkeypatch.setattr(macos_mod.subprocess, "run", lambda cmd, **kw: codesign_calls.append(list(cmd)))

    driver = macos_mod.MacOSPlatformDriver(user_home=user_home)

    # tray_only=True sets LSUIElement=True
    driver.register_app(record_tray, runtime_bin, registry_path)
    tray_bundle = user_home / "Applications" / "Platform App.app"
    plist_path = tray_bundle / "Contents" / "Info.plist"
    assert plist_path.is_file()
    plist_tray = plistlib.loads(plist_path.read_bytes())
    assert plist_tray["LSUIElement"] is True
    assert plist_tray["CFBundleIdentifier"] == "dev.deskapps.mac-tray"
    assert (tray_bundle / "Contents" / "Resources" / "icon.icns").is_file()

    exe_path = tray_bundle / "Contents" / "MacOS" / "mac-tray"
    assert exe_path.is_file()
    if os.name != "nt":
        assert exe_path.stat().st_mode & stat.S_IXUSR
    assert str(runtime_bin) in exe_path.read_text(encoding="utf-8")
    assert codesign_calls == [["codesign", "--force", "--deep", "--sign", "-", str(tray_bundle)]]

    # tray_only=False omits LSUIElement
    record_std["name"] = "Standard Mac App"
    driver.register_app(record_std, runtime_bin, registry_path)
    std_plist = plistlib.loads(
        (user_home / "Applications" / "Standard Mac App.app" / "Contents" / "Info.plist").read_bytes()
    )
    assert not std_plist.get("LSUIElement", False)

    # LaunchAgents autostart
    la_artifacts = driver.set_autostart(record_tray, runtime_bin, registry_path, enabled=True)
    la_path = user_home / "Library" / "LaunchAgents" / "dev.deskapps.mac-tray.plist"
    assert la_artifacts == [str(la_path)]
    assert la_path.is_file()
    la_data = plistlib.loads(la_path.read_bytes())
    assert la_data["Label"] == "dev.deskapps.mac-tray"
    assert la_data["RunAtLoad"] is True
    assert str(runtime_bin) in la_data["ProgramArguments"]

    assert driver.set_autostart(record_tray, runtime_bin, registry_path, enabled=False) == []
    assert not la_path.exists()


def test_windows_driver_powershell_shortcut_and_registry_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    appdata = tmp_path / "AppData" / "Roaming"
    record, runtime_bin, registry_path = _make_record(tmp_path, app_id="win-demo")

    invocations: list[list[str]] = []
    monkeypatch.setattr(windows_mod.sys, "platform", "win32")
    monkeypatch.setattr(windows_mod.subprocess, "run", lambda cmd, **kw: invocations.append(list(cmd)))

    driver = windows_mod.WindowsPlatformDriver(appdata_dir=appdata)
    artifacts = driver.register_app(record, runtime_bin, registry_path)

    expected_lnk = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Desk Apps" / "Platform App.lnk"
    assert artifacts == [str(expected_lnk)]
    assert len(invocations) == 1

    ps_cmd = invocations[0]
    assert ps_cmd[0] == "powershell.exe"
    script = ps_cmd[-1]
    assert "WScript.Shell" in script
    assert str(expected_lnk) in script
    assert str(Path(record["icon_dir"]) / "icon.ico") in script
    assert "SetAppUserModelId" in script
    assert "dev.deskapps.win-demo" in script
    assert "$s.WindowStyle = 7" in script

    # Autostart enable -> reg add HKCU\...\Run
    run_entries = driver.set_autostart(record, runtime_bin, registry_path, enabled=True)
    assert run_entries == [r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run\DeskApps_win-demo"]
    reg_add = invocations[-1]
    assert reg_add[:4] == ["reg", "add", r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run", "/v"]
    assert "DeskApps_win-demo" in reg_add

    # Autostart disable -> reg delete
    assert driver.set_autostart(record, runtime_bin, registry_path, enabled=False) == []
    reg_del = invocations[-1]
    assert reg_del[:4] == ["reg", "delete", r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run", "/v"]
    assert "DeskApps_win-demo" in reg_del


def test_linux_escapes_percent_in_desktop_exec(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_home = Path(os.environ["HOME"])
    record, _, registry_path = _make_record(tmp_path, app_id="pct-demo")
    runtime_bin = tmp_path / "100%safe" / "desk-runtime"
    runtime_bin.parent.mkdir(parents=True, exist_ok=True)
    runtime_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

    monkeypatch.setattr(linux_mod.shutil, "which", lambda _name: None)
    monkeypatch.setattr(linux_mod, "detect_display_server", lambda _os: "x11")
    monkeypatch.setattr(linux_mod, "detect_nvidia_gpu", lambda _os: False)

    driver = linux_mod.LinuxPlatformDriver(user_home=user_home)
    driver.register_app(record, runtime_bin, registry_path)

    desktop_file = user_home / ".local" / "share" / "applications" / "desk-app-pct-demo.desktop"
    exec_line = next(
        line for line in desktop_file.read_text(encoding="utf-8").splitlines() if line.startswith("Exec=")
    )
    assert "100%%safe" in exec_line and "desk-runtime" in exec_line
    assert linux_mod._desktop_quote("foo %f bar") == '"foo %%f bar"'


def test_macos_launcher_uses_shlex_quote(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import shlex

    user_home = Path(os.environ["HOME"])
    special_dir = tmp_path / "my app's $HOME"
    special_dir.mkdir(parents=True, exist_ok=True)
    record, _, _ = _make_record(special_dir, app_id="mac-quote")
    runtime_bin = special_dir / "desk-runtime"
    runtime_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    registry_path = special_dir / "registry.json"

    monkeypatch.setattr(macos_mod.sys, "platform", "linux")
    driver = macos_mod.MacOSPlatformDriver(user_home=user_home)
    driver.register_app(record, runtime_bin, registry_path)

    exe_path = user_home / "Applications" / "Platform App.app" / "Contents" / "MacOS" / "mac-quote"
    script = exe_path.read_text(encoding="utf-8")
    assert shlex.quote(str(runtime_bin)) in script
    assert shlex.quote(str(record["app_dir"])) in script
    assert f'exec "{runtime_bin}"' not in script
