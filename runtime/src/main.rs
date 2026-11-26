#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod hash_guard;
mod ipc;
mod manifest;
mod permissions;
mod sidecar;
mod tray;

use clap::Parser;
use ipc::RuntimeState;
use manifest::Manifest;
use sidecar::SidecarProcess;
use std::env;
use std::fs;
use std::path::{Component, Path, PathBuf};
use std::sync::{Arc, Mutex};
use tauri::http::{header, Response, StatusCode};
use tauri::image::Image;
use tauri::{Manager, RunEvent, WebviewUrl, WebviewWindowBuilder, WindowEvent};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, ShortcutState};

const EMBEDDED_SDK: &str = include_str!("../../templates/sdk/desk-app.js");
const HTML_CSP: &str = "default-src 'self' deskapp: http://deskapp.localhost https://deskapp.localhost http://127.0.0.1:* data: blob: 'unsafe-inline'; connect-src 'self' deskapp: http://deskapp.localhost https://deskapp.localhost http://127.0.0.1:* ws://127.0.0.1:*; object-src 'none'; base-uri 'self'";

#[derive(Parser, Debug)]
#[command(
    name = "desk-runtime",
    version,
    about = "Universal native Tauri v2 runner for desk-apps"
)]
struct Cli {
    /// Path to <app-dir> containing manifest.json and ui/index.html
    #[arg(long = "app", value_name = "PATH")]
    app_dir: Option<PathBuf>,

    /// Path to persistent <data-dir>
    #[arg(long = "data", value_name = "PATH")]
    data_dir: Option<PathBuf>,

    /// Path to registry.json
    #[arg(long = "registry", value_name = "PATH")]
    registry_path: Option<PathBuf>,

    /// Local AI Bridge URL
    #[arg(long = "bridge-url", value_name = "URL")]
    bridge_url: Option<String>,

    /// Validate runtime binary/CLI and exit 0
    #[arg(long = "check")]
    check: bool,
}

fn default_desk_apps_home() -> PathBuf {
    if let Some(val) = env::var_os("DESK_APPS_HOME") {
        let p = PathBuf::from(val);
        if !p.as_os_str().is_empty() {
            return p;
        }
    }
    dirs::home_dir()
        .unwrap_or_else(|| PathBuf::from("."))
        .join(".desk-apps")
}

fn resolve_data_dir(cli_data: Option<PathBuf>, app_dir: &Path, home: &Path, app_id: &str) -> PathBuf {
    if let Some(d) = cli_data {
        return d;
    }
    if app_dir.file_name().and_then(|s| s.to_str()) == Some("app") {
        if let Some(parent) = app_dir.parent() {
            return parent.join("data");
        }
    }
    home.join("apps").join(app_id).join("data")
}

fn serve_deskapp_request(ui_root: &Path, uri_path: &str) -> Response<Vec<u8>> {
    let decoded = match percent_encoding::percent_decode_str(uri_path).decode_utf8() {
        Ok(s) => s,
        Err(_) => {
            return Response::builder()
                .status(StatusCode::BAD_REQUEST)
                .header(header::CONTENT_TYPE, "text/plain; charset=utf-8")
                .body(b"Invalid UTF-8 path".to_vec())
                .unwrap_or_else(|_| Response::new(Vec::new()));
        }
    };

    if decoded.contains('\0') {
        return Response::builder()
            .status(StatusCode::FORBIDDEN)
            .header(header::CONTENT_TYPE, "text/plain; charset=utf-8")
            .body(b"Forbidden path".to_vec())
            .unwrap_or_else(|_| Response::new(Vec::new()));
    }

    let trimmed = decoded.trim_start_matches('/');
    if trimmed == "__desk__/desk-app.js" {
        return Response::builder()
            .status(StatusCode::OK)
            .header(header::CONTENT_TYPE, "application/javascript; charset=utf-8")
            .body(EMBEDDED_SDK.as_bytes().to_vec())
            .unwrap_or_else(|_| Response::new(Vec::new()));
    }

    let rel_str = if trimmed.is_empty() { "index.html" } else { trimmed };
    let mut clean_rel = PathBuf::new();
    for comp in Path::new(rel_str).components() {
        match comp {
            Component::Normal(p) => clean_rel.push(p),
            Component::CurDir => {}
            _ => {
                return Response::builder()
                    .status(StatusCode::FORBIDDEN)
                    .header(header::CONTENT_TYPE, "text/plain; charset=utf-8")
                    .body(b"Forbidden path".to_vec())
                    .unwrap_or_else(|_| Response::new(Vec::new()));
            }
        }
    }

    let candidate = ui_root.join(&clean_rel);
    let candidate = if candidate.is_dir() {
        candidate.join("index.html")
    } else {
        candidate
    };

    let Ok(canonical_root) = fs::canonicalize(ui_root) else {
        return Response::builder()
            .status(StatusCode::INTERNAL_SERVER_ERROR)
            .body(b"UI root missing".to_vec())
            .unwrap_or_else(|_| Response::new(Vec::new()));
    };

    let Ok(canonical_target) = fs::canonicalize(&candidate) else {
        return Response::builder()
            .status(StatusCode::NOT_FOUND)
            .header(header::CONTENT_TYPE, "text/plain; charset=utf-8")
            .body(b"Not found".to_vec())
            .unwrap_or_else(|_| Response::new(Vec::new()));
    };

    if !canonical_target.starts_with(&canonical_root) || !canonical_target.is_file() {
        return Response::builder()
            .status(StatusCode::FORBIDDEN)
            .header(header::CONTENT_TYPE, "text/plain; charset=utf-8")
            .body(b"Forbidden".to_vec())
            .unwrap_or_else(|_| Response::new(Vec::new()));
    }

    match fs::read(&canonical_target) {
        Ok(bytes) => {
            let mime = mime_guess::from_path(&canonical_target)
                .first_or_octet_stream()
                .essence_str()
                .to_string();
            let mut builder = Response::builder()
                .status(StatusCode::OK)
                .header(header::CONTENT_TYPE, &mime);
            if mime == "text/html" {
                builder = builder.header(header::CONTENT_SECURITY_POLICY, HTML_CSP);
            }
            builder
                .body(bytes)
                .unwrap_or_else(|_| Response::new(Vec::new()))
        }
        Err(_) => Response::builder()
            .status(StatusCode::INTERNAL_SERVER_ERROR)
            .body(b"Failed to read asset".to_vec())
            .unwrap_or_else(|_| Response::new(Vec::new())),
    }
}

