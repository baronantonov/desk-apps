#!/usr/bin/env bash
set -euo pipefail

REPO_URL="${DESK_APPS_REPO:-https://github.com/baronantonov/desk-apps}"
REPO_URL="${REPO_URL%/}"
DESK_APPS_HOME="${DESK_APPS_HOME:-$HOME/.desk-apps}"
USE_LOCAL=0
PROJECT_DIR=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --local)
      USE_LOCAL=1
      shift
      ;;
    --project)
      if [[ $# -lt 2 ]]; then
        echo "Error: --project requires a directory path" >&2
        exit 1
      fi
      PROJECT_DIR="$2"
      shift 2
      ;;
    -h|--help)
      cat <<EOF
Usage: install.sh [--local] [--project <dir>]

Options:
  --local          Install desk-app CLI, skill, and App Shelf from current repo checkout
  --project <dir>  Also install skills/install-as-app into <dir>/.agent/skills/install-as-app
EOF
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"

echo "[1/5] Checking uv..."
if ! command -v uv >/dev/null 2>&1; then
  echo "Installing uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || pwd)"
TEMP_DIR=""
cleanup() {
  if [[ -n "$TEMP_DIR" && -d "$TEMP_DIR" ]]; then
    rm -rf "$TEMP_DIR"
  fi
}
trap cleanup EXIT

if [[ $USE_LOCAL -eq 1 ]]; then
  if [[ ! -d "$SCRIPT_DIR/shelf-app" || ! -d "$SCRIPT_DIR/skills/install-as-app" ]]; then
    echo "Error: --local specified, but shelf-app/ or skills/install-as-app/ not found in $SCRIPT_DIR" >&2
    exit 1
  fi
  SOURCE_ROOT="$SCRIPT_DIR"
elif [[ -d "$SCRIPT_DIR/shelf-app" && -d "$SCRIPT_DIR/skills/install-as-app" && -f "$SCRIPT_DIR/pyproject.toml" ]]; then
  SOURCE_ROOT="$SCRIPT_DIR"
else
  TEMP_DIR="$(mktemp -d)"
  echo "Fetching desk-apps repository into temporary workspace..."
  if command -v git >/dev/null 2>&1; then
    git clone --depth 1 "${REPO_URL}.git" "$TEMP_DIR/desk-apps"
    SOURCE_ROOT="$TEMP_DIR/desk-apps"
  else
    curl -fsSL "${REPO_URL}/archive/refs/heads/main.tar.gz" -o "$TEMP_DIR/desk-apps.tar.gz"
    tar -xzf "$TEMP_DIR/desk-apps.tar.gz" -C "$TEMP_DIR"
    SOURCE_ROOT="$(find "$TEMP_DIR" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
  fi
fi

echo "[2/5] Installing desk-app CLI via uv..."
if [[ $USE_LOCAL -eq 1 ]]; then
  uv tool install --force "$SOURCE_ROOT"
else
  uv tool install --force "git+${REPO_URL}.git"
fi

echo "[3/5] Installing desk-runtime binary..."
UNAME_S="$(uname -s)"
UNAME_M="$(uname -m)"

case "$UNAME_S" in
  Linux)  OS_TAG="linux" ;;
  Darwin) OS_TAG="macos" ;;
  *)
    echo "Unsupported OS: $UNAME_S" >&2
    exit 1
    ;;
esac

case "$UNAME_M" in
  x86_64|amd64)  ARCH_TAG="x86_64" ;;
  aarch64|arm64) ARCH_TAG="aarch64" ;;
  *)
    echo "Unsupported architecture: $UNAME_M" >&2
    exit 1
    ;;
esac

ASSET_NAME="desk-runtime-${OS_TAG}-${ARCH_TAG}"
BIN_DIR="${DESK_APPS_HOME}/bin"
RUNTIME_DEST="${BIN_DIR}/desk-runtime"
mkdir -p "$BIN_DIR"

LOCAL_RELEASE_BIN="${SOURCE_ROOT}/runtime/target/release/desk-runtime"
if [[ $USE_LOCAL -eq 1 && -f "$LOCAL_RELEASE_BIN" ]]; then
  cp "$LOCAL_RELEASE_BIN" "$RUNTIME_DEST"
  chmod +x "$RUNTIME_DEST"
  echo "Installed local desk-runtime build to $RUNTIME_DEST"
else
  RELEASE_URL="${REPO_URL}/releases/latest/download/${ASSET_NAME}"
  if curl -fsSL "$RELEASE_URL" -o "${RUNTIME_DEST}.tmp"; then
    mv "${RUNTIME_DEST}.tmp" "$RUNTIME_DEST"
    chmod +x "$RUNTIME_DEST"
    echo "Downloaded $ASSET_NAME -> $RUNTIME_DEST"
  else
    rm -f "${RUNTIME_DEST}.tmp"
    echo "Warning: Prebuilt release asset '$ASSET_NAME' is not published yet at $RELEASE_URL." >&2
    echo "Fallback: build from source with Rust/Cargo:" >&2
    echo "  cargo build --release --manifest-path runtime/Cargo.toml && cp runtime/target/release/desk-runtime \"$RUNTIME_DEST\"" >&2
  fi
fi

echo "[4/5] Installing Antigravity skill (install-as-app)..."
GLOBAL_SKILL_DIR="${HOME}/.gemini/config/skills/install-as-app"
mkdir -p "$(dirname "$GLOBAL_SKILL_DIR")"
rm -rf "$GLOBAL_SKILL_DIR"
cp -R "${SOURCE_ROOT}/skills/install-as-app" "$GLOBAL_SKILL_DIR"
chmod +x "${GLOBAL_SKILL_DIR}/scripts/ensure_cli.py"
echo "Skill installed -> $GLOBAL_SKILL_DIR"

if [[ -n "$PROJECT_DIR" ]]; then
  PROJECT_SKILL_DIR="${PROJECT_DIR}/.agent/skills/install-as-app"
  mkdir -p "$(dirname "$PROJECT_SKILL_DIR")"
  rm -rf "$PROJECT_SKILL_DIR"
  cp -R "${SOURCE_ROOT}/skills/install-as-app" "$PROJECT_SKILL_DIR"
  chmod +x "${PROJECT_SKILL_DIR}/scripts/ensure_cli.py"
  echo "Project skill installed -> $PROJECT_SKILL_DIR"
fi

echo "[5/5] Installing built-in App Shelf..."
if command -v desk-app >/dev/null 2>&1; then
  desk-app install "${SOURCE_ROOT}/shelf-app" --approve
else
  "$HOME/.local/bin/desk-app" install "${SOURCE_ROOT}/shelf-app" --approve
fi

echo ""
echo "desk-apps installation complete."
echo "Next steps:"
echo "  desk-app doctor"
echo "  desk-app shelf"
