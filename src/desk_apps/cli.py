"""Typer CLI entrypoint for desk-apps (`desk-app`)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional

import typer

from desk_apps import __version__, bridge, doctor, installer, registry
from desk_apps.manifest import load_manifest
from desk_apps.paths import get_log_path

app = typer.Typer(
    name="desk-app",
    help="Universal native desktop wrapper, 3-tier router, and local AI bridge.",
    no_args_is_help=True,
    add_completion=False,
)
config_app = typer.Typer(help="Manage AI provider API keys in OS keyring.", no_args_is_help=True)
bridge_app = typer.Typer(help="Manage the Lazy Local AI Bridge server.", no_args_is_help=True)

app.add_typer(config_app, name="config")
app.add_typer(bridge_app, name="bridge")


def _emit_json(data: Any) -> None:
    typer.echo(json.dumps(data, indent=2, default=str))


def _fail(message: str, json_mode: bool, code: int = 1, extra: dict[str, Any] | None = None) -> None:
    if json_mode:
        payload: dict[str, Any] = {"ok": False, "error": message}
        if extra:
            payload.update(extra)
        _emit_json(payload)
    else:
        typer.secho(f"Error: {message}", fg=typer.colors.RED, err=True)
    raise typer.Exit(code=code)


def _find_shelf_dir() -> Path | None:
    candidates: list[Path] = []
    env_dir = os.environ.get("DESK_APPS_SHELF_DIR")
    if env_dir:
        candidates.append(Path(env_dir).expanduser().resolve())
    candidates.append(Path(__file__).resolve().parents[2] / "shelf-app")
    candidates.append(Path(__file__).resolve().parent / "shelf-app")
    candidates.append(Path.cwd() / "shelf-app")

    for cand in candidates:
        if (cand / "manifest.json").is_file():
            return cand
    return None


@app.callback(invoke_without_command=True)
def _root_callback(
    ctx: typer.Context,
    version: bool = typer.Option(False, "--version", help="Show version and exit."),
) -> None:
    if version:
        typer.echo(f"desk-app {__version__}")
        raise typer.Exit(0)


@app.command("doctor")
def cmd_doctor(
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON."),
) -> None:
    """Inspect OS, display server, NVIDIA/Wayland guard, desk-runtime, uv, cargo, and keyring."""
    report = doctor.run_doctor()
    if json_output:
        _emit_json(report)
        return

    typer.echo(f"Home:          {report['home']}")
    typer.echo(f"OS / Arch:     {report['os']} / {report['arch']} (Python {report['python']})")
    typer.echo(f"Display:       {report['display_server']} (NVIDIA GPU: {report['nvidia_gpu']})")
    if report["webkit_dmabuf_disable"]:
        typer.echo("WebKit Guard:  WEBKIT_DISABLE_DMABUF_RENDERER=1 auto-enabled")
    rt = report["desk_runtime"]
    rt_status = rt["version"] or ("present" if rt["available"] else "missing")
    typer.echo(f"desk-runtime:  {rt_status} ({rt['resolved_path'] or rt['path']})")
    typer.echo(f"uv:            {report['uv']['version'] or 'missing'}")
    typer.echo(f"cargo:         {report['cargo']['version'] or 'missing'}")
    typer.echo(f"keyring:       {'ok' if report['keyring']['available'] else 'unavailable'} ({report['keyring']['backend']})")
    typer.echo(f"Installed:     {report['installed_apps']} app(s)")


@app.command("validate")
def cmd_validate(
    directory: Path = typer.Argument(..., help="Path to source micro-app directory."),
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON."),
) -> None:
    """Validate manifest.json, required files, permission levels, and secret leaks."""
    result = installer.validate_app_dir(directory)
    if json_output:
        _emit_json(result)
        if not result["valid"]:
            raise typer.Exit(1)
        return

    if result["valid"]:
        manifest = result["manifest"]
        typer.secho(
            f"VALID: {manifest['id']} v{manifest['version']} ({manifest['permission_level']}, tier={manifest['tier']})",
            fg=typer.colors.GREEN,
        )
        for w in result["warnings"]:
            typer.secho(f"Warning: {w}", fg=typer.colors.YELLOW)
    else:
        for err in result["errors"]:
            typer.secho(f"Error: {err}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1)


@app.command("install")
def cmd_install(
    directory: Path = typer.Argument(..., help="Path to source micro-app directory."),
    approve: bool = typer.Option(False, "--approve", help="Approve L1/L2 Hash Guard permissions on install."),
    tier: Optional[str] = typer.Option(None, "--tier", help="Override tier: auto, instant, sidecar, or standalone."),
    autostart: bool = typer.Option(False, "--autostart", help="Enable OS login autostart."),
    desktop_shortcut: bool = typer.Option(False, "--desktop-shortcut", help="Also place shortcut on Desktop."),
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON."),
) -> None:
    """Install a micro-app into DESK_APPS_HOME and register OS launcher shortcuts."""
    if tier is not None and tier not in ("auto", "instant", "sidecar", "standalone"):
        _fail(f"Invalid --tier value '{tier}'.", json_output)

    try:
        res = installer.install_app(
            source_dir=directory,
            approve=approve,
            tier_override=tier,
            autostart=autostart,
            place_desktop_shortcut=desktop_shortcut,
        )
    except (installer.AppError, ValueError) as exc:
        _fail(str(exc), json_output)

    if json_output:
        _emit_json(res)
        return

    rec = res["record"]
    typer.secho(
        f"Installed '{rec['name']}' ({rec['id']} v{rec['version']}) [tier={rec['tier']}, perm={rec['permission_level']}]",
        fg=typer.colors.GREEN,
    )
    if res.get("fallback_warning"):
        typer.secho(f"Warning: {res['fallback_warning']}", fg=typer.colors.YELLOW)
    for w in res.get("warnings", []):
        typer.secho(f"Warning: {w}", fg=typer.colors.YELLOW)


@app.command("run")
def cmd_run(
    app_id: str = typer.Argument(..., help="Installed app ID."),
    no_bridge: bool = typer.Option(False, "--no-bridge", help="Do not auto-start Local AI Bridge."),
    detach: bool = typer.Option(False, "--detach", help="Launch in background and return immediately."),
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON."),
) -> None:
    """Launch an installed app with Hash Guard check and lazy AI bridge."""
    try:
        res = installer.run_app(app_id, start_bridge=not no_bridge, detach=detach)
    except (installer.AppError, RuntimeError) as exc:
        _fail(str(exc), json_output)

    if json_output:
        _emit_json(res)
        if not detach and res.get("exit_code", 0) != 0:
            raise typer.Exit(int(res["exit_code"]))
        return

    if detach:
        typer.echo(f"Launched '{app_id}' (pid={res['pid']}), logs: {res['log_path']}")
    elif res.get("exit_code", 0) != 0:
        raise typer.Exit(int(res["exit_code"]))


@app.command("upgrade-tier")
def cmd_upgrade_tier(
    app_id: str = typer.Argument(..., help="Installed app ID."),
    to: str = typer.Option(..., "--to", help="Target tier: instant, sidecar, or standalone."),
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON."),
) -> None:
    """Upgrade an installed app's tier while preserving ui/ and data/."""
    try:
        res = installer.upgrade_tier(app_id, target_tier=to)
    except (installer.AppError, ValueError) as exc:
        _fail(str(exc), json_output)

    if json_output:
        _emit_json(res)
        return

    rec = res["record"]
    typer.secho(f"Upgraded '{app_id}' to tier='{rec['tier']}'.", fg=typer.colors.GREEN)
    if res.get("fallback_warning"):
        typer.secho(f"Warning: {res['fallback_warning']}", fg=typer.colors.YELLOW)
    if res.get("scaffolded_backend"):
        typer.echo("Scaffolded minimal backend/main.py sidecar.")


