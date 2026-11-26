"""Runtime directory layout resolution for desk-apps."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def get_home(home: Path | str | None = None) -> Path:
    """Return DESK_APPS_HOME from argument, env override, or ~/.desk-apps."""
    if home is not None:
        return Path(home).expanduser().resolve()
    env_home = os.environ.get("DESK_APPS_HOME")
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".desk-apps").resolve()


def get_bin_dir(home: Path | str | None = None) -> Path:
    """Return ~/.desk-apps/bin."""
    return get_home(home) / "bin"


def get_runtime_binary_path(home: Path | str | None = None) -> Path:
    """Return expected path to desk-runtime(.exe) inside bin/."""
    name = "desk-runtime.exe" if sys.platform == "win32" else "desk-runtime"
    return get_bin_dir(home) / name


def resolve_runtime_binary(home: Path | str | None = None) -> Path | None:
    """Find an existing desk-runtime binary from env, bin/, or PATH."""
    env_bin = os.environ.get("DESK_RUNTIME_BIN")
    if env_bin:
        candidate = Path(env_bin).expanduser().resolve()
        if candidate.is_file():
            return candidate

    local_bin = get_runtime_binary_path(home)
    if local_bin.is_file():
        return local_bin

    which_bin = shutil.which("desk-runtime.exe" if sys.platform == "win32" else "desk-runtime")
    if which_bin:
        return Path(which_bin).resolve()

    return None


def get_registry_path(home: Path | str | None = None) -> Path:
    """Return ~/.desk-apps/registry.json."""
    return get_home(home) / "registry.json"


def get_bridge_path(home: Path | str | None = None) -> Path:
    """Return ~/.desk-apps/bridge.json."""
    return get_home(home) / "bridge.json"


def get_logs_dir(home: Path | str | None = None) -> Path:
    """Return ~/.desk-apps/logs."""
    return get_home(home) / "logs"


def get_log_path(app_id: str, home: Path | str | None = None) -> Path:
    """Return ~/.desk-apps/logs/<app-id>.log."""
    return get_logs_dir(home) / f"{app_id}.log"


def get_apps_root(home: Path | str | None = None) -> Path:
    """Return ~/.desk-apps/apps."""
    return get_home(home) / "apps"


def get_app_root(app_id: str, home: Path | str | None = None) -> Path:
    """Return ~/.desk-apps/apps/<app-id>."""
    return get_apps_root(home) / app_id


def get_app_dir(app_id: str, home: Path | str | None = None) -> Path:
    """Return ~/.desk-apps/apps/<app-id>/app."""
    return get_app_root(app_id, home) / "app"


def get_data_dir(app_id: str, home: Path | str | None = None) -> Path:
    """Return ~/.desk-apps/apps/<app-id>/data."""
    return get_app_root(app_id, home) / "data"


def get_icons_dir(app_id: str, home: Path | str | None = None) -> Path:
    """Return ~/.desk-apps/apps/<app-id>/icons."""
    return get_app_root(app_id, home) / "icons"


def ensure_base_dirs(home: Path | str | None = None) -> Path:
    """Ensure base runtime directories exist and return resolved home."""
    root = get_home(home)
    root.mkdir(parents=True, exist_ok=True)
    get_bin_dir(root).mkdir(parents=True, exist_ok=True)
    get_logs_dir(root).mkdir(parents=True, exist_ok=True)
    get_apps_root(root).mkdir(parents=True, exist_ok=True)
    return root
