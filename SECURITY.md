# Security Policy

`desk-apps` executes AI-generated and community desktop apps locally on user workstations. Its security model is designed around **explicit capability declarations**, **deterministic code integrity verification**, **strict `app/` vs `data/` isolation**, and **zero-leak credential handling**.

---

## Threat Model

1. **Over-privileged AI-generated apps:** An agent or template might request shell execution or unrestricted filesystem access for a simple widget.
2. **Post-install code tampering:** A file inside `~/.desk-apps/apps/<id>/app/` is modified externally or after an unreviewed update.
3. **WebView path traversal / XSS exfiltration:** Malicious `..` paths or browser-side scripts attempting to read arbitrary host files or API keys.
4. **Local AI Bridge exposure:** Other machines on the LAN or unapproved scripts probing the AI proxy or extracting BYOK API keys.

---

## Capability Matrix (`L0` / `L1` / `L2`)

Every app declares a `permission_level` and explicit `permissions` flags in `manifest.json`. Both `desk-app validate` (Python CLI) and `desk-runtime` (Rust IPC layer) enforce this matrix. Requesting a capability above the declared `permission_level` fails validation immediately.

| Capability | `manifest.json` Key | `L0` (Minimal) | `L1` (Standard) | `L2` (Elevated) | Enforcement Boundary |
| :--- | :--- | :---: | :---: | :---: | :--- |
| Local AI chat proxy | `permissions.ai` | Allowed | Allowed | Allowed | Routed through Rust IPC / Local AI Bridge (`127.0.0.1:47821`); keys never enter WebView |
| System tray icon & tooltip | `permissions.tray` | Denied | Allowed | Allowed | Gated in `desk_os_tray_update` |
| Native OS notifications | `permissions.notifications` | Denied | Allowed | Allowed | Gated in `desk_os_notify` |
| Always-on-top window pin | `permissions.always_on_top` | Denied | Allowed | Allowed | Gated in `desk_window_set_always_on_top` |
| Clipboard read / write | `permissions.clipboard` | Denied | Allowed | Allowed | Gated in `desk_clipboard_read` / `desk_clipboard_write` |
| Sandboxed app storage | `permissions.fs_sandbox` | Denied | Allowed | Allowed | Strictly confined to `~/.desk-apps/apps/<id>/data/files/` |
| Global hotkey registration | `permissions.global_shortcut` | Denied | Allowed | Allowed | Validated against `manifest.permissions.global_shortcut` |
| Full user filesystem access | `permissions.fs_full` | Denied | Denied | Allowed | Requires explicit `L2` approval + Hash Guard |
| Subprocess / shell execution | `permissions.shell` + `shell_allowlist` | Denied | Denied | Allowed | Restricted to `shell_allowlist` binaries when specified |
| OS login autostart | `permissions.autostart` | Denied | Denied | Allowed | Managed via `desk-app autostart` |

---

## Deterministic SHA-256 Hash Guard

`desk-app` (Python) and `desk-runtime` (Rust) compute an identical deterministic SHA-256 digest over `<app-dir>` (`~/.desk-apps/apps/<id>/app/`):

1. Walk `<app-dir>` recursively.
2. Skip any file or directory whose basename starts with `.`, equals `__pycache__`, `node_modules`, or `target`, or ends with `.pyc` / `.pyo`.
3. Collect remaining regular files with POSIX relative paths (`/` separators, UTF-8).
4. Sort paths lexicographically in ascending UTF-8 byte order.
5. Stream into SHA-256 per file: `rel_path_utf8` + `0x00` + `raw_bytes` + `0x0A`.
6. Format as a 64-character lowercase hex digest.

### Enforcement & Tamper Recovery

- **`L0` apps:** Hash is recorded in `~/.desk-apps/registry.json` (`source_hash`) for integrity tracking without blocking startup.
- **`L1` / `L2` apps:**
  - During `desk-app install`, `approved_hash` is set to `source_hash` only when `--approve` (or interactive confirmation) is given; otherwise it remains `null`.
  - On every launch (`desk-app run <id>` and directly inside `desk-runtime`), the runtime recomputes the live SHA-256 hash of `app/`.
  - If `current_hash != approved_hash`, `desk-runtime` blocks execution before loading the WebView or spawning any Tier 2 sidecar and displays a **native OS confirmation dialog** showing the app name, `permission_level`, active permissions, and truncated hash (`current_hash[:12]`).
  - **Cancel:** `desk-runtime` exits immediately with **exit code `2`**.
  - **Approve:** `approved_hash` is updated in `~/.desk-apps/registry.json` and launch proceeds.
- **Recovering from unexpected changes:** Inspect the diff inside `~/.desk-apps/apps/<id>/app/` or re-run `desk-app validate` / `desk-app remove <id>` before re-approving. Persistent user state in `data/` is untouched during updates or removals with `--keep-data`.

---

## Local AI Bridge & OS Keyring Isolation

- **Loopback-only binding:** The Local AI Bridge binds exclusively to `127.0.0.1:47821` (never `0.0.0.0`), starts lazily when needed, and shuts down automatically after the idle timeout (default `900s`).
- **OS Keyring storage:** Provider API keys (`gemini`, `openrouter`, `openai`, `anthropic`) configured via `desk-app config set-key <provider>` are stored exclusively in the native OS credential store:
  - **Ubuntu / Linux:** GNOME Keyring / Secret Service (`org.freedesktop.secrets`)
  - **macOS:** macOS Keychain
  - **Windows:** Windows Credential Manager
- **Zero WebView secret exposure:** Frontend code calls `window.DeskApp.ai.chat(...)`, which invokes Rust IPC (`desk_ai_chat`) -> Local AI Bridge. API keys are never written to `manifest.json`, `registry.json`, `localStorage`, or HTML/JS bundles.
- **Offline mode:** Configuring `ollama` routes requests locally with zero external cloud calls.

---

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities.

1. Use **GitHub Private Vulnerability Reporting** (`Security` -> `Advisories` -> `Report a vulnerability`) on `baronantonov/desk-apps`, or email **baronantonov@gmail.com** with `[SECURITY] desk-apps` in the subject line.
2. Include reproduction steps, affected component (`desk-runtime`, `desk-app` CLI, `deskapp://` protocol, or AI Bridge), and OS/architecture.
3. We aim to acknowledge reports within 48 hours and coordinate a fix before public disclosure.
