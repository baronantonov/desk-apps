"""OS platform driver factory."""

from __future__ import annotations

from desk_apps.doctor import detect_os
from desk_apps.platforms.base import PlatformDriver
from desk_apps.platforms.linux import LinuxPlatformDriver
from desk_apps.platforms.macos import MacOSPlatformDriver
from desk_apps.platforms.windows import WindowsPlatformDriver


def get_platform_driver(os_name: str | None = None) -> PlatformDriver:
    """Return the PlatformDriver implementation for the target OS."""
    target = (os_name or detect_os()).lower()
    if target == "linux":
        return LinuxPlatformDriver()
    if target == "darwin":
        return MacOSPlatformDriver()
    if target == "windows":
        return WindowsPlatformDriver()
    raise ValueError(f"Unsupported OS platform: {target!r}")
