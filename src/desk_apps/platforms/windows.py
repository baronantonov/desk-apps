"""Windows Start Menu shortcut (.lnk) and Registry Run autostart driver."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from desk_apps.platforms.base import PlatformDriver

_PS_APPID_HELPER = r"""
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;

public class DeskAppsShortcutHelper {
    [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IPropertyStore {
        int GetCount(out uint cProps);
        int GetAt(uint iProp, out PROPERTYKEY pkey);
        int GetValue(ref PROPERTYKEY key, out PROPVARIANT pv);
        int SetValue(ref PROPERTYKEY key, ref PROPVARIANT pv);
        int Commit();
    }

    [ComImport, Guid("0000010b-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IPersistFile {
        int GetClassID(out Guid pClassID);
        int IsDirty();
        int Load([MarshalAs(UnmanagedType.LPWStr)] string pszFileName, uint dwMode);
        int Save([MarshalAs(UnmanagedType.LPWStr)] string pszFileName, bool fRemember);
        int SaveCompleted([MarshalAs(UnmanagedType.LPWStr)] string pszFileName);
        int GetCurFile([MarshalAs(UnmanagedType.LPWStr)] out string ppszFileName);
    }

    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    struct PROPERTYKEY {
        public Guid fmtid;
        public uint pid;
    }

    [StructLayout(LayoutKind.Explicit)]
    struct PROPVARIANT {
        [FieldOffset(0)] public ushort vt;
        [FieldOffset(8)] public IntPtr pwszVal;
    }

    [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
    class CShellLink {}

    public static void SetAppUserModelId(string lnkPath, string appId) {
        var link = new CShellLink();
        var persist = (IPersistFile)link;
        persist.Load(lnkPath, 2);
        var store = (IPropertyStore)link;
        var key = new PROPERTYKEY { fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), pid = 5 };
        var pv = new PROPVARIANT { vt = 31, pwszVal = Marshal.StringToCoTaskMemUni(appId) };
        try {
            store.SetValue(ref key, ref pv);
            store.Commit();
            persist.Save(lnkPath, true);
        } finally {
            Marshal.FreeCoTaskMem(pv.pwszVal);
        }
    }
}
"@
"""


def _safe_shortcut_name(name: str, fallback: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]+', "-", name).strip()
    return cleaned or fallback


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


class WindowsPlatformDriver(PlatformDriver):
    """Creates Start Menu shortcuts with AppUserModelID via built-in PowerShell."""

    def __init__(self, appdata_dir: Path | None = None) -> None:
        if appdata_dir is not None:
            self.appdata = appdata_dir
        else:
            env_appdata = os.environ.get("APPDATA")
            self.appdata = Path(env_appdata) if env_appdata else (Path.home() / "AppData" / "Roaming")

    @property
    def start_menu_dir(self) -> Path:
        return self.appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Desk Apps"

    def _shortcut_path(self, record: dict[str, Any]) -> Path:
        safe_name = _safe_shortcut_name(record.get("name", record["id"]), record["id"])
        return self.start_menu_dir / f"{safe_name}.lnk"

    def _run_powershell(self, script: str) -> None:
        if sys.platform != "win32":
            return
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )

    def _create_shortcut(
        self,
        lnk_path: Path,
        record: dict[str, Any],
        runtime_bin: Path,
        registry_path: Path,
    ) -> None:
        lnk_path.parent.mkdir(parents=True, exist_ok=True)
        args = (
            f'--app "{record["app_dir"]}" '
            f'--data "{record["data_dir"]}" '
            f'--registry "{registry_path}"'
        )
        ico_path = Path(record["icon_dir"]) / "icon.ico"
        app_user_model_id = f'dev.deskapps.{record["id"]}'

        script = (
            "$ws = New-Object -ComObject WScript.Shell\n"
            f"$s = $ws.CreateShortcut({_ps_quote(str(lnk_path))})\n"
            f"$s.TargetPath = {_ps_quote(str(runtime_bin))}\n"
            f"$s.Arguments = {_ps_quote(args)}\n"
            f"$s.WorkingDirectory = {_ps_quote(str(record['app_dir']))}\n"
            "$s.WindowStyle = 7\n"
            f"$s.IconLocation = {_ps_quote(str(ico_path))}\n"
            "$s.Save()\n"
            + _PS_APPID_HELPER
            + f"[DeskAppsShortcutHelper]::SetAppUserModelId({_ps_quote(str(lnk_path))}, {_ps_quote(app_user_model_id)})\n"
        )
        self._run_powershell(script)

    def register_app(
        self,
        record: dict[str, Any],
        runtime_bin: Path,
        registry_path: Path,
        place_desktop_shortcut: bool = False,
    ) -> list[str]:
        lnk_path = self._shortcut_path(record)
        self._create_shortcut(lnk_path, record, runtime_bin, registry_path)
        artifacts = [str(lnk_path)]

        if place_desktop_shortcut:
            desktop_dir = Path.home() / "Desktop"
            if desktop_dir.is_dir():
                desk_lnk = desktop_dir / lnk_path.name
                self._create_shortcut(desk_lnk, record, runtime_bin, registry_path)
                artifacts.append(str(desk_lnk))

        return artifacts

    def unregister_app(self, record: dict[str, Any]) -> list[str]:
        removed: list[str] = []
        for artifact in record.get("platform_artifacts", []):
            p = Path(artifact)
            if p.is_file():
                p.unlink(missing_ok=True)
                removed.append(str(p))

        lnk_path = self._shortcut_path(record)
        if lnk_path.is_file():
            lnk_path.unlink(missing_ok=True)
            removed.append(str(lnk_path))

        self._set_run_registry(record["id"], command=None)
        return removed

    def _set_run_registry(self, app_id: str, command: str | None) -> None:
        if sys.platform != "win32":
            return
        reg_key = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run"
        value_name = f"DeskApps_{app_id}"
        if command is None:
            subprocess.run(
                ["reg", "delete", reg_key, "/v", value_name, "/f"],
                capture_output=True,
                timeout=5,
                check=False,
            )
        else:
            subprocess.run(
                ["reg", "add", reg_key, "/v", value_name, "/t", "REG_SZ", "/d", command, "/f"],
                capture_output=True,
                timeout=5,
                check=True,
            )

    def set_autostart(
        self,
        record: dict[str, Any],
        runtime_bin: Path,
        registry_path: Path,
        enabled: bool,
    ) -> list[str]:
        app_id = record["id"]
        if not enabled:
            self._set_run_registry(app_id, command=None)
            return []

        cmd = (
            f'"{runtime_bin}" --app "{record["app_dir"]}" '
            f'--data "{record["data_dir"]}" --registry "{registry_path}"'
        )
        self._set_run_registry(app_id, command=cmd)
        return [rf"HKCU\Software\Microsoft\Windows\CurrentVersion\Run\DeskApps_{app_id}"]
