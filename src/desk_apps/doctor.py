"""Environment and toolchain diagnostics for desk-apps."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import keyring

from desk_apps.paths import get_home, get_runtime_binary_path, resolve_runtime_binary
from desk_apps.registry import list_apps


def detect_os() -> str:
    """Return normalized OS name: 'linux', 'darwin', or 'windows'."""
    plat = sys.platform
    if plat.startswith("linux"):
        return "linux"
    if plat == "darwin":
        return "darwin"
    if plat in ("win32", "cygwin"):
        return "windows"
    return platform.system().lower()


def detect_arch() -> str:
    """Return normalized CPU architecture: 'x86_64' or 'arm64'."""
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        return "x86_64"
    if machine in ("aarch64", "arm64"):
        return "arm64"
    return machine or "unknown"


def detect_display_server(os_name: str | None = None) -> str:
    """Detect active display server ('wayland', 'x11', 'quartz', 'win32', or 'headless')."""
    current_os = os_name or detect_os()
    if current_os == "darwin":
        return "quartz"
    if current_os == "windows":
        return "win32"

    session_type = os.environ.get("XDG_SESSION_TYPE", "").lower()
    if os.environ.get("WAYLAND_DISPLAY") or session_type == "wayland":
        return "wayland"
    if os.environ.get("DISPLAY") or session_type == "x11":
        return "x11"
    return "headless"


def detect_nvidia_gpu(os_name: str | None = None) -> bool:
    """Detect NVIDIA GPU presence (primarily for Linux Wayland WebKitGTK guard)."""
    current_os = os_name or detect_os()
    if current_os == "linux":
        if Path("/proc/driver/nvidia").exists():
            return True

    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        try:
            proc = subprocess.run(
                [nvidia_smi, "-L"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return True
        except (OSError, subprocess.SubprocessError):
            pass

    if current_os == "linux":
        lspci = shutil.which("lspci")
        if lspci:
            try:
                proc = subprocess.run(
                    [lspci],
                    capture_output=True,
                    text=True,
                    timeout=2,
                    check=False,
                )
                if proc.returncode == 0 and "nvidia" in proc.stdout.lower():
                    return True
            except (OSError, subprocess.SubprocessError):
                pass

    return False


def _probe_binary_version(binary_path: str | Path, args: tuple[str, ...] = ("--version",)) -> str | None:
    try:
        proc = subprocess.run(
            [str(binary_path), *args],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        output = (proc.stdout or proc.stderr or "").strip()
        if proc.returncode == 0 and output:
            return output.splitlines()[0].strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def check_tool(name: str) -> dict[str, Any]:
    """Check whether a CLI binary exists on PATH and probe its version."""
    path = shutil.which(name)
    if not path:
        return {"available": False, "path": None, "version": None}
    return {
        "available": True,
        "path": path,
        "version": _probe_binary_version(path),
    }


def check_desk_runtime(home: Path | str | None = None) -> dict[str, Any]:
    """Check desk-runtime binary existence, executable bit, and version."""
    expected = get_runtime_binary_path(home)
    resolved = resolve_runtime_binary(home)
    if resolved is None:
        return {
            "available": False,
            "path": str(expected),
            "resolved_path": None,
            "executable": False,
            "version": None,
        }

    is_exec = os.access(resolved, os.X_OK)
    version = _probe_binary_version(resolved) if is_exec else None
    return {
        "available": is_exec,
        "path": str(expected),
        "resolved_path": str(resolved),
        "executable": is_exec,
        "version": version,
    }


def check_keyring() -> dict[str, Any]:
    """Check active keyring backend safely."""
    try:
        backend = keyring.get_keyring()
        backend_name = f"{type(backend).__module__}.{type(backend).__qualname__}"
        is_fail = "fail" in type(backend).__name__.lower() or "null" in type(backend).__name__.lower()
        return {
            "available": not is_fail,
            "backend": backend_name,
        }
    except Exception as exc:  # pragma: no cover - defensive on exotic systems
        return {
            "available": False,
            "backend": None,
            "error": str(exc),
        }


def run_doctor(home: Path | str | None = None) -> dict[str, Any]:
    """Run full environment diagnostics and return structured status dict."""
    resolved_home = get_home(home)
    os_name = detect_os()
    arch = detect_arch()
    display_server = detect_display_server(os_name)
    nvidia_gpu = detect_nvidia_gpu(os_name)
    needs_dmabuf_workaround = (
        os_name == "linux" and display_server == "wayland" and nvidia_gpu
    )

    desk_runtime = check_desk_runtime(resolved_home)
    uv_info = check_tool("uv")
    cargo_info = check_tool("cargo")
    rustc_info = check_tool("rustc")
    keyring_info = check_keyring()

    try:
        installed_apps = list_apps(resolved_home)
        installed_count = len(installed_apps)
    except Exception:
        installed_count = 0

    runtime_ready = bool(desk_runtime.get("available"))
    ok = runtime_ready or bool(uv_info.get("available"))

    return {
        "ok": ok,
        "runtime_ready": runtime_ready,
        "home": str(resolved_home),
        "os": os_name,
        "arch": arch,
        "python": platform.python_version(),
        "display_server": display_server,
        "nvidia_gpu": nvidia_gpu,
        "webkit_dmabuf_disable": needs_dmabuf_workaround,
        "desk_runtime": desk_runtime,
        "uv": uv_info,
        "cargo": cargo_info,
        "rustc": rustc_info,
        "keyring": keyring_info,
        "installed_apps": installed_count,
    }
