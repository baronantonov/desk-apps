use serde::{Deserialize, Serialize};
use std::fs;
use std::path::Path;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct Manifest {
    pub schema_version: String,
    pub id: String,
    pub name: String,
    pub version: String,
    pub description: String,
    pub tier: String,
    pub permission_level: String,
    pub permissions: PermissionsConfig,
    pub window: WindowConfig,
    pub tray: TrayConfig,
    pub sidecar: SidecarConfig,
    pub standalone: StandaloneConfig,
    pub ai: AiConfig,
}

impl Default for Manifest {
    fn default() -> Self {
        Self {
            schema_version: "1.0".to_string(),
            id: String::new(),
            name: String::new(),
            version: String::new(),
            description: String::new(),
            tier: "auto".to_string(),
            permission_level: "L0".to_string(),
            permissions: PermissionsConfig::default(),
            window: WindowConfig::default(),
            tray: TrayConfig::default(),
            sidecar: SidecarConfig::default(),
            standalone: StandaloneConfig::default(),
            ai: AiConfig::default(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default)]
pub struct PermissionsConfig {
    pub ai: bool,
    pub tray: bool,
    pub notifications: bool,
    pub always_on_top: bool,
    pub clipboard: bool,
    pub fs_sandbox: bool,
    pub global_shortcut: Option<String>,
    pub fs_full: bool,
    pub shell: bool,
    pub shell_allowlist: Vec<String>,
    pub autostart: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct WindowConfig {
    pub width: f64,
    pub height: f64,
    pub min_width: f64,
    pub min_height: f64,
    pub resizable: bool,
    pub always_on_top: bool,
    pub start_hidden: bool,
    pub decorations: bool,
    pub transparent: bool,
    pub tray_only: bool,
}

impl Default for WindowConfig {
    fn default() -> Self {
        Self {
            width: 960.0,
            height: 680.0,
            min_width: 320.0,
            min_height: 240.0,
            resizable: true,
            always_on_top: false,
            start_hidden: false,
            decorations: true,
            transparent: false,
            tray_only: false,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default)]
pub struct TrayConfig {
    pub enabled: bool,
    pub tooltip: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct SidecarConfig {
    pub entry: String,
    pub health_path: String,
    pub startup_timeout_ms: u64,
}

impl Default for SidecarConfig {
    fn default() -> Self {
        Self {
            entry: "backend/main.py".to_string(),
            health_path: "/health".to_string(),
            startup_timeout_ms: 8000,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default)]
pub struct StandaloneConfig {
    pub bundle_targets: Vec<String>,
    pub custom_rust_plugins: Vec<String>,
    pub max_ram_mb: Option<u64>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct AiConfig {
    pub default_provider: String,
    pub default_model: Option<String>,
}

impl Default for AiConfig {
    fn default() -> Self {
        Self {
            default_provider: "gemini".to_string(),
            default_model: None,
        }
    }
}

impl Manifest {
    pub fn load(app_dir: &Path) -> Result<Self, String> {
        let manifest_path = app_dir.join("manifest.json");
        let raw = fs::read_to_string(&manifest_path)
            .map_err(|e| format!("Failed to read {}: {}", manifest_path.display(), e))?;
        let manifest: Manifest = serde_json::from_str(&raw)
            .map_err(|e| format!("Failed to parse {}: {}", manifest_path.display(), e))?;

        if manifest.id.trim().is_empty()
            || manifest.name.trim().is_empty()
            || manifest.version.trim().is_empty()
        {
            return Err("manifest.json missing required field(s): id, name, version".to_string());
        }

        manifest.validate_permission_level()?;
        Ok(manifest)
    }

    pub fn validate_permission_level(&self) -> Result<(), String> {
        let level = self.permission_level.as_str();
        let p = &self.permissions;
        match level {
            "L0" => {
                let mut bad = Vec::new();
                if p.tray {
                    bad.push("tray");
                }
                if p.notifications {
                    bad.push("notifications");
                }
                if p.always_on_top {
                    bad.push("always_on_top");
                }
                if p.clipboard {
                    bad.push("clipboard");
                }
                if p.fs_sandbox {
                    bad.push("fs_sandbox");
                }
                if p.global_shortcut.as_deref().is_some_and(|s| !s.trim().is_empty()) {
                    bad.push("global_shortcut");
                }
                if p.fs_full {
                    bad.push("fs_full");
                }
                if p.shell {
                    bad.push("shell");
                }
                if p.autostart {
                    bad.push("autostart");
                }
                if !bad.is_empty() {
                    return Err(format!(
                        "Permission level L0 cannot enable: {}",
                        bad.join(", ")
                    ));
                }
            }
            "L1" => {
                let mut bad = Vec::new();
                if p.fs_full {
                    bad.push("fs_full");
                }
                if p.shell {
                    bad.push("shell");
                }
                if p.autostart {
                    bad.push("autostart");
                }
                if !bad.is_empty() {
                    return Err(format!(
                        "Permission level L1 cannot enable: {}",
                        bad.join(", ")
                    ));
                }
            }
            "L2" => {}
            other => {
                return Err(format!(
                    "Invalid permission_level '{}': expected L0, L1, or L2",
                    other
                ));
            }
        }
        Ok(())
    }

    pub fn effective_tier(&self, app_dir: &Path) -> String {
        match self.tier.as_str() {
            "instant" => "instant".to_string(),
            "sidecar" => "sidecar".to_string(),
            "standalone" => "standalone".to_string(),
            _ => {
                let entry_rel = if self.sidecar.entry.trim().is_empty() {
                    "backend/main.py"
                } else {
                    self.sidecar.entry.trim()
                };
                if app_dir.join(entry_rel).is_file() {
                    "sidecar".to_string()
                } else {
                    "instant".to_string()
                }
            }
        }
    }

    pub fn active_permission_labels(&self) -> Vec<String> {
        let p = &self.permissions;
        let mut out = Vec::new();
        if p.ai {
            out.push("ai".to_string());
        }
        if p.tray {
            out.push("tray".to_string());
        }
        if p.notifications {
            out.push("notifications".to_string());
        }
        if p.always_on_top {
            out.push("always_on_top".to_string());
        }
        if p.clipboard {
            out.push("clipboard".to_string());
        }
        if p.fs_sandbox {
            out.push("fs_sandbox".to_string());
        }
        if let Some(ref sc) = p.global_shortcut {
            if !sc.trim().is_empty() {
                out.push(format!("global_shortcut({})", sc));
            }
        }
        if p.fs_full {
            out.push("fs_full".to_string());
        }
        if p.shell {
            if p.shell_allowlist.is_empty() {
                out.push("shell(*)".to_string());
            } else {
                out.push(format!("shell({})", p.shell_allowlist.join(",")));
            }
        }
        if p.autostart {
            out.push("autostart".to_string());
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_l0_rejects_l1_permissions() {
        let mut m = Manifest::default();
        m.id = "x".into();
        m.name = "X".into();
        m.version = "0.1.0".into();
        m.permission_level = "L0".into();
        m.permissions.clipboard = true;
        assert!(m.validate_permission_level().is_err());
    }

    #[test]
    fn test_l1_rejects_l2_permissions() {
        let mut m = Manifest::default();
        m.id = "x".into();
        m.name = "X".into();
        m.version = "0.1.0".into();
        m.permission_level = "L1".into();
        m.permissions.clipboard = true;
        assert!(m.validate_permission_level().is_ok());
        m.permissions.shell = true;
        assert!(m.validate_permission_level().is_err());
    }
}