@app.command("shelf")
def cmd_shelf(
    detach: bool = typer.Option(False, "--detach", help="Launch Shelf in background."),
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON."),
) -> None:
    """Install (if needed) and launch the bundled Shelf launcher app."""
    shelf_dir = _find_shelf_dir()
    shelf_id = "app-shelf"
    if shelf_dir is not None:
        try:
            shelf_id = load_manifest(shelf_dir / "manifest.json")["id"]
        except Exception:
            pass

    existing = registry.get_app(shelf_id)
    if existing is None:
        if shelf_dir is None:
            _fail("Bundled 'shelf-app/' directory was not found.", json_output)
        try:
            res = installer.install_app(
                source_dir=shelf_dir,
                approve=True,
                place_desktop_shortcut=True,
            )
            shelf_id = res["record"]["id"]
        except (installer.AppError, ValueError) as exc:
            _fail(f"Failed to install Shelf: {exc}", json_output)

    try:
        res = installer.run_app(shelf_id, start_bridge=True, detach=detach)
    except (installer.AppError, RuntimeError) as exc:
        _fail(str(exc), json_output)

    if json_output:
        _emit_json(res)
        if not detach and res.get("exit_code", 0) != 0:
            raise typer.Exit(int(res["exit_code"]))
        return

    if detach:
        typer.echo(f"Launched Shelf (pid={res['pid']}).")
    elif res.get("exit_code", 0) != 0:
        raise typer.Exit(int(res["exit_code"]))


