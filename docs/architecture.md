# Architecture Deep Dive

`desk-apps` separates **lifecycle management** from **native execution** using a two-layer zero-conflict architecture:

1. **Control Plane (`desk-app` CLI in Python + `uv`):** Handles validation, 3-Tier routing, SHA-256 Hash Guard approval state, icon conversion, native OS shortcuts, Keyring secrets, and the lazy Local AI Bridge.
2. **Execution Plane (`desk-runtime` in Rust / Tauri v2):** A single ~7 MB prebuilt native runner binary stored at `~/.desk-apps/bin/desk-runtime` (or `.exe` on Windows). It renders UI, enforces IPC capability gates, verifies Hash Guard integrity at launch time, and supervises Tier 2 Python sidecars.

This avoids compiling a 200+ MB Rust project for every AI-generated utility while keeping real native OS windows, trays, hotkeys, and zero-browser-chrome UX.

---

## 1. Directory Layout (`DESK_APPS_HOME`)

By default, `DESK_APPS_HOME` resolves to `~/.desk-apps` (overridable via the `DESK_APPS_HOME` environment variable):

```text
~/.desk-apps/
├── bin/
│   └── desk-runtime(.exe)          # Prebuilt Tauri v2 universal native runner (~7 MB)
├── registry.json                   # Installed apps index + Hash Guard state
├── bridge.json                     # Active Local AI Bridge metadata (pid, port, started_at)
├── logs/
│   └── <app-id>.log                # Per-app runtime & sidecar logs
└── apps/
    └── <app-id>/
        ├── app/                    # Immutable/hashed application bundle
        │   ├── manifest.json
        │   ├── icon.svg
        │   ├── icon.png
        │   ├── ui/
        │   │   └── index.html
        │   └── backend/            # Optional Tier 2 Python sidecar
        │       └── main.py
        ├── data/                   # Persistent user state (NEVER wiped on updates)
        │   ├── webview/            # Isolated WebView storage (localStorage, IndexedDB)
        │   └── files/              # L1 fs_sandbox root
        └── icons/                  # Generated OS icons (icon.png, icon.ico, icon.icns)
```

### `app/` vs. `data/` Separation

- **`app/` is the code boundary:** Only files under `app/` are hashed by the deterministic SHA-256 Hash Guard. Updating UI/backend code replaces `app/` and updates `source_hash` in `registry.json`.
- **`data/` is the persistence boundary:** WebView storage (`data/webview/`) and sandboxed user files (`data/files/`) live strictly outside `app/`. Tier upgrades (`desk-app upgrade-tier`) and `--keep-data` removals leave `data/` intact.

---

## 2. Custom `deskapp://` URI Scheme & SDK Injection

`desk-runtime` registers a custom Tauri URI scheme (`deskapp://`) instead of binding an open HTTP port for static frontend assets:

- **Canonical Path Containment:** Requests to `deskapp://localhost/<path>` are resolved against the canonicalized `<app-dir>/ui/` root. Any traversal attempt (`..`, symlink escape, or path outside `ui/`) is rejected before reading from disk.
- **Zero-Config SDK Availability:**
  1. `desk-runtime` injects `templates/sdk/desk-app.js` automatically via `WebviewWindowBuilder::initialization_script(...)` so `window.DeskApp` exists before any inline or external script executes.
  2. It also serves `/__desk__/desk-app.js` over `deskapp://` for explicit `<script src="/__desk__/desk-app.js"></script>` references or Vite/bundler workflows.

---

## 3. 3-Tier Auto-Router

When `desk-app install <dir>` runs with `--tier auto` (the default), the router inspects `manifest.json` and the bundle structure:

1. **Tier 1 (`instant`):** Pure frontend apps (`ui/` without `backend/main.py` and without custom Rust plugins). Served directly from `deskapp://` with `< 150 ms` startup.
2. **Tier 2 (`sidecar`):** Triggered when `backend/main.py` exists or `manifest.tier == "sidecar"`. Runs a local Python process managed by `uv` alongside `desk-runtime`.
3. **Tier 3 (`standalone`):** Triggered when `manifest.standalone` specifies `custom_rust_plugins`, `bundle_targets`, or `max_ram_mb` (or `--tier standalone`).
   - **Automatic Fallback:** If `cargo` / Rust tooling is unavailable on the host machine, the router automatically falls back to **Tier 2 (`sidecar`)** (or Tier 1 if no backend exists) and records both `tier` and `requested_tier` in `registry.json`.

---

## 4. Tier 2 Sidecar Lifecycle

When `desk-runtime` launches a Tier 2 app:

1. **Ephemeral Port Allocation:** Rust binds a free TCP port on `127.0.0.1` (loopback only).
2. **Process Spawn:** `desk-runtime` spawns:
   ```text
   uv run --directory <app-dir>/backend python main.py --port <port> --data-dir <data-dir>
   ```
   with injected environment variables:
   - `DESK_APP_PORT`
   - `DESK_APP_DATA_DIR`
   - `DESK_APP_ID`
   - `DESK_APPS_HOME`
   - `DESK_APPS_BRIDGE_URL`
3. **Health Gate:** `desk-runtime` polls `http://127.0.0.1:<port><health_path>` (default `/health`) up to `startup_timeout_ms` (default `8000 ms`).
4. **Exposure to UI:** Once healthy, `desk_get_app_info` returns `sidecar_url: "http://127.0.0.1:<port>"`, accessible via `window.DeskApp.sidecar.fetch(...)`.
5. **Clean Teardown:** On `RunEvent::Exit` / `ExitRequested`, `desk-runtime` terminates the child sidecar process so no orphan Python processes remain.

---

## 5. Lazy Local AI Bridge (`127.0.0.1:47821`)

Instead of bundling SDKs and API keys into every app:

- **On-Demand Activation:** `desk-app run <id>` checks `manifest.permissions.ai`. If `true` (and `--no-bridge` is not set), it ensures the Local AI Bridge FastAPI daemon is listening on `127.0.0.1:47821`, recording PID/port metadata in `~/.desk-apps/bridge.json`.
- **Idle Auto-Shutdown:** The bridge automatically exits after `--idle-timeout` seconds of inactivity (default `900s` / 15 minutes).
- **Provider Routing:** Supports BYOK cloud providers (`gemini`, `openrouter`, `openai`, `anthropic` with keys read from OS Keyring) and local **Ollama** endpoints.
- **Rust IPC Boundary:** Inside `desk-runtime`, `window.DeskApp.ai.chat(...)` invokes the Rust command `desk_ai_chat`, which verifies `permissions.ai` in `manifest.json` and forwards the request to `--bridge-url`.
