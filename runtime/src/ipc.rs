use crate::manifest::{Manifest, PermissionsConfig};
use crate::permissions;
use crate::sidecar::SidecarProcess;
use crate::tray;
use serde::Serialize;
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::Command;
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tauri::{AppHandle, State, WebviewWindow};
use tauri_plugin_notification::NotificationExt;

pub struct RuntimeState {
    pub manifest: Manifest,
    pub effective_tier: String,
    pub data_dir: PathBuf,
    pub bridge_url: String,
    pub sidecar: Mutex<Option<Arc<SidecarProcess>>>,
    pub http_client: reqwest::Client,
}

#[derive(Debug, Serialize)]
pub struct AppInfoResponse {
    pub id: String,
    pub name: String,
    pub version: String,
    pub description: String,
    pub tier: String,
    pub permission_level: String,
    pub permissions: PermissionsConfig,
    pub sidecar_url: Option<String>,
    pub sidecar_token: Option<String>,
    pub bridge_url: String,
    pub data_dir: String,
    pub standalone: bool,
}

#[derive(Debug, Serialize)]
pub struct FsEntry {
    pub name: String,
    pub is_dir: bool,
    pub size: u64,
}

#[derive(Debug, Serialize)]
pub struct ShellRunResult {
    pub code: i32,
    pub stdout: String,
    pub stderr: String,
    pub success: bool,
}

#[tauri::command]
pub fn desk_get_app_info(state: State<'_, RuntimeState>) -> Result<AppInfoResponse, String> {
    let sidecar_guard = state
        .sidecar
        .lock()
        .map_err(|_| "Sidecar lock poisoned".to_string())?;
    let sidecar_url = sidecar_guard.as_ref().map(|s| s.base_url.clone());
    let sidecar_token = sidecar_guard.as_ref().map(|s| s.token.clone());
    drop(sidecar_guard);

    Ok(AppInfoResponse {
        id: state.manifest.id.clone(),
        name: state.manifest.name.clone(),
        version: state.manifest.version.clone(),
        description: state.manifest.description.clone(),
        tier: state.effective_tier.clone(),
        permission_level: state.manifest.permission_level.clone(),
        permissions: state.manifest.permissions.clone(),
        sidecar_url,
        sidecar_token,
        bridge_url: state.bridge_url.clone(),
        data_dir: state.data_dir.to_string_lossy().to_string(),
        standalone: false,
    })
}

#[tauri::command]
pub async fn desk_ai_chat(
    state: State<'_, RuntimeState>,
    messages: Value,
    options: Option<Value>,
) -> Result<Value, String> {
    permissions::require_ai(&state.manifest)?;

    let opts = options.unwrap_or_else(|| json!({}));
    let provider = opts
        .get("provider")
        .and_then(|v| v.as_str())
        .map(String::from)
        .unwrap_or_else(|| state.manifest.ai.default_provider.clone());
    let model = opts
        .get("model")
        .and_then(|v| v.as_str())
        .map(String::from)
        .or_else(|| state.manifest.ai.default_model.clone());

    let mut payload = json!({
        "messages": messages,
        "provider": provider,
        "app_id": state.manifest.id,
    });
    if let Some(m) = model {
        payload["model"] = Value::String(m);
    }
    if let Some(temp) = opts.get("temperature") {
        payload["temperature"] = temp.clone();
    }
    if let Some(max_t) = opts.get("max_tokens") {
        payload["max_tokens"] = max_t.clone();
    }
    if let Some(sys) = opts.get("system") {
        payload["system"] = sys.clone();
    }

    let endpoint = format!("{}/v1/chat", state.bridge_url.trim_end_matches('/'));
    let resp = state
        .http_client
        .post(&endpoint)
        .timeout(Duration::from_secs(120))
        .json(&payload)
        .send()
        .await
        .map_err(|e| format!("Failed to reach Local AI Bridge ({}): {}", endpoint, e))?;

    let status = resp.status();
    let text = resp
        .text()
        .await
        .map_err(|e| format!("Failed to read AI Bridge response: {}", e))?;

    if !status.is_success() {
        return Err(format!("AI Bridge error ({}): {}", status, text));
    }

    serde_json::from_str(&text)
        .map_err(|e| format!("Invalid JSON from AI Bridge: {} ({})", e, text))
}

#[tauri::command]
pub fn desk_window_set_always_on_top(
    state: State<'_, RuntimeState>,
    window: WebviewWindow,
    enabled: bool,
) -> Result<(), String> {
    permissions::require_always_on_top(&state.manifest)?;
    window
        .set_always_on_top(enabled)
        .map_err(|e| format!("Failed to set always_on_top: {}", e))
}

#[tauri::command]
pub fn desk_window_set_title(window: WebviewWindow, title: String) -> Result<(), String> {
    window
        .set_title(&title)
        .map_err(|e| format!("Failed to set window title: {}", e))
}

#[tauri::command]
pub fn desk_window_show(window: WebviewWindow) -> Result<(), String> {
    window
        .show()
        .map_err(|e| format!("Failed to show window: {}", e))?;
    let _ = window.unminimize();
    let _ = window.set_focus();
    Ok(())
}

#[tauri::command]
pub fn desk_window_hide(window: WebviewWindow) -> Result<(), String> {
    window
        .hide()
        .map_err(|e| format!("Failed to hide window: {}", e))
}