@app.command("list")
def cmd_list(
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON."),
) -> None:
    """List installed desk-apps."""
    apps = registry.list_apps()
    if json_output:
        _emit_json({"apps": apps})
        return

    if not apps:
        typer.echo("No apps installed.")
        return

    for rec in apps:
        typer.echo(
            f"{rec['id']:20s}  {rec['version']:8s}  tier={rec['tier']:10s}  "
            f"perm={rec['permission_level']}  autostart={rec.get('autostart', False)}"
        )


@app.command("remove")
def cmd_remove(
    app_id: str = typer.Argument(..., help="Installed app ID."),
    keep_data: bool = typer.Option(False, "--keep-data", help="Preserve persistent data/ directory."),
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON."),
) -> None:
    """Remove an installed app and its OS launcher shortcuts."""
    try:
        res = installer.remove_app(app_id, keep_data=keep_data)
    except installer.AppError as exc:
        _fail(str(exc), json_output)

    if json_output:
        _emit_json(res)
        return

    msg = f"Removed '{app_id}'" + (" (data preserved)." if keep_data else ".")
    typer.secho(msg, fg=typer.colors.GREEN)


@app.command("autostart")
def cmd_autostart(
    app_id: str = typer.Argument(..., help="Installed app ID."),
    enable: bool = typer.Option(False, "--enable", help="Enable login autostart."),
    disable: bool = typer.Option(False, "--disable", help="Disable login autostart."),
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON."),
) -> None:
    """Enable or disable OS login autostart for an installed app."""
    if enable == disable:
        _fail("Specify exactly one of --enable or --disable.", json_output)

    try:
        res = installer.set_app_autostart(app_id, enabled=enable)
    except installer.AppError as exc:
        _fail(str(exc), json_output)

    if json_output:
        _emit_json(res)
        return

    state_str = "enabled" if enable else "disabled"
    typer.secho(f"Autostart {state_str} for '{app_id}'.", fg=typer.colors.GREEN)


@app.command("logs")
def cmd_logs(
    app_id: str = typer.Argument(..., help="App ID (or 'bridge')."),
    lines: int = typer.Option(100, "--lines", min=1, help="Number of trailing lines to show."),
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON."),
) -> None:
    """Display trailing runtime/sidecar logs for an app."""
    log_path = get_log_path(app_id)
    if not log_path.is_file():
        if json_output:
            _emit_json({"app_id": app_id, "log_path": str(log_path), "lines": []})
            return
        typer.echo(f"No log file found at {log_path}")
        return

    all_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    tail = all_lines[-lines:]
    if json_output:
        _emit_json({"app_id": app_id, "log_path": str(log_path), "lines": tail})
        return

    for line in tail:
        typer.echo(line)


