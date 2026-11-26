# Platform Drivers & OS Integration

`desk-apps` installs first-class native desktop entries with **zero `sudo` required** across Ubuntu/Linux, macOS, and Windows.

---

## 1. Ubuntu / Linux

### Application Entry (`.desktop`)
Installed to `~/.local/share/applications/desk-app-<id>.desktop` with an icon in `~/.local/share/icons/hicolor/256x256/apps/desk-app-<id>.png` (and refreshed via `update-desktop-database` when available).

Key fields written by the Linux driver:
- `Exec=desk-app run <id>` (or direct `desk-runtime` invocation with `--app` / `--data`)
- `StartupWMClass=<app-id-or-runtime-class>` so GNOME Shell / Wayland / X11 docks group windows cleanly with the app's own icon instead of showing a generic gear icon
- `Terminal=false`, `Type=Application`

### NVIDIA + Wayland WebKitGTK Mitigation
On Linux systems using proprietary NVIDIA drivers under Wayland, WebKitGTK 2.42+ can exhibit blank screens or DMA-BUF GBM errors (`Failed to create GBM buffer`). When launching `desk-runtime` on Linux, `desk-app` sets:
```bash
WEBKIT_DISABLE_DMABUF_RENDERER=1
```
when Wayland/NVIDIA conditions are detected so WebViews render reliably out of the box.

### Autostart (`L2`)
`desk-app autostart <id> --enable` writes a standard XDG autostart file to:
```text
~/.config/autostart/desk-app-<id>.desktop
```

---

## 2. macOS

### Native Bundle (`.app`)
Installed under `~/Applications/<App Name>.app`:
```text
~/Applications/<App Name>.app/
└── Contents/
    ├── Info.plist
    ├── MacOS/
    │   └── <app-id>            # Launcher wrapper invoking desk-runtime
    └── Resources/
        └── icon.icns           # Generated multi-size ICNS icon
```

### `Info.plist` & Tray-Only Mode
- Standard keys: `CFBundleIdentifier` (`com.deskapps.<id>`), `CFBundleName`, `CFBundleExecutable`, `CFBundleIconFile`, `CFBundleVersion`, `NSHighResolutionCapable`.
- When `manifest.window.tray_only` is `true`, `LSUIElement` is set to `<true/>` so the app runs cleanly as a menu-bar utility without cluttering the Dock.

### Ad-Hoc Code Signing
To prevent Gatekeeper / macOS quarantine errors on locally generated bundles, the macOS driver runs:
```bash
codesign --force --deep --sign - ~/Applications/<App Name>.app
```

### Autostart (`L2`)
`desk-app autostart <id> --enable` writes a user LaunchAgent plist to:
```text
~/Library/LaunchAgents/com.deskapps.<id>.plist
```
and loads/unloads it via `launchctl`.

---

## 3. Windows

### Start Menu & Desktop Shortcuts (`.lnk`)
Created via PowerShell `WScript.Shell` (no admin privileges required) in:
- Start Menu: `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Desk Apps\<App Name>.lnk`
- Optional Desktop shortcut when requested, using the generated multi-resolution `icons/icon.ico`.

### `AppUserModelID`
Each app registers a deterministic `AppUserModelID` (`DeskApps.<app-id>`) so Windows 10/11 taskbar grouping and native toast notifications (`DeskApp.os.notify`) display the app's own name and icon.

### Autostart (`L2`)
`desk-app autostart <id> --enable` writes a `REG_SZ` entry under the current user's Run key (no elevation needed):
```text
HKCU\Software\Microsoft\Windows\CurrentVersion\Run\DeskApps_<app-id>
```
`--disable` deletes that value cleanly.
