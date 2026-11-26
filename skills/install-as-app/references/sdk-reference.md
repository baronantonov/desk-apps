# `window.DeskApp` SDK Reference

`desk-runtime` automatically injects `window.DeskApp` into every WebView window and also serves it at `/__desk__/desk-app.js`. Every IPC call is permission-gated in Rust against the app's `manifest.json`.

## Permission Level Matrix

| Level | Allowed Permissions | Hash Guard Behavior |
| --- | --- | --- |
| **L0** (Default) | `ai` (plus basic window title/show/hide/minimize) | Hash recorded for integrity; no blocking prompt |
| **L1** (Elevated) | L0 + `tray`, `notifications`, `always_on_top`, `clipboard`, `fs_sandbox`, `global_shortcut` | Native OS approval prompt on install or file change |
| **L2** (Privileged) | L1 + `fs_full`, `shell`, `shell_allowlist`, `autostart` | Native OS approval prompt on install or file change |

## API Methods

### App Lifecycle & Info
- `DeskApp.hasTauri() -> boolean` *(L0+)*
  Returns `true` when running inside the `desk-runtime` Tauri WebView, `false` in standalone browser preview.
- `DeskApp.info(forceRefresh?: boolean) -> Promise<AppInfo>` *(L0+)*
  Returns `{ id, name, version, description, tier, permission_level, permissions, sidecar_url, bridge_url, data_dir, standalone }`.
- `DeskApp.ready() -> Promise<AppInfo>` *(L0+)*
  Waits for `DOMContentLoaded` (if still loading) and resolves with `DeskApp.info()`.

### Sidecar (`tier: "sidecar"`)
- `DeskApp.sidecar.url() -> Promise<string>` *(Tier 2 sidecar)*
  Returns the active sidecar base URL (`http://127.0.0.1:<sidecar_port>`); rejects if no sidecar is active.
- `DeskApp.sidecar.fetch(path?: string, init?: RequestInit) -> Promise<Response>` *(Tier 2 sidecar)*
  Calls the app's local FastAPI sidecar (`<sidecar_url><path>`).

### Local AI Bridge (`permissions.ai: true`)
- `DeskApp.ai.chat(messages, options?) -> Promise<{ content, model, provider, raw? }>` *(L0+)*
  - `messages`: `Array<{ role: "user" | "assistant" | "system", content: string }>`
  - `options?`: `{ provider?, model?, temperature?, max_tokens?, system?, bridgeUrl? }`
  Proxies through `desk_ai_chat` to the Local AI Bridge (`127.0.0.1:47821`) inside Tauri, or fetches `<bridge_url>/v1/chat` in browser preview. Never store API keys in the app.

### Window Controls
- `DeskApp.window.setTitle(title: string) -> Promise<void>` *(L0+)*
- `DeskApp.window.show() -> Promise<void>` *(L0+)*
- `DeskApp.window.hide() -> Promise<void>` *(L0+)*
- `DeskApp.window.minimize() -> Promise<void>` *(L0+)*
- `DeskApp.window.setAlwaysOnTop(enabled: boolean) -> Promise<void>` *(requires `permissions.always_on_top: true`, L1+)*

### OS Notifications, Tray & Clipboard
- `DeskApp.os.notify(title: string, body?: string) -> Promise<void>` *(requires `permissions.notifications: true`, L1+)*
- `DeskApp.os.tray({ tooltip?: string, title?: string }) -> Promise<void>` *(requires `permissions.tray: true`, L1+)*
- `DeskApp.os.clipboard.read() -> Promise<string>` *(requires `permissions.clipboard: true`, L1+)*
- `DeskApp.os.clipboard.write(text: string) -> Promise<void>` *(requires `permissions.clipboard: true`, L1+)*

### Filesystem (`permissions.fs_sandbox: true` L1+ or `permissions.fs_full: true` L2)
- `DeskApp.fs.read(path: string) -> Promise<string>`
- `DeskApp.fs.write(path: string, content: string) -> Promise<void>`
- `DeskApp.fs.list(path?: string) -> Promise<Array<{ name, is_dir, size }>>`

### Shell (`permissions.shell: true`, L2)
- `DeskApp.shell.run(command: string, args?: string[], options?: object) -> Promise<{ code, stdout, stderr }>`
  Respects `permissions.shell_allowlist` when non-empty.
