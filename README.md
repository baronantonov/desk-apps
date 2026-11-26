<div align="center">

<img src="assets/banner.png" alt="desk-apps — Install as app for Google Antigravity" width="100%" />

<br /><br />

[![License: MIT](https://img.shields.io/badge/License-MIT-34D399.svg?style=flat-square)](LICENSE)
[![CI](https://img.shields.io/github/actions/workflow/status/baronantonov/desk-apps/ci.yml?branch=main&label=CI&style=flat-square&color=34D399)](https://github.com/baronantonov/desk-apps/actions/workflows/ci.yml)
[![Platforms](https://img.shields.io/badge/Platforms-Windows%20%7C%20macOS%20%7C%20Ubuntu-FB7185.svg?style=flat-square)](docs/platforms.md)
[![Runtime](https://img.shields.io/badge/Runtime-Tauri%20v2%20%2B%20Python%20uv-34D399.svg?style=flat-square)](docs/architecture.md)

</div>

---

**An open-source, cross-platform analogue to Anthropic's Claude "Install as app" — purpose-built for Google Antigravity, with full Linux/Ubuntu, macOS, and Windows support, BYOK & offline Ollama models, and automatic 3-tier scaling.**

Turn any AI-generated widget, local FastAPI tool, or multi-window workflow straight from a Google Antigravity prompt into a real, isolated desktop application with native shortcuts, system tray integration, persistent local storage, and zero `sudo`.

---

## Claude "Install as app" vs. `desk-apps` (Google Antigravity)

| Feature | Claude "Install as app" | `desk-apps` (Google Antigravity) |
| :--- | :--- | :--- |
| **OS Support** | macOS & Windows | **Ubuntu / Linux + macOS + Windows** (`.desktop`, `.app`, `.lnk`) |
| **AI Models** | Claude-only (vendor-locked) | **BYOK** (Gemini, OpenRouter, OpenAI, Anthropic) + **Offline Ollama** |
| **Scaling Architecture** | Single static web wrapper | **3-Tier Auto-Router** (Instant WebView, `uv` Python Sidecar, Standalone Tauri v2) |
| **Security Model** | Proprietary sandbox | **L0/L1/L2 Capabilities + SHA-256 Hash Guard + Native OS Keyring** |
| **License** | Proprietary | **MIT Open Source** |
| **Agent Compatibility** | Claude Desktop only | **Google Antigravity Native Skill (`install-as-app`) + Universal `--json` CLI** |

---

## 2-Step Quick Start

### Step 1: One-Line Install

**Ubuntu / Linux & macOS:**
```bash
curl -fsSL https://raw.githubusercontent.com/baronantonov/desk-apps/main/install.sh | bash
```

**Windows (PowerShell):**
```powershell
irm https://raw.githubusercontent.com/baronantonov/desk-apps/main/install.ps1 | iex
```

Verify your setup anytime with:
```bash
desk-app doctor
```

### Step 2: Prompt Google Antigravity

Ask Google Antigravity directly — the bundled `install-as-app` skill handles manifest generation, validation, icon rendering, and native OS registration:

> *"Build a floating Pomodoro timer with sound notifications and install it as a desktop app"*

Launch your apps from the native OS application launcher (GNOME / Spotlight / Start Menu) or open the built-in app shelf:
```bash
desk-app shelf
```

---

## Architecture Overview

<div align="center">
  <img src="assets/architecture.svg" alt="desk-apps Two-Layer Architecture" width="100%" />
</div>

`desk-apps` uses a **two-layer zero-conflict design**:

1. **`desk-app` CLI (Control Plane — Python + `uv`):** Validates `manifest.json` against `L0`/`L1`/`L2` capability rules, routes apps through the 3-Tier Auto-Router, computes deterministic SHA-256 Hash Guard digests, generates native `.desktop` / `.app` / `.lnk` shortcuts, and manages the lazy Local AI Bridge.
2. **`desk-runtime` (Execution Plane — Tauri v2, ~7 MB):** A single prebuilt native Rust binary shared by Tier 1 and Tier 2 apps. It serves `ui/` over the custom `deskapp://` protocol with canonical path-traversal protection, auto-injects `window.DeskApp`, enforces Rust-side IPC permission gates, verifies the SHA-256 Hash Guard before execution, and supervises Tier 2 Python sidecars.

Read the full deep dive in [docs/architecture.md](docs/architecture.md).

---

## 3-Tier Auto-Router

| Tier | Runtime | Best For | Launch Profile | Auto-Routing & Fallback |
| :--- | :--- | :--- | :--- | :--- |
| **Tier 1: Instant** | Shared `desk-runtime` + `deskapp://` | Widgets, timers, dashboards, AI chat tools | `< 150 ms`, zero build step | Default when no `backend/main.py` or custom Rust plugins exist |
| **Tier 2: Sidecar** | Shared `desk-runtime` + `uv` Python backend (`127.0.0.1:<port>`) | SQLite/DuckDB apps, FastAPI APIs, local automation, ML scripts | Ephemeral port + `/health` gate | Selected when `backend/main.py` exists or `tier: "sidecar"` |
| **Tier 3: Standalone** | Dedicated Tauri v2 build | Custom Rust plugins, custom bundle targets, strict RAM ceilings | Compiled native binary | **Automatic Tier 3 → Tier 2 fallback** if Rust/Cargo toolchain is missing |

Apps installed as Tier 1 can be promoted cleanly without losing data using `desk-app upgrade-tier <id> --to sidecar`.

---

## Security & SHA-256 Hash Guard

- **Strict Capability Levels (`L0` / `L1` / `L2`):**
  - `L0` (Minimal): UI + optional Local AI chat (`permissions.ai`). Cannot touch tray, notifications, clipboard, filesystem, or shell.
  - `L1` (Standard): Adds tray, native notifications, always-on-top, clipboard, global shortcuts, and sandboxed storage (`data/files/`).
  - `L2` (Elevated): Adds full filesystem (`fs_full`), allowlisted shell execution (`shell` + `shell_allowlist`), and login `autostart`.
- **Deterministic SHA-256 Hash Guard:** Both Python and Rust compute an identical SHA-256 hash of `app/`. If an `L1`/`L2` app changes on disk (`current_hash != approved_hash`), `desk-runtime` pauses before loading the WebView or spawning sidecars and pops a native OS confirmation dialog (exiting with **code `2`** if cancelled).
- **OS Keyring + Lazy Local AI Bridge (`127.0.0.1:47821`):** BYOK API keys (`gemini`, `openrouter`, `openai`, `anthropic`) live strictly inside GNOME Keyring, macOS Keychain, or Windows Credential Manager — never in JS or `localStorage`. Supports 100% offline **Ollama** models.

See [SECURITY.md](SECURITY.md) for the full threat model and verification algorithm.

---

## CLI Reference

All commands support `--json` for deterministic agent and script integration:

| Command | Purpose |
| :--- | :--- |
| `desk-app doctor [--json]` | Check `desk-runtime`, `uv`, Rust/Cargo, OS keyring, and WebView prerequisites |
| `desk-app validate <dir> [--json]` | Validate `manifest.json` schema, tier consistency, and `L0`/`L1`/`L2` rules |
| `desk-app install <dir> [--approve] [--tier auto\|instant\|sidecar\|standalone] [--autostart] [--json]` | Install app into `~/.desk-apps/apps/<id>/`, generate icons, and create OS launcher |
| `desk-app run <id> [--no-bridge] [--json]` | Verify Hash Guard, wake Local AI Bridge (if `permissions.ai`), and launch app |
| `desk-app upgrade-tier <id> --to <instant\|sidecar\|standalone> [--json]` | Upgrade or migrate an installed app's execution tier while preserving `data/` |
| `desk-app shelf [--json]` | Open the built-in Shelf Launcher GUI |
| `desk-app list [--json]` | List installed apps, tiers, permission levels, and approval hashes |
| `desk-app remove <id> [--keep-data] [--json]` | Remove app and OS shortcuts (`--keep-data` preserves `data/`) |
| `desk-app autostart <id> --enable\|--disable [--json]` | Toggle native OS login autostart (`L2` capability) |
| `desk-app logs <id> [--lines 100] [--json]` | Tail runtime and sidecar logs from `~/.desk-apps/logs/<id>.log` |
| `desk-app config set-key <provider> [--key <val>] [--json]` | Store BYOK provider key in OS Keyring (`gemini`, `openrouter`, `openai`, `anthropic`) |
| `desk-app config status [--json]` | Inspect configured AI providers and local Ollama availability |
| `desk-app bridge start\|stop\|status [--port 47821] [--idle-timeout 900] [--json]` | Manage the lazy Local AI Bridge daemon |

---

## Documentation

- [Architecture Deep Dive](docs/architecture.md) — Two-layer design, `deskapp://` protocol, `app/` vs `data/` isolation, sidecar lifecycle, AI bridge
- [JavaScript SDK Reference](docs/sdk.md) — `window.DeskApp` API reference with Tier 1, Tier 2, and Tier 3 examples
- [Platform Drivers](docs/platforms.md) — Ubuntu/Linux (`.desktop`, NVIDIA+Wayland), macOS (`.app`, `codesign`), Windows (`.lnk`, `AppUserModelID`)
- [Security Policy](SECURITY.md) — Threat model, `L0`/`L1`/`L2` matrix, SHA-256 Hash Guard spec, vulnerability reporting
- [Contributing Guide](CONTRIBUTING.md) — Local dev setup, `pytest` & `cargo test`, PR checklist
- [Changelog](CHANGELOG.md) — Release history (`Keep a Changelog`)
- [MIT License](LICENSE)
