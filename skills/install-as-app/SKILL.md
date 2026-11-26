---
name: install-as-app
description: Build, validate, and install cross-platform native desktop mini-apps (Ubuntu/Linux, macOS, Windows) via desk-apps CLI and Tauri v2 desk-runtime.
---

# Install As App (`desk-apps`)

Build and register native cross-platform desktop mini-apps (Linux `.desktop`, macOS `.app`, Windows `.lnk`/Start Menu) using the `desk-apps` toolchain and `desk-runtime` (Tauri v2).

## Hard Rules

1. **NEVER manually write OS integration or Python GUI wrappers.**
   Do NOT create `.desktop`, `.plist`, `.lnk`, Windows Registry entries, `pywebview`, `pystray`, `tkinter`, or custom desktop launchers. ALWAYS delegate OS registration, icon generation, and runtime wiring to `desk-app install`.
2. **Mandatory Preflight (`desk-app doctor --json`).**
   Before designing or installing any app, run:
   ```bash
   desk-app doctor --json
   ```
   If `desk-app` is missing or not on `PATH`, run:
   ```bash
   python3 scripts/ensure_cli.py
   ```
   and follow its `install_commands` output before proceeding.
3. **3-Tier Auto-Selection:**
   - **Tier 1 (`instant`, default):** Static HTML/CSS/JS in `ui/` using `localStorage` / `IndexedDB` and optional `window.DeskApp.ai.chat()`. Fastest startup, minimal footprint.
   - **Tier 2 (`sidecar`):** Use ONLY when the app needs SQLite, local filesystem processing, scraping, Python packages, or a background worker. Requires `backend/main.py` (+ `backend/pyproject.toml`), spawned via `uv`.
   - **Tier 3 (`standalone`):** Use ONLY when the user explicitly requests distributable OS installers (`.deb` / `.dmg` / `.msi`), custom Rust Tauri plugins, or `<40 MB` RAM footprint. If `cargo` is unavailable, automatically fall back to Tier 2 (`sidecar`) and inform the user.
4. **Strict Security & Consent Gate:**
   - Default to `permission_level: "L0"` whenever possible.
   - Before installing any **`L1`** or **`L2`** app, explicitly present the requested `permission_level` and every enabled `permissions` flag (`tray`, `notifications`, `always_on_top`, `clipboard`, `fs_sandbox`, `global_shortcut`, `fs_full`, `shell`, `shell_allowlist`, `autostart`) to the user and wait for explicit confirmation before passing `--approve`.
   - **NEVER hardcode API keys** in `ui/` or `backend/`. Always route LLM calls through `window.DeskApp.ai.chat()` (Local AI Bridge on `127.0.0.1:47821`).
5. **Mandatory Validation Loop:**
   Before installing, run:
   ```bash
   desk-app validate <app-dir> --json
   ```
   Fix every reported error until `"valid": true`, then install:
   ```bash
   desk-app install <app-dir> --json
   ```
   (Add `--approve` for `L1`/`L2` apps only after user consent.)

## Minimal App Directory Layout

```text
my-app/
├── manifest.json          # Required (validated against references/manifest.schema.json)
├── icon.svg               # Recommended crisp vector icon
├── ui/
│   └── index.html         # Required entrypoint served on deskapp://localhost
└── backend/               # Tier 2 (sidecar) only
    ├── pyproject.toml
    └── main.py            # FastAPI/uvicorn listening on --port & --data-dir
```

## Progressive Disclosure References

- **Manifest Contract & Validation Rules:** Read [references/manifest.schema.json](references/manifest.schema.json)
- **`window.DeskApp` JS SDK & Permission Matrix:** Read [references/sdk-reference.md](references/sdk-reference.md)
- **Toolchain Preflight Script:** Run [scripts/ensure_cli.py](scripts/ensure_cli.py)