#[tauri::command]
pub fn desk_window_minimize(window: WebviewWindow) -> Result<(), String> {
    window
        .minimize()
        .map_err(|e| format!("Failed to minimize window: {}", e))
}

#[tauri::command]
pub fn desk_os_notify(
    state: State<'_, RuntimeState>,
    app: AppHandle,
    title: String,
    body: Option<String>,
) -> Result<(), String> {
    permissions::require_notifications(&state.manifest)?;
    let mut builder = app.notification().builder().title(title);
    if let Some(b) = body {
        if !b.is_empty() {
            builder = builder.body(b);
        }
    }
    builder
        .show()
        .map_err(|e| format!("Failed to send notification: {}", e))
}

#[tauri::command]
pub fn desk_os_tray_update(
    state: State<'_, RuntimeState>,
    app: AppHandle,
    tooltip: Option<String>,
    title: Option<String>,
) -> Result<(), String> {
    permissions::require_tray(&state.manifest)?;
    tray::update_tray(&app, tooltip, title)
}

#[tauri::command]
pub fn desk_clipboard_read(state: State<'_, RuntimeState>) -> Result<String, String> {
    permissions::require_clipboard(&state.manifest)?;
    let mut cb = arboard::Clipboard::new()
        .map_err(|e| format!("Clipboard unavailable: {}", e))?;
    cb.get_text()
        .map_err(|e| format!("Failed to read clipboard: {}", e))
}

#[tauri::command]
pub fn desk_clipboard_write(state: State<'_, RuntimeState>, text: String) -> Result<(), String> {
    permissions::require_clipboard(&state.manifest)?;
    let mut cb = arboard::Clipboard::new()
        .map_err(|e| format!("Clipboard unavailable: {}", e))?;
    cb.set_text(text)
        .map_err(|e| format!("Failed to write clipboard: {}", e))
}

#[tauri::command]
pub fn desk_fs_read(state: State<'_, RuntimeState>, path: String) -> Result<String, String> {
    let resolved = permissions::resolve_fs_path(&state.manifest, &state.data_dir, &path, false)?;
    fs::read_to_string(&resolved)
        .map_err(|e| format!("Failed to read {}: {}", resolved.display(), e))
}

#[tauri::command]
pub fn desk_fs_write(
    state: State<'_, RuntimeState>,
    path: String,
    content: String,
) -> Result<(), String> {
    let resolved = permissions::resolve_fs_path(&state.manifest, &state.data_dir, &path, true)?;
    if let Some(parent) = resolved.parent() {
        fs::create_dir_all(parent)
            .map_err(|e| format!("Failed to create parent directory: {}", e))?;
    }
    fs::write(&resolved, content)
        .map_err(|e| format!("Failed to write {}: {}", resolved.display(), e))
}

#[tauri::command]
pub fn desk_fs_list(
    state: State<'_, RuntimeState>,
    path: Option<String>,
) -> Result<Vec<FsEntry>, String> {
    let req_path = path.unwrap_or_else(|| ".".to_string());
    let resolved = permissions::resolve_fs_path(&state.manifest, &state.data_dir, &req_path, false)?;
    if !resolved.is_dir() {
        return Err(format!("Path is not a directory: {}", req_path));
    }

    let mut entries = Vec::new();
    let rd = fs::read_dir(&resolved)
        .map_err(|e| format!("Failed to list directory {}: {}", resolved.display(), e))?;

    for item in rd {
        let entry = item.map_err(|e| format!("Directory iteration error: {}", e))?;
        let name = entry.file_name().to_string_lossy().to_string();
        let meta = entry
            .metadata()
            .map_err(|e| format!("Failed to read metadata for {}: {}", name, e))?;
        entries.push(FsEntry {
            name,
            is_dir: meta.is_dir(),
            size: if meta.is_file() { meta.len() } else { 0 },
        });
    }

    entries.sort_by(|a, b| a.name.cmp(&b.name));
    Ok(entries)
}

#[tauri::command]
pub fn desk_shell_run(
    state: State<'_, RuntimeState>,
    command: String,
    args: Option<Vec<String>>,
    options: Option<Value>,
) -> Result<ShellRunResult, String> {
    permissions::validate_shell_command(&state.manifest, &command)?;

    let trimmed_cmd = command.trim();
    let mut cmd = Command::new(trimmed_cmd);
    if let Some(arg_list) = args {
        cmd.args(arg_list);
    }

    let sandbox_files = state.data_dir.join("files");
    let _ = fs::create_dir_all(&sandbox_files);

    if let Some(opts) = options {
        if let Some(cwd_str) = opts.get("cwd").and_then(|v| v.as_str()) {
            let cwd_path = PathBuf::from(cwd_str);
            if state.manifest.permissions.fs_full {
                cmd.current_dir(cwd_path);
            } else {
                let resolved_cwd =
                    permissions::resolve_fs_path(&state.manifest, &state.data_dir, cwd_str, false)?;
                cmd.current_dir(resolved_cwd);
            }
        } else {
            cmd.current_dir(&sandbox_files);
        }
    } else {
        cmd.current_dir(&sandbox_files);
    }

    let output = cmd
        .output()
        .map_err(|e| format!("Failed to execute command '{}': {}", trimmed_cmd, e))?;

    Ok(ShellRunResult {
        code: output.status.code().unwrap_or(-1),
        stdout: String::from_utf8_lossy(&output.stdout).to_string(),
        stderr: String::from_utf8_lossy(&output.stderr).to_string(),
        success: output.status.success(),
    })
}
