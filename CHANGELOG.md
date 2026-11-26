# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-11-26

### Added
- **Universal Tauri v2 Native Runner (`desk-runtime`)**:
  - Single ~7 MB prebuilt binary serving local apps over the `deskapp://` custom URI scheme with strict canonical path containment.
  - Automatic `window.DeskApp` JS SDK injection (`templates/sdk/desk-app.js`).
  - Permission-gated Rust IPC commands (`desk_get_app_info`, `desk_ai_chat`, `desk_window_*`, `desk_os_notify`, `desk_os_tray_update`, `desk_clipboard_*`, `desk_fs_*`, `desk_shell_run`).
  - Integrated Tier 2 `uv` Python sidecar manager with ephemeral `127.0.0.1` port binding, `/health` polling, and clean process termination on exit.
  - Native SHA-256 Hash Guard verification with OS confirmation dialog (`tauri-plugin-dialog`) for `L1`/`L2` apps.
- **Python Control Plane (`desk-app` CLI)**:
  - Full command suite with `--json` output: `doctor`, `validate`, `install`, `run`, `upgrade-tier`, `shelf`, `list`, `remove`, `autostart`, `logs`, `config`, and `bridge`.
  - 3-Tier Auto-Router (`Tier 1 Instant`, `Tier 2 Sidecar`, `Tier 3 Standalone`) with automatic `Tier 3 -> Tier 2` fallback when Rust/Cargo tooling is unavailable.
  - Lazy Local AI Bridge daemon on `127.0.0.1:47821` supporting BYOK providers (`gemini`, `openrouter`, `openai`, `anthropic`) via OS Keyring and offline `ollama`.
  - Zero-sudo native OS desktop drivers for Ubuntu/Linux (`.desktop`), macOS (`.app`), and Windows (`.lnk`).
- **Google Antigravity Integration**:
  - `install-as-app` Skill and starter templates for instant prompt-to-desktop-app generation.
  - Built-in Shelf Launcher app for managing installed apps, inspecting tiers/permissions, and one-click launches.
- **Documentation & CI/CD**:
  - Cross-platform GitHub Actions test matrix (`pytest` + `cargo test`) and automated multi-target `desk-runtime` release pipeline with `SHA256SUMS.txt`.
