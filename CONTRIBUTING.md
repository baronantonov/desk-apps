# Contributing to `desk-apps`

Contributions are welcome! `desk-apps` follows a strict two-layer architecture: a lean Python control plane (`src/desk_apps/`) managed with `uv`, and a universal ~7 MB Tauri v2 native runner (`runtime/`).

---

## Development Prerequisites

### 1. Common Tools (All Platforms)
- **Python 3.11+** & [`uv`](https://docs.astral.sh/uv/)
- **Rust & Cargo** (`rustup` stable toolchain)

### 2. Platform System Dependencies (Tauri v2)

#### Ubuntu / Debian Linux
```bash
sudo apt-get update
sudo apt-get install -y \
  libwebkit2gtk-4.1-dev \
  libgtk-3-dev \
  libayatana-appindicator3-dev \
  librsvg2-dev \
  patchelf \
  build-essential
```

#### macOS
- Xcode Command Line Tools:
  ```bash
  xcode-select --install
  ```

#### Windows
- Visual Studio C++ Build Tools (Desktop development with C++)
- Microsoft Edge WebView2 Runtime (pre-installed on Windows 10/11)

---

## Local Setup

```bash
git clone https://github.com/baronantonov/desk-apps.git
cd desk-apps

# Sync Python dependencies
uv sync

# Verify CLI & environment diagnostics
uv run desk-app doctor
```

---

## Running Tests & Checks

### Python Control Plane
```bash
uv run pytest -v
```

### Rust Native Runner (`desk-runtime`)
```bash
cargo check --manifest-path runtime/Cargo.toml
cargo test --manifest-path runtime/Cargo.toml
```

### Building `desk-runtime` Locally
```bash
cargo build --release --manifest-path runtime/Cargo.toml
# Binary output: runtime/target/release/desk-runtime(.exe)
```

---

## Architectural Guardrails

Before opening a PR, make sure your changes preserve these core invariants:
- **Zero conflict between layers:** Keep Python runtime dependencies strictly to the core set (`typer`, `httpx`, `fastapi`, `uvicorn`, `keyring`, `resvg-py`, `pillow`, `jsonschema`).
- **Hash Guard parity:** Any change to the SHA-256 directory walk or byte framing MUST be applied identically in both Python (`src/desk_apps/`) and Rust (`runtime/`) with matching cross-language test vectors.
- **No silent fallbacks in security checks:** `L0`/`L1`/`L2` capability checks and `deskapp://` canonical path containment must fail closed.
- **Data preservation:** Never wipe `<app-id>/data/` on app upgrades (`upgrade-tier`) or `--keep-data` removals.

---

## Pull Request Checklist

- [ ] `uv run pytest -v` passes with zero failures.
- [ ] `cargo check --manifest-path runtime/Cargo.toml` and `cargo test --manifest-path runtime/Cargo.toml` pass.
- [ ] New CLI subcommands support `--json` output for agent automation.
- [ ] Documentation (`README.md`, `docs/*.md`, `SECURITY.md`) is updated if manifests, CLI flags, or SDK methods changed.
- [ ] Changes are scoped cleanly without unrelated edits or committed secrets.
