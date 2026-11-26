"""Tests for manifest schema validation, permission hierarchy, and secret scanning."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from desk_apps.installer import validate_app_dir
from desk_apps.manifest import ManifestError, load_schema, validate_manifest_dict
from desk_apps.security import scan_for_secrets
from tests.conftest import make_sample_app


def _base_manifest(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "schema_version": "1.0",
        "id": "valid-app",
        "name": "Valid App",
        "version": "0.1.0",
        "permission_level": "L0",
        "permissions": {},
    }
    data.update(overrides)
    return data


def test_valid_l0_l1_l2_manifests_pass() -> None:
    l0 = validate_manifest_dict(_base_manifest(permission_level="L0", permissions={"ai": True}))
    assert l0["permission_level"] == "L0"
    assert l0["permissions"]["ai"] is True

    l1 = validate_manifest_dict(
        _base_manifest(
            permission_level="L1",
            permissions={
                "ai": True,
                "tray": True,
                "notifications": True,
                "always_on_top": True,
                "clipboard": True,
                "fs_sandbox": True,
                "global_shortcut": "CmdOrCtrl+Shift+Space",
            },
        )
    )
    assert l1["permission_level"] == "L1"

    l2 = validate_manifest_dict(
        _base_manifest(
            permission_level="L2",
            permissions={
                "tray": True,
                "fs_full": True,
                "shell": True,
                "shell_allowlist": ["git", "ffmpeg"],
                "autostart": True,
            },
        )
    )
    assert l2["permission_level"] == "L2"


def test_bundled_apps_validate_cleanly(repo_root: Path) -> None:
    for rel in ("shelf-app", "examples/quick-note"):
        result = validate_app_dir(repo_root / rel)
        assert result["valid"] is True, f"{rel} failed validation: {result['errors']}"
        assert result["errors"] == []


@pytest.mark.parametrize("bad_id", ["", "BadApp", "-leading-dash", "has spaces", "app.dot", "a" * 65])
def test_invalid_id_rejected(bad_id: str) -> None:
    with pytest.raises(ManifestError):
        validate_manifest_dict(_base_manifest(id=bad_id))


@pytest.mark.parametrize("bad_version", ["", "1.0", "v1.0.0", "not-semver", "01.0.0", "1.2.3.4"])
def test_invalid_semver_rejected(bad_version: str) -> None:
    with pytest.raises(ManifestError):
        validate_manifest_dict(_base_manifest(version=bad_version))


@pytest.mark.parametrize("good_version", ["0.1.0", "1.0.0", "2.10.3-alpha.1", "1.2.3+build.42"])
def test_valid_semver_accepted(good_version: str) -> None:
    normalized = validate_manifest_dict(_base_manifest(version=good_version))
    assert normalized["version"] == good_version


def test_missing_ui_and_icon_rejected(tmp_path: Path) -> None:
    no_ui = make_sample_app(tmp_path, app_id="no-ui", with_ui=False, with_icon=True)
    res_no_ui = validate_app_dir(no_ui)
    assert res_no_ui["valid"] is False
    assert any("ui" in err and "index.html" in err for err in res_no_ui["errors"])

    no_icon = make_sample_app(tmp_path, app_id="no-icon", with_ui=True, with_icon=False)
    res_no_icon = validate_app_dir(no_icon)
    assert res_no_icon["valid"] is False
    assert any("icon.svg" in err for err in res_no_icon["errors"])


@pytest.mark.parametrize("perm", ["tray", "fs_sandbox", "shell", "notifications", "clipboard", "autostart"])
def test_l0_cannot_request_l1_or_l2_permissions(perm: str) -> None:
    with pytest.raises(ManifestError, match="L0"):
        validate_manifest_dict(_base_manifest(permission_level="L0", permissions={perm: True}))


@pytest.mark.parametrize("perm", ["shell", "fs_full", "autostart"])
def test_l1_cannot_request_l2_permissions(perm: str) -> None:
    with pytest.raises(ManifestError, match="L1"):
        validate_manifest_dict(_base_manifest(permission_level="L1", permissions={perm: True}))


def test_l1_cannot_request_nonempty_shell_allowlist() -> None:
    with pytest.raises(ManifestError, match="L1"):
        validate_manifest_dict(
            _base_manifest(permission_level="L1", permissions={"shell_allowlist": ["ls"]})
        )


@pytest.mark.parametrize(
    ("rule", "secret_snippet"),
    [
        ("openai_api_key", 'const OPENAI = "sk-proj1234567890abcdefghijklmnop";'),
        ("anthropic_api_key", 'ANTHROPIC_KEY = "sk-ant-api03-1234567890abcdefghij"'),
        ("gemini_api_key", 'const GEMINI = "AIzaSyD1234567890abcdefghijklmnopqrstuvwxyz";'),
        ("openrouter_api_key", 'OPENROUTER_KEY = "sk-or-v1-1234567890abcdef1234567890abcdef"'),
        ("github_token", 'GH_TOKEN = "ghp_1234567890abcdefghijklmnopqrstuvwxyz"'),
        ("aws_access_key", 'AWS_KEY = "AKIAIOSFODNN7EXAMPLE"'),
    ],
)
def test_secret_scanner_catches_leaked_keys_in_ui_and_backend(
    tmp_path: Path,
    rule: str,
    secret_snippet: str,
) -> None:
    app_dir = make_sample_app(tmp_path, app_id=f"leak-{rule}", with_backend=True)
    (app_dir / "ui" / "app.js").write_text(secret_snippet + "\n", encoding="utf-8")
    (app_dir / "backend" / "helper.py").write_text(secret_snippet + "\n", encoding="utf-8")

    findings = scan_for_secrets(app_dir)
    assert len(findings) == 2
    assert {f["file"] for f in findings} == {"ui/app.js", "backend/helper.py"}
    assert all(f["rule"] == rule for f in findings)

    validation = validate_app_dir(app_dir)
    assert validation["valid"] is False
    # Ensure secret value itself is never echoed back in error strings
    secret_literal = secret_snippet.split('"')[1]
    assert all(secret_literal not in err for err in validation["errors"])


def test_secret_scanner_ignores_safe_placeholders(tmp_path: Path) -> None:
    app_dir = make_sample_app(tmp_path, app_id="safe-placeholders", with_backend=True)
    (app_dir / "ui" / "config.js").write_text(
        "\n".join(
            [
                'const API_KEY = "your_api_key_here";',
                'const SECRET_KEY = "<insert_secret_here>";',
                'const ACCESS_TOKEN = "${DESK_BRIDGE_TOKEN}";',
                'const AUTH_TOKEN = "placeholder-token-value";',
                'const PRIVATE_KEY = "xxxxxxxxxxxx";',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (app_dir / "backend" / "settings.py").write_text(
        'OPENAI_API_KEY = "example_openai_key_not_real"\n',
        encoding="utf-8",
    )

    assert scan_for_secrets(app_dir) == []
    assert validate_app_dir(app_dir)["valid"] is True


def test_runtime_and_skill_schemas_compatible(repo_root: Path) -> None:
    runtime_schema_path = repo_root / "src" / "desk_apps" / "schemas" / "manifest.schema.json"
    skill_schema_path = (
        repo_root / "skills" / "install-as-app" / "references" / "manifest.schema.json"
    )
    assert runtime_schema_path.read_bytes() == skill_schema_path.read_bytes()

    runtime_schema = load_schema()
    skill_schema = json.loads(skill_schema_path.read_text(encoding="utf-8"))

    assert runtime_schema["$schema"] == skill_schema["$schema"]
    assert runtime_schema["$id"] == skill_schema["$id"]
    assert runtime_schema["required"] == skill_schema["required"]
    assert runtime_schema["additionalProperties"] is False
    assert runtime_schema["properties"]["tier"]["enum"] == skill_schema["properties"]["tier"]["enum"]
    assert (
        runtime_schema["properties"]["permission_level"]["enum"]
        == skill_schema["properties"]["permission_level"]["enum"]
    )
    assert set(runtime_schema["properties"].keys()) == set(skill_schema["properties"].keys())

    runtime_validator = Draft202012Validator(runtime_schema)
    skill_validator = Draft202012Validator(skill_schema)

    for rel in ("shelf-app/manifest.json", "examples/quick-note/manifest.json"):
        manifest = json.loads((repo_root / rel).read_text(encoding="utf-8"))
        assert list(runtime_validator.iter_errors(manifest)) == []
        assert list(skill_validator.iter_errors(manifest)) == []

    # Unknown top-level keys must be rejected
    with pytest.raises(ManifestError):
        validate_manifest_dict(_base_manifest(unexpected_extra_key=True))