@config_app.command("set-key")
def cmd_config_set_key(
    provider: str = typer.Argument(..., help="Provider: gemini, openrouter, openai, anthropic, ollama."),
    key: Optional[str] = typer.Option(None, "--key", help="API key value (prompted securely if omitted)."),
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON."),
) -> None:
    """Store an AI provider API key securely in the OS keyring."""
    if key is None:
        if json_output:
            _fail("--key is required when using --json.", json_output)
        key = typer.prompt(f"Enter API key for {provider}", hide_input=True)

    try:
        norm_provider = bridge.set_provider_key(provider, key)
    except Exception as exc:
        _fail(str(exc), json_output)

    payload = {"status": "saved", "provider": norm_provider, "storage": "keyring"}
    if json_output:
        _emit_json(payload)
    else:
        typer.secho(f"Saved key for '{norm_provider}' in OS keyring.", fg=typer.colors.GREEN)


@config_app.command("status")
def cmd_config_status(
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON."),
) -> None:
    """Show configured AI providers without revealing secrets."""
    statuses = bridge.list_provider_statuses()
    if json_output:
        _emit_json({"providers": statuses})
        return

    for name, info in statuses.items():
        state = f"configured ({info['source']})" if info["configured"] else "not set"
        typer.echo(f"{name:12s}  {state:22s}  default_model={info['default_model']}")


@bridge_app.command("start")
def cmd_bridge_start(
    port: int = typer.Option(bridge.DEFAULT_BRIDGE_PORT, "--port", help="TCP port on 127.0.0.1."),
    idle_timeout: int = typer.Option(bridge.DEFAULT_IDLE_TIMEOUT, "--idle-timeout", help="Idle shutdown seconds."),
    daemon: bool = typer.Option(False, "--daemon", help="Detach bridge process in the background."),
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON."),
) -> None:
    """Start the Local AI Bridge server."""
    if daemon or json_output:
        try:
            status = bridge.start_bridge_detached(port=port, idle_timeout=idle_timeout)
        except Exception as exc:
            _fail(str(exc), json_output)
        if json_output:
            _emit_json(status)
        else:
            typer.secho(f"Bridge running at {status['url']} (pid={status['pid']})", fg=typer.colors.GREEN)
        return

    bridge.run_bridge_server(port=port, idle_timeout=idle_timeout)


@bridge_app.command("stop")
def cmd_bridge_stop(
    port: int = typer.Option(bridge.DEFAULT_BRIDGE_PORT, "--port", help="Bridge TCP port."),
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON."),
) -> None:
    """Stop the Local AI Bridge server."""
    res = bridge.stop_bridge(port=port)
    if json_output:
        _emit_json(res)
        return
    if res["was_running"]:
        typer.secho(f"Stopped bridge on port {res['port']}.", fg=typer.colors.GREEN)
    else:
        typer.echo(f"Bridge was not running on port {res['port']}.")


@bridge_app.command("status")
def cmd_bridge_status(
    port: int = typer.Option(bridge.DEFAULT_BRIDGE_PORT, "--port", help="Bridge TCP port."),
    json_output: bool = typer.Option(False, "--json", help="Output machine-readable JSON."),
) -> None:
    """Check whether the Local AI Bridge server is running."""
    status = bridge.get_bridge_status(port=port)
    if json_output:
        _emit_json(status)
        return
    if status["running"]:
        typer.secho(
            f"Bridge running at {status['url']} (pid={status['pid']}, uptime={status['health']['uptime_s']}s)",
            fg=typer.colors.GREEN,
        )
    else:
        typer.echo(f"Bridge stopped (expected at {status['url']}).")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
