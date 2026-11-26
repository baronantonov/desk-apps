"""Abstract OS platform integration driver interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any


class PlatformDriver(ABC):
    """Base interface for OS desktop integration (shortcuts, icons, autostart)."""

    @abstractmethod
    def register_app(
        self,
        record: dict[str, Any],
        runtime_bin: Path,
        registry_path: Path,
        place_desktop_shortcut: bool = False,
    ) -> list[str]:
        """Install OS launcher shortcuts and icons; return created artifact paths."""

    @abstractmethod
    def unregister_app(self, record: dict[str, Any]) -> list[str]:
        """Remove OS launcher shortcuts, icons, and autostart entries."""

    @abstractmethod
    def set_autostart(
        self,
        record: dict[str, Any],
        runtime_bin: Path,
        registry_path: Path,
        enabled: bool,
    ) -> list[str]:
        """Enable or disable OS login autostart for the app."""