fn main() {
    let cli = Cli::parse();

    if cli.check {
        println!("desk-runtime {} OK", env!("CARGO_PKG_VERSION"));
        std::process::exit(0);
    }

    let raw_app_dir = match cli.app_dir {
        Some(p) => p,
        None => {
            eprintln!("Error: --app <PATH> is required (or pass --check / --version)");
            std::process::exit(1);
        }
    };

    let app_dir = match fs::canonicalize(&raw_app_dir) {
        Ok(p) => p,
        Err(e) => {
            eprintln!("Error: invalid --app path '{}': {}", raw_app_dir.display(), e);
            std::process::exit(1);
        }
    };

    let manifest = match Manifest::load(&app_dir) {
        Ok(m) => m,
        Err(e) => {
            eprintln!("Error: {}", e);
            std::process::exit(1);
        }
    };

    let ui_root = app_dir.join("ui");
    if !ui_root.join("index.html").is_file() {
        eprintln!(
            "Error: missing UI entry file {}",
            ui_root.join("index.html").display()
        );
        std::process::exit(1);
    }

    let desk_apps_home = default_desk_apps_home();
    let data_dir = resolve_data_dir(cli.data_dir, &app_dir, &desk_apps_home, &manifest.id);
    if let Err(e) = fs::create_dir_all(data_dir.join("webview")) {
        eprintln!("Error creating webview data dir: {}", e);
        std::process::exit(1);
    }
    if let Err(e) = fs::create_dir_all(data_dir.join("files")) {
        eprintln!("Error creating sandbox files dir: {}", e);
        std::process::exit(1);
    }

    let registry_path = cli
        .registry_path
        .unwrap_or_else(|| desk_apps_home.join("registry.json"));
    let bridge_url = cli
        .bridge_url
        .or_else(|| env::var("DESK_APPS_BRIDGE_URL").ok())
        .unwrap_or_else(|| "http://127.0.0.1:47821".to_string());
    let effective_tier = manifest.effective_tier(&app_dir);

    let current_hash = match hash_guard::compute_app_hash(&app_dir) {
        Ok(h) => h,
        Err(e) => {
            eprintln!("Hash Guard error: {}", e);
            std::process::exit(1);
        }
    };

    // 1. Enforce Hash Guard synchronously BEFORE Tauri starts (avoids setup() main-thread deadlock)
    let reg_record = hash_guard::read_registry_record(&registry_path, &manifest.id);
    if hash_guard::requires_hash_guard(
        reg_record.as_ref(),
        &manifest.permission_level,
        &effective_tier,
    ) {
        let approved = reg_record
            .as_ref()
            .and_then(|r| r.approved_hash.as_deref());
        if approved != Some(current_hash.as_str()) {
            #[cfg(target_os = "linux")]
            {
                let has_display = env::var_os("DISPLAY").is_some_and(|v| !v.is_empty())
                    || env::var_os("WAYLAND_DISPLAY").is_some_and(|v| !v.is_empty());
                if !has_display {
                    eprintln!(
                        "Security approval required for {} ({}) — no display available for confirmation dialog.",
                        manifest.name, manifest.id
                    );
                    std::process::exit(2);
                }
            }

            let strictest_level = hash_guard::strictest_permission_level(
                reg_record
                    .as_ref()
                    .and_then(|r| r.permission_level.as_deref()),
                &manifest.permission_level,
            );
            let perms = manifest.active_permission_labels();
            let perms_text = if perms.is_empty() {
                "- (none)".to_string()
            } else {
                perms
                    .iter()
                    .map(|p| format!("- {}", p))
                    .collect::<Vec<_>>()
                    .join("\n")
            };
            let short_hash: String = current_hash.chars().take(12).collect();
            let msg = format!(
                "{} ({}) requests {} permissions (tier: {}):\n{}\n\nSHA-256: {}\n\nThis app is unapproved or its files changed since last approval. Allow launch?",
                manifest.name,
                manifest.id,
                strictest_level,
                effective_tier,
                perms_text,
                short_hash
            );

            let dialog_result = rfd::MessageDialog::new()
                .set_title("Security Approval Required — desk-apps")
                .set_description(msg)
                .set_level(rfd::MessageLevel::Warning)
                .set_buttons(rfd::MessageButtons::OkCancelCustom(
                    "Approve & Launch".to_string(),
                    "Cancel".to_string(),
                ))
                .show();

            let user_approved = matches!(
                dialog_result,
                rfd::MessageDialogResult::Ok | rfd::MessageDialogResult::Yes
            ) || matches!(
                &dialog_result,
                rfd::MessageDialogResult::Custom(label) if label == "Approve & Launch"
            );

            if !user_approved {
                std::process::exit(2);
            }

            if let Err(e) =
                hash_guard::write_approved_hash(&registry_path, &manifest.id, &current_hash)
            {
                eprintln!("Error: failed to persist approved_hash: {}", e);
                std::process::exit(1);
            }
        }
    }

    let http_client = reqwest::Client::builder()
        .build()
        .expect("Failed to initialize HTTP client");

    let state = RuntimeState {
        manifest: manifest.clone(),
        effective_tier: effective_tier.clone(),
        data_dir: data_dir.clone(),
        bridge_url: bridge_url.clone(),
        sidecar: Mutex::new(None),
        http_client,
    };

    let ui_root_for_protocol = ui_root.clone();
    let app_dir_for_setup = app_dir.clone();
    let data_dir_for_setup = data_dir.clone();
    let home_for_setup = desk_apps_home.clone();
    let bridge_for_setup = bridge_url.clone();
    let manifest_for_setup = manifest.clone();
    let tier_for_setup = effective_tier.clone();

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        .manage(state)
        .register_uri_scheme_protocol("deskapp", move |_ctx, request| {
            serve_deskapp_request(&ui_root_for_protocol, request.uri().path())
        })
        .invoke_handler(tauri::generate_handler![
            ipc::desk_get_app_info,
            ipc::desk_ai_chat,
            ipc::desk_window_set_always_on_top,
            ipc::desk_window_set_title,
            ipc::desk_window_show,
            ipc::desk_window_hide,
            ipc::desk_window_minimize,
            ipc::desk_os_notify,
            ipc::desk_os_tray_update,
            ipc::desk_clipboard_read,
            ipc::desk_clipboard_write,
            ipc::desk_fs_read,
            ipc::desk_fs_write,
            ipc::desk_fs_list,
            ipc::desk_shell_run,
        ])
        .setup(move |app| {
            #[cfg(target_os = "linux")]
            {
                glib::set_prgname(Some(&format!("desk-app-{}", manifest_for_setup.id)));
            }

            #[cfg(target_os = "macos")]
            {
                if manifest_for_setup.window.tray_only {
                    app.set_activation_policy(tauri::ActivationPolicy::Accessory);
                }
            }

            // 2. Spawn Tier 2 Sidecar if active
            if tier_for_setup == "sidecar" {
                let proc_handle = SidecarProcess::spawn_and_wait(
                    &app_dir_for_setup,
                    &data_dir_for_setup,
                    &home_for_setup,
                    &bridge_for_setup,
                    &manifest_for_setup,
                )
                .map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, e))?;

                let runtime_state = app.state::<RuntimeState>();
                if let Ok(mut guard) = runtime_state.sidecar.lock() {
                    *guard = Some(Arc::new(proc_handle));
                };
            }

            // 3. Create dynamic main WebView window from manifest.json
            let start_url: url::Url = "deskapp://localhost/index.html"
                .parse()
                .expect("valid deskapp URL");
            let aot_enabled = manifest_for_setup.window.always_on_top
                && manifest_for_setup.permissions.always_on_top;
            let visible =
                !manifest_for_setup.window.start_hidden && !manifest_for_setup.window.tray_only;

            let mut win_builder = WebviewWindowBuilder::new(
                app,
                "main",
                WebviewUrl::CustomProtocol(start_url),
            )
            .title(&manifest_for_setup.name)
            .inner_size(
                manifest_for_setup.window.width,
                manifest_for_setup.window.height,
            )
            .min_inner_size(
                manifest_for_setup.window.min_width,
                manifest_for_setup.window.min_height,
            )
            .resizable(manifest_for_setup.window.resizable)
            .always_on_top(aot_enabled)
            .visible(visible)
            .decorations(manifest_for_setup.window.decorations)
            .transparent(manifest_for_setup.window.transparent)
            .data_directory(data_dir_for_setup.join("webview"))
            .initialization_script(EMBEDDED_SDK);

            let custom_icon = app_dir_for_setup.join("icon.png");
            if custom_icon.is_file() {
                if let Ok(img) = Image::from_path(&custom_icon) {
                    win_builder = win_builder.icon(img)?;
                }
            }

            let main_win = win_builder.build()?;

            if manifest_for_setup.window.tray_only {
                let win_clone = main_win.clone();
                main_win.on_window_event(move |event| {
                    if let WindowEvent::CloseRequested { api, .. } = event {
                        api.prevent_close();
                        let _ = win_clone.hide();
                    }
                });
            }

            // 4. Tray icon if permitted & enabled
            if manifest_for_setup.permissions.tray
                && (manifest_for_setup.tray.enabled || manifest_for_setup.window.tray_only)
            {
                if let Err(e) =
                    tray::setup_tray(app.handle(), &app_dir_for_setup, &manifest_for_setup)
                {
                    eprintln!("Warning: tray setup failed: {}", e);
                }
            }

            // 5. Global shortcut if permitted & configured
            if manifest_for_setup.permission_level != "L0" {
                if let Some(ref sc) = manifest_for_setup.permissions.global_shortcut {
                    let trimmed = sc.trim();
                    if !trimmed.is_empty() {
                        let shortcut_str = trimmed.to_string();
                        if let Err(e) = app.global_shortcut().on_shortcut(
                            shortcut_str.as_str(),
                            move |app_handle, _shortcut, event| {
                                if event.state == ShortcutState::Pressed {
                                    if let Some(w) = app_handle.get_webview_window("main") {
                                        match w.is_visible() {
                                            Ok(true) => {
                                                let _ = w.hide();
                                            }
                                            _ => {
                                                let _ = w.show();
                                                let _ = w.unminimize();
                                                let _ = w.set_focus();
                                            }
                                        }
                                    }
                                }
                            },
                        ) {
                            eprintln!(
                                "Warning: failed to register global shortcut '{}': {}",
                                shortcut_str, e
                            );
                        }
                    }
                }
            }

            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building desk-runtime");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            if let Some(state) = app_handle.try_state::<RuntimeState>() {
                if let Ok(mut guard) = state.sidecar.lock() {
                    if let Some(sidecar_proc) = guard.take() {
                        sidecar_proc.shutdown();
                    }
                }
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn make_temp_ui_dir(label: &str) -> PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let p = std::env::temp_dir().join(format!("desk_main_test_{}_{}", label, nanos));
        fs::create_dir_all(&p).unwrap();
        p
    }

    #[test]
    fn test_serve_deskapp_request_percent_decode_traversal_and_csp() {
        let ui_dir = make_temp_ui_dir("serve");
        fs::write(ui_dir.join("index.html"), b"<h1>hello</h1>").unwrap();
        fs::write(ui_dir.join("my note.txt"), b"space ok").unwrap();

        let html_resp = serve_deskapp_request(&ui_dir, "/index.html");
        assert_eq!(html_resp.status(), StatusCode::OK);
        assert!(html_resp.headers().contains_key(header::CONTENT_SECURITY_POLICY));

        let space_resp = serve_deskapp_request(&ui_dir, "/my%20note.txt");
        assert_eq!(space_resp.status(), StatusCode::OK);
        assert_eq!(space_resp.body(), b"space ok");

        let trav_resp = serve_deskapp_request(&ui_dir, "/%2e%2e/secret.txt");
        assert_eq!(trav_resp.status(), StatusCode::FORBIDDEN);

        let null_resp = serve_deskapp_request(&ui_dir, "/index.html%00.txt");
        assert_eq!(null_resp.status(), StatusCode::FORBIDDEN);

        let _ = fs::remove_dir_all(&ui_dir);
    }
}
