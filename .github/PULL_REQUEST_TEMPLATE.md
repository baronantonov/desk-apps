## Summary

Describe what this PR changes and why.

## Related Issue

Closes #(issue)

## Verification Checklist

- [ ] `uv run pytest -q` passes with zero failures (`tests/`)
- [ ] `cargo check --manifest-path runtime/Cargo.toml` and `cargo test --manifest-path runtime/Cargo.toml` pass (if `runtime/` changed)
- [ ] Manifest schema (`skills/install-as-app/references/manifest.schema.json`), Python validation, and Rust parsing stay in sync
- [ ] Hash Guard parity preserved between Python (`src/desk_apps/`) and Rust (`runtime/`)
- [ ] Documentation (`README.md`, `docs/*.md`, `llms.txt` / `llms-full.txt`) updated if CLI, SDK, or manifest changed
- [ ] No API keys, tokens, `.env` files, or personal data committed
