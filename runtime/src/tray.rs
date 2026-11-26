use crate::manifest::Manifest;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tauri::image::Image;
use tauri::menu::{CheckMenuItem, Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager};

pub const TRAY_ID: &str = "main-tray";

fn toggle_window_visibility(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        match win.is_visible() {
            Ok(true) => {
                let _ = win.hide();
            }
            _ => {
                let _ = win.show();
                let _ = win.unminimize();
                let _ = win.set_focus();
            }
        }
    }
}

pub fn setup_tray(app: &AppHandle, app_dir: &Path, manifest: &Manifest) -> Result<(), String> {
    let show_hide_item = MenuItem::with_id(app, "tray_show_hide", "Show / Hide", true, None::<&str>)
        .map_err(|e| format!("Failed to create tray menu item: {}", e))?;

    let aot_allowed = manifest.permissions.always_on_top;
    let aot_initial = manifest.window.always_on_top;
    let aot_state = Arc::new(AtomicBool::new(aot_initial));
    let aot_item = CheckMenuItem::with_id(
        app,
        "tray_always_on_top",
        "Always on Top",
        aot_allowed,
        aot_initial,
        None::<&str>,
    )
    .map_err(|e| format!("Failed to create tray check item: {}", e))?;

    let quit_item = MenuItem::with_id(app, "tray_quit", "Quit", true, None::<&str>)
        .map_err(|e| format!("Failed to create tray quit item: {}", e))?;

    let menu = Menu::with_items(app, &[&show_hide_item, &aot_item, &quit_item])
        .map_err(|e| format!("Failed to build tray menu: {}", e))?;

    let tooltip = if manifest.tray.tooltip.trim().is_empty() {
        manifest.name.clone()
    } else {
        manifest.tray.tooltip.clone()
    };

    let mut builder = TrayIconBuilder::with_id(TRAY_ID)
        .menu(&menu)
        .tooltip(&tooltip)
        .show_menu_on_left_click(false);

    let custom_icon_path = app_dir.join("icon.png");
    if custom_icon_path.is_file() {
        if let Ok(img) = Image::from_path(&custom_icon_path) {
            builder = builder.icon(img);
        } else if let Some(default_icon) = app.default_window_icon() {
            builder = builder.icon(default_icon.clone());
        }
    } else if let Some(default_icon) = app.default_window_icon() {
        builder = builder.icon(default_icon.clone());
    }

    let aot_item_clone = aot_item.clone();
    let aot_state_clone = Arc::clone(&aot_state);

    builder
        .on_menu_event(move |app, event| match event.id().as_ref() {
            "tray_show_hide" => {
                toggle_window_visibility(app);
            }
            "tray_always_on_top" => {
                let next = !aot_state_clone.load(Ordering::Relaxed);
                aot_state_clone.store(next, Ordering::Relaxed);
                let _ = aot_item_clone.set_checked(next);
                if let Some(win) = app.get_webview_window("main") {
                    let _ = win.set_always_on_top(next);
                }
            }
            "tray_quit" => {
                app.exit(0);
            }
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                toggle_window_visibility(tray.app_handle());
            }
        })
        .build(app)
        .map_err(|e| format!("Failed to build tray icon: {}", e))?;

    Ok(())
}

pub fn update_tray(app: &AppHandle, tooltip: Option<String>, title: Option<String>) -> Result<(), String> {
    let tray = app
        .tray_by_id(TRAY_ID)
        .ok_or_else(|| "Tray icon is not initialized for this app".to_string())?;
    if let Some(t) = tooltip {
        tray.set_tooltip(Some(t))
            .map_err(|e| format!("Failed to set tray tooltip: {}", e))?;
    }
    if let Some(title_text) = title {
        tray.set_title(Some(title_text))
            .map_err(|e| format!("Failed to set tray title: {}", e))?;
    }
    Ok(())
}
