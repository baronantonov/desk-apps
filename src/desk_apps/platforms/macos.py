"""macOS .app bundle and LaunchAgent autostart driver."""

from __future__ import annotations

import plistlib
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from desk_apps.platforms.base import PlatformDriver


def _safe_app_name(name: str, fallback: str) -> str:
    cleaned = re.sub(r'[/:\\<>|"?*]+', "-", name).strip()
    return cleaned or fallback


class MacOSPlatformDriver(PlatformDriver):
    """Creates ~/Applications/<Name>.app bundles and LaunchAgents."""

    def __init__(self, user_home: Path | None = None) -> None:
        self.user_home = (user_home or Path.home()).expanduser().resolve()

    @property
    def applications_dir(self) -> Path:
        return self.user_home / "Applications"

    @property
    def launch_agents_dir(self) -> Path:
        return self.user_home / "Library" / "LaunchAgents"

    def _bundle_path(self, record: dict[str, Any]) -> Path:
        safe_name = _safe_app_name(record.get("name", record["id"]), record["id"])
        return self.applications_dir / f"{safe_name}.app"

    def _launch_agent_path(self, app_id: str) -> Path:
        return self.launch_agents_dir / f"dev.deskapps.{app_id}.plist"

    def register_app(
        self,
        record: dict[str, Any],
        runtime_bin: Path,
        registry_path: Path,
        place_desktop_shortcut: bool = False,
    ) -> list[str]:
        app_id = record["id"]
        bundle = self._bundle_path(record)
        contents = bundle / "Contents"
        macos_dir = contents / "MacOS"
        resources_dir = contents / "Resources"
        macos_dir.mkdir(parents=True, exist_ok=True)
        resources_dir.mkdir(parents=True, exist_ok=True)

        tray_only = bool((record.get("window") or {}).get("tray_only", False))
        plist_data: dict[str, Any] = {
            "CFBundleName": record.get("name", app_id),
            "CFBundleDisplayName": record.get("name", app_id),
            "CFBundleIdentifier": f"dev.deskapps.{app_id}",
            "CFBundleVersion": record.get("version", "0.1.0"),
            "CFBundleShortVersionString": record.get("version", "0.1.0"),
            "CFBundlePackageType": "APPL",
            "CFBundleExecutable": app_id,
            "CFBundleIconFile": "icon.icns",
            "NSHighResolutionCapable": True,
        }
        if tray_only:
            plist_data["LSUIElement"] = True

        info_plist = contents / "Info.plist"
        with info_plist.open("wb") as fh:
            plistlib.dump(plist_data, fh)

        launcher = macos_dir / app_id
        exec_line = " ".join(
            shlex.quote(part)
            for part in (
                str(runtime_bin),
                "--app",
                str(record["app_dir"]),
                "--data",
                str(record["data_dir"]),
                "--registry",
                str(registry_path),
            )
        )
        script = f'#!/bin/sh\nexec {exec_line} "$@"\n'
        launcher.write_text(script, encoding="utf-8")
        launcher.chmod(0o755)

        icns_src = Path(record["icon_dir"]) / "icon.icns"
        if icns_src.is_file():
            shutil.copy2(icns_src, resources_dir / "icon.icns")

        if sys.platform == "darwin" and shutil.which("codesign"):
            try:
                subprocess.run(
                    ["codesign", "--force", "--deep", "--sign", "-", str(bundle)],
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass

        artifacts = [str(bundle)]
        if place_desktop_shortcut:
            desktop_link = self.user_home / "Desktop" / bundle.name
            if desktop_link.parent.is_dir():
                if desktop_link.is_symlink() or desktop_link.exists():
                    desktop_link.unlink(missing_ok=True)
                desktop_link.symlink_to(bundle)
                artifacts.append(str(desktop_link))

        return artifacts

    def unregister_app(self, record: dict[str, Any]) -> list[str]:
        removed: list[str] = []
        bundle = self._bundle_path(record)
        plist_path = self._launch_agent_path(record["id"])

        for artifact in record.get("platform_artifacts", []):
            p = Path(artifact)
            if p.is_symlink() or p.is_file():
                p.unlink(missing_ok=True)
                removed.append(str(p))
            elif p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
                removed.append(str(p))

        if bundle.is_dir():
            shutil.rmtree(bundle, ignore_errors=True)
            removed.append(str(bundle))

        if plist_path.is_file():
            plist_path.unlink(missing_ok=True)
            removed.append(str(plist_path))

        return removed

    def set_autostart(
        self,
        record: dict[str, Any],
        runtime_bin: Path,
        registry_path: Path,
        enabled: bool,
    ) -> list[str]:
        app_id = record["id"]
        plist_path = self._launch_agent_path(app_id)
        if not enabled:
            plist_path.unlink(missing_ok=True)
            return []

        self.launch_agents_dir.mkdir(parents=True, exist_ok=True)
        plist_data = {
            "Label": f"dev.deskapps.{app_id}",
            "ProgramArguments": [
                str(runtime_bin),
                "--app",
                str(record["app_dir"]),
                "--data",
                str(record["data_dir"]),
                "--registry",
                str(registry_path),
            ],
            "RunAtLoad": True,
            "KeepAlive": False,
        }
        with plist_path.open("wb") as fh:
            plistlib.dump(plist_data, fh)
        return [str(plist_path)]
