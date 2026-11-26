#!/usr/bin/env python3
"""Check availability of uv, desk-app CLI, and desk-runtime binary."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

DEFAULT_REPO = os.environ.get(
    "DESK_APPS_REPO", "https://github.com/baronantonov/desk-apps"
)


def _run_version(cmd: list[str]) -> str | None:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        if proc.returncode == 0:
            out = (proc.stdout or proc.stderr).strip()
            return out.splitlines()[0] if out else "ok"
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _find_bin(name: str, extra_paths: list[Path]) -> Path | None:
    exe = f"{name}.exe" if os.name == "nt" else name
    which = shutil.which(exe) or shutil.which(name)
    if which:
        return Path(which)
    for path in extra_paths:
        if path.is_file():
            return path
    return None


def main() -> int:
    system = platform.system().lower()
    machine = platform.machine().lower()
    home = Path.home()
    desk_home = Path(
        os.environ.get("DESK_APPS_HOME", str(home / ".desk-apps"))
    ).expanduser()

    exe_suffix = ".exe" if system == "windows" else ""
    local_bin = home / ".local" / "bin"
    cargo_bin = home / ".cargo" / "bin"

    uv_path = _find_bin(
        "uv",
        [local_bin / f"uv{exe_suffix}", cargo_bin / f"uv{exe_suffix}"],
    )
    desk_app_path = _find_bin(
        "desk-app",
        [local_bin / f"desk-app{exe_suffix}"],
    )
    desk_runtime_path = _find_bin(
        "desk-runtime",
        [desk_home / "bin" / f"desk-runtime{exe_suffix}"],
    )

    uv_info: dict[str, Any] = {
        "installed": uv_path is not None,
        "path": str(uv_path) if uv_path else None,
        "version": _run_version([str(uv_path), "--version"]) if uv_path else None,
    }
    cli_info: dict[str, Any] = {
        "installed": desk_app_path is not None,
        "path": str(desk_app_path) if desk_app_path else None,
        "version": _run_version([str(desk_app_path), "--version"])
        if desk_app_path
        else None,
    }
    runtime_info: dict[str, Any] = {
        "installed": desk_runtime_path is not None,
        "path": str(desk_runtime_path) if desk_runtime_path else None,
        "check_passed": (
            _run_version([str(desk_runtime_path), "--check"]) is not None
            if desk_runtime_path
            else False
        ),
    }

    if system == "windows":
        one_line_install = (
            f'powershell -ExecutionPolicy ByPass -c "irm {DEFAULT_REPO}/raw/main/install.ps1 | iex"'
        )
    else:
        one_line_install = (
            f"curl -fsSL {DEFAULT_REPO}/raw/main/install.sh | bash"
        )

    ok = bool(
        uv_info["installed"]
        and cli_info["installed"]
        and runtime_info["installed"]
        and runtime_info["check_passed"]
    )

    payload = {
        "ok": ok,
        "os": system,
        "arch": machine,
        "desk_apps_home": str(desk_home),
        "uv": uv_info,
        "desk_app": cli_info,
        "desk_runtime": runtime_info,
        "install_commands": {
            "one_liner": one_line_install,
            "uv_cli_only": f'uv tool install --force "git+{DEFAULT_REPO}.git"',
        },
    }
    print(json.dumps(payload, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
