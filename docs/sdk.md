# `window.DeskApp` JavaScript SDK Reference

`desk-runtime` automatically injects `templates/sdk/desk-app.js` into every app WebView via `initialization_script` and also serves it at `/__desk__/desk-app.js`. Every native API call is strictly permission-gated in Rust against `manifest.json`.

---

## Initialization & Metadata

### `DeskApp.version`
String constant (`"1.0.0"`).

### `DeskApp.hasTauri(): boolean`
Returns `true` when running inside `desk-runtime` (Tauri v2 IPC available), or `false` during standalone browser preview.

### `DeskApp.ready(): Promise<AppInfo>`
Waits for `DOMContentLoaded` (if still loading) and resolves with `DeskApp.info()`.

### `DeskApp.info(forceRefresh = false): Promise<AppInfo>`
Invokes `desk_get_app_info` and caches metadata for the session:
```json
{
  "id": "pomodoro-timer",
  "name": "Pomodoro Timer",
  "version": "0.1.0",
  "description": "Floating focus timer",
  "tier": "instant",
  "permission_level": "L1",
  "permissions": { "notifications": true, "always_on_top": true },
  "sidecar_url": null,
  "bridge_url": "http://127.0.0.1:47821",
  "data_dir": "/home/user/.desk-apps/apps/pomodoro-timer/data",
  "standalone": false
}
```

---

## AI Chat (`permissions.ai`, `L0+`)

### `DeskApp.ai.chat(messages, options?)`
Routes chat completions through `desk_ai_chat` -> Local AI Bridge (`127.0.0.1:47821`) using OS Keyring credentials or local Ollama.

- `messages`: Array of `{ role: "system" | "user" | "assistant", content: string }`.
- `options` (optional): `{ provider?, model?, temperature?, max_tokens?, system?, bridgeUrl? }`.

---

## Window Controls

| Method | Required Permission | Description |
| :--- | :--- | :--- |
| `DeskApp.window.setAlwaysOnTop(enabled)` | `permissions.always_on_top` (`L1+`) | Pin/unpin window above other windows |
| `DeskApp.window.setTitle(title)` | `L0+` | Update native OS window title |
| `DeskApp.window.show()` | `L0+` | Show and focus the window |
| `DeskApp.window.hide()` | `L0+` | Hide the window (useful for tray apps) |
| `DeskApp.window.minimize()` | `L0+` | Minimize window to taskbar/dock |

---

## OS Integration (`L1+`)

| Method | Required Permission | Description |
| :--- | :--- | :--- |
| `DeskApp.os.notify(title, body = "")` | `permissions.notifications` (`L1+`) | Send a native OS notification |
| `DeskApp.os.tray({ tooltip?, title? })` | `permissions.tray` (`L1+`) | Update system tray tooltip or title |
| `DeskApp.os.clipboard.read()` | `permissions.clipboard` (`L1+`) | Read plain text from system clipboard |
| `DeskApp.os.clipboard.write(text)` | `permissions.clipboard` (`L1+`) | Write plain text to system clipboard |

---

## Filesystem (`L1+` / `L2`)

| Method | Required Permission | Description |
| :--- | :--- | :--- |
| `DeskApp.fs.read(path)` | `permissions.fs_sandbox` (`L1+`) or `fs_full` (`L2`) | Read UTF-8 file contents |
| `DeskApp.fs.write(path, content)` | `permissions.fs_sandbox` (`L1+`) or `fs_full` (`L2`) | Write UTF-8 file contents |
| `DeskApp.fs.list(path = ".")` | `permissions.fs_sandbox` (`L1+`) or `fs_full` (`L2`) | List directory entries |

> With `fs_sandbox` (`L1`), all relative paths are strictly confined to `~/.desk-apps/apps/<id>/data/files/`. Full host paths require `L2` (`fs_full: true`).

---

## Shell Execution (`L2` Only)

### `DeskApp.shell.run(command, args = [], options = {})`
Requires `permission_level: "L2"` and `permissions.shell: true`. When `permissions.shell_allowlist` is non-empty, only listed binary names are permitted.

---

## Tier 2 Sidecar Helper

| Method | Description |
| :--- | :--- |
| `DeskApp.sidecar.url()` | Resolves base URL (e.g. `http://127.0.0.1:54321`) or throws if no sidecar is active |
| `DeskApp.sidecar.fetch(path = "/", init = {})` | Convenience wrapper around `window.fetch` against the app's Tier 2 sidecar |

---

## Examples by Tier

### Tier 1 (Instant): Floating Pomodoro with Notifications & AI Summary
```html
<script>
  async function startApp() {
    const info = await window.DeskApp.ready();
    await window.DeskApp.window.setAlwaysOnTop(true);

    // Notify when a focus block finishes
    await window.DeskApp.os.notify("Focus Complete", "Take a 5-minute break.");

    // Optional L0+ AI reflection via Local AI Bridge
    const reply = await window.DeskApp.ai.chat([
      { role: "user", content: "Give me a 1-sentence break stretch tip." }
    ], { provider: "ollama" });
    console.log(info.name, reply);
  }
  startApp();
</script>
```

### Tier 2 (Sidecar): Talking to a Local `uv` Python FastAPI Backend
`ui/index.html`:
```javascript
async function loadNotes() {
  await window.DeskApp.ready();
  const res = await window.DeskApp.sidecar.fetch("/notes");
  const notes = await res.json();
  return notes;
}

async function saveBackup(jsonText) {
  await window.DeskApp.fs.write("notes-backup.json", jsonText);
}
```

### Tier 3 (Standalone): Allowlisted Shell Tooling (`L2`)
`manifest.json` declares `"permission_level": "L2"`, `"shell": true`, and `"shell_allowlist": ["git"]`:
```javascript
async function getRepoStatus() {
  await window.DeskApp.ready();
  const result = await window.DeskApp.shell.run("git", ["status", "--short"]);
  return result;
}
```
