"""Linux XDG desktop entry, icon, and autostart driver."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Any

from desk_apps.doctor import detect_display_server, detect_nvidia_gpu
from desk_apps.platforms.base import PlatformDriver


def _desktop_quote(arg: str) -> str:
    """Quote an argument safely for XDG .desktop Exec= lines."""
    if not arg:
        return '""'
    escaped = arg.replace("%", "%%")
    if any(ch in escaped for ch in (' ', '\t', '\n', '"', "'", '\\', '$', '`')):
        escaped = (
            escaped.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("$", "\\$")
            .replace("`", "\\`")
        )
        return f'"{escaped}"'
    return escaped


def _sanitize_desktop_text(text: str) -> str:
    return text.replace("\n", " ").replace("\r", " ").strip()


def _build_exec_command(
    record: dict[str, Any],
    runtime_bin: Path,
    registry_path: Path,
) -> str:
    args = [
        str(runtime_bin),
        "--app",
        str(record["app_dir"]),
        "--data",
        str(record["data_dir"]),
        "--registry",
        str(registry_path),
    ]
    if detect_display_server("linux") == "wayland" and detect_nvidia_gpu("linux"):
        args = ["env", "WEBKIT_DISABLE_DMABUF_RENDERER=1", *args]
    return " ".join(_desktop_quote(a) for a in args)


def _render_desktop_entry(
    record: dict[str, Any],
    exec_cmd: str,
    icon_name: str,
) -> str:
    app_id = record["id"]
    name = _sanitize_desktop_text(record.get("name", app_id))
    comment = _sanitize_desktop_text(record.get("description", "")) or name
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        "Version=1.0",
        f"Name={name}",
        f"Comment={comment}",
        f"Exec={exec_cmd}",
        f"Icon={icon_name}",
        "Terminal=false",
        "Categories=Utility;",
        f"StartupWMClass=desk-app-{app_id}",
        "StartupNotify=true",
    ]
    return "\n".join(lines) + "\n"


def _desktop_dirs(home_dir: Path) -> list[Path]:
    candidates = [home_dir / "Desktop", home_dir / "Рабочий стол"]
    existing: list[Path] = []
    for cand in candidates:
        if cand.is_dir() and cand not in existing:
            existing.append(cand)
    return existing


class LinuxPlatformDriver(PlatformDriver):
    """Manages XDG .desktop launchers, hicolor icons, and ~/.config/autostart."""

    def __init__(self, user_home: Path | None = None) -> None:
        self.user_home = (user_home or Path.home()).expanduser().resolve()

    @property
    def applications_dir(self) -> Path:
        xdg_data = Path(os.environ.get("XDG_DATA_HOME", self.user_home / ".local" / "share"))
        return xdg_data / "applications"

    @property
    def icons_base_dir(self) -> Path:
        xdg_data = Path(os.environ.get("XDG_DATA_HOME", self.user_home / ".local" / "share"))
        return xdg_data / "icons" / "hicolor"

    @property
    def autostart_dir(self) -> Path:
        xdg_cfg = Path(os.environ.get("XDG_CONFIG_HOME", self.user_home / ".config"))
        return xdg_cfg / "autostart"

    def _refresh_desktop_db(self) -> None:
        updater = shutil.which("update-desktop-database")
        if updater and self.applications_dir.is_dir():
            try:
                subprocess.run(
                    [updater, str(self.applications_dir)],
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass

    def register_app(
        self,
        record: dict[str, Any],
        runtime_bin: Path,
        registry_path: Path,
        place_desktop_shortcut: bool = False,
    ) -> list[str]:
        app_id = record["id"]
        icon_name = f"desk-app-{app_id}"
        desktop_filename = f"desk-app-{app_id}.desktop"
        artifacts: list[str] = []

        # Install SVG + PNG icons into hicolor theme
        svg_src = Path(record["app_dir"]) / "icon.svg"
        if svg_src.is_file():
            svg_dst = self.icons_base_dir / "scalable" / "apps" / f"{icon_name}.svg"
            svg_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(svg_src, svg_dst)
            artifacts.append(str(svg_dst))

        png_src = Path(record["icon_dir"]) / "icon.png"
        if png_src.is_file():
            png_dst = self.icons_base_dir / "256x256" / "apps" / f"{icon_name}.png"
            png_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(png_src, png_dst)
            artifacts.append(str(png_dst))

        exec_cmd = _build_exec_command(record, runtime_bin, registry_path)
        entry_text = _render_desktop_entry(record, exec_cmd, icon_name)

        self.applications_dir.mkdir(parents=True, exist_ok=True)
        app_desktop = self.applications_dir / desktop_filename
        app_desktop.write_text(entry_text, encoding="utf-8")
        app_desktop.chmod(0o755)
        artifacts.append(str(app_desktop))

        if place_desktop_shortcut:
            for ddir in _desktop_dirs(self.user_home):
                shortcut = ddir / desktop_filename
                shortcut.write_text(entry_text, encoding="utf-8")
                shortcut.chmod(0o755)
                artifacts.append(str(shortcut))

        self._refresh_desktop_db()
        return artifacts

    def unregister_app(self, record: dict[str, Any]) -> list[str]:
        app_id = record["id"]
        removed: list[str] = []

        known_paths = {Path(p) for p in record.get("platform_artifacts", [])}
        known_paths.update(
            {
                self.applications_dir / f"desk-app-{app_id}.desktop",
                self.autostart_dir / f"desk-app-{app_id}.desktop",
                self.icons_base_dir / "scalable" / "apps" / f"desk-app-{app_id}.svg",
                self.icons_base_dir / "256x256" / "apps" / f"desk-app-{app_id}.png",
            }
        )
        for ddir in _desktop_dirs(self.user_home):
            known_paths.add(ddir / f"desk-app-{app_id}.desktop")

        for path in known_paths:
            if path.is_file() or path.is_symlink():
                path.unlink(missing_ok=True)
                removed.append(str(path))

        self._refresh_desktop_db()
        return removed

    def set_autostart(
        self,
        record: dict[str, Any],
        runtime_bin: Path,
        registry_path: Path,
        enabled: bool,
    ) -> list[str]:
        app_id = record["id"]
        autostart_file = self.autostart_dir / f"desk-app-{app_id}.desktop"
        if not enabled:
            autostart_file.unlink(missing_ok=True)
            return []

        self.autostart_dir.mkdir(parents=True, exist_ok=True)
        exec_cmd = _build_exec_command(record, runtime_bin, registry_path)
        entry_text = _render_desktop_entry(record, exec_cmd, f"desk-app-{app_id}")
        autostart_file.write_text(entry_text, encoding="utf-8")
        autostart_file.chmod(0o755)
        return [str(autostart_file)]
