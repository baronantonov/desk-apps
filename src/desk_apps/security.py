"""Hash Guard deterministic hashing, verification, and secret leak scanning."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any

SKIP_NAMES = {"__pycache__", "node_modules", "target"}
SKIP_SUFFIXES = (".pyc", ".pyo")

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("anthropic_api_key", re.compile(r"sk-ant-[A-Za-z0-9_-]{16,}")),
    ("openrouter_api_key", re.compile(r"sk-or-(?:v1-)?[A-Za-z0-9_-]{20,}")),
    ("openai_api_key", re.compile(r"(?<![A-Za-z0-9_-])sk-(?!ant-|or-)[A-Za-z0-9_-]{20,}")),
    ("gemini_api_key", re.compile(r"AIza[0-9A-Za-z_-]{30,}")),
    ("github_token", re.compile(r"(?:ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})")),
    ("aws_access_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("stripe_live_key", re.compile(r"sk_live_[0-9A-Za-z]{20,}")),
)

_GENERIC_ASSIGN_RE = re.compile(
    r"(?i)\b(?:[A-Z0-9_]*?(?:API_KEY|SECRET_KEY|ACCESS_TOKEN|AUTH_TOKEN|PRIVATE_KEY))\b"
    r"\s*[:=]\s*[\"']([^\"'\r\n]{12,})[\"']"
)

_PLACEHOLDER_MARKERS = (
    "your_",
    "your-",
    "example",
    "placeholder",
    "changeme",
    "replace_me",
    "replace-with",
    "insert_",
    "dummy",
    "sample",
    "xxxx",
    "****",
    "<",
    "${",
    "{{",
)


def _should_skip_name(name: str) -> bool:
    return (
        name.startswith(".")
        or name in SKIP_NAMES
        or name.endswith(SKIP_SUFFIXES)
    )


def iter_app_files(app_dir: Path) -> list[tuple[str, Path]]:
    """Return sorted (rel_posix_path, abs_path) pairs matching Hash Guard rules."""
    root = app_dir.resolve()
    collected: list[tuple[str, Path]] = []

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not _should_skip_name(d))
        cur_dir = Path(dirpath)
        for fname in filenames:
            if _should_skip_name(fname):
                continue
            full_path = cur_dir / fname
            if not full_path.is_file() or full_path.is_symlink():
                continue
            rel_posix = full_path.relative_to(root).as_posix()
            collected.append((rel_posix, full_path))

    collected.sort(key=lambda item: item[0].encode("utf-8"))
    return collected


def compute_app_hash(app_dir: Path) -> str:
    """Compute the deterministic SHA-256 hash of app_dir per contract section 2."""
    if not app_dir.is_dir():
        raise FileNotFoundError(f"App directory not found: {app_dir}")

    digest = hashlib.sha256()
    for rel_posix, full_path in iter_app_files(app_dir):
        digest.update(rel_posix.encode("utf-8"))
        digest.update(b"\x00")
        with full_path.open("rb") as fh:
            while chunk := fh.read(65536):
                digest.update(chunk)
        digest.update(b"\x0a")

    return digest.hexdigest()


def _is_placeholder(value: str) -> bool:
    lowered = value.strip().lower()
    if len(set(lowered)) <= 2:
        return True
    return any(marker in lowered for marker in _PLACEHOLDER_MARKERS)


def scan_for_secrets(app_dir: Path) -> list[dict[str, Any]]:
    """Scan text files in app_dir for hardcoded API keys/tokens without echoing secrets."""
    findings: list[dict[str, Any]] = []
    if not app_dir.is_dir():
        return findings

    for rel_posix, full_path in iter_app_files(app_dir):
        try:
            raw = full_path.read_bytes()
        except OSError:
            continue

        # Skip binary files or oversized assets (>2 MiB)
        if len(raw) > 2 * 1024 * 1024 or b"\x00" in raw[:8192]:
            continue

        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue

        for line_no, line in enumerate(text.splitlines(), start=1):
            matched_specific = False
            for rule_name, pattern in _SECRET_PATTERNS:
                if pattern.search(line):
                    findings.append({"file": rel_posix, "line": line_no, "rule": rule_name})
                    matched_specific = True
                    break

            if matched_specific:
                continue

            generic_match = _GENERIC_ASSIGN_RE.search(line)
            if generic_match and not _is_placeholder(generic_match.group(1)):
                findings.append({"file": rel_posix, "line": line_no, "rule": "generic_secret_assignment"})

    return findings


def verify_hash_guard(record: dict[str, Any]) -> dict[str, Any]:
    """Check current app directory hash against registry record approval state."""
    app_dir = Path(record["app_dir"])
    approved_hash: str | None = record.get("approved_hash")
    perm_level: str = record.get("permission_level", "L0")

    if not app_dir.is_dir():
        return {
            "status": "tampered",
            "current_hash": None,
            "approved_hash": approved_hash,
            "reason": f"App directory missing: {app_dir}",
        }

    current_hash = compute_app_hash(app_dir)

    if perm_level in ("L1", "L2"):
        if approved_hash is None:
            status = "needs_approval"
        elif current_hash != approved_hash:
            status = "tampered"
        else:
            status = "ok"
    else:
        baseline = approved_hash if approved_hash is not None else record.get("source_hash")
        status = "ok" if (baseline is None or current_hash == baseline) else "tampered"

    return {
        "status": status,
        "current_hash": current_hash,
        "approved_hash": approved_hash,
    }
