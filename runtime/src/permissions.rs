use crate::manifest::Manifest;
use std::fs;
use std::path::{Component, Path, PathBuf};

pub fn require_ai(manifest: &Manifest) -> Result<(), String> {
    if !manifest.permissions.ai {
        return Err("Permission denied: 'ai' permission is not enabled in manifest.json".to_string());
    }
    Ok(())
}

pub fn require_tray(manifest: &Manifest) -> Result<(), String> {
    if !manifest.permissions.tray {
        return Err("Permission denied: 'tray' permission is not enabled in manifest.json".to_string());
    }
    Ok(())
}

pub fn require_notifications(manifest: &Manifest) -> Result<(), String> {
    if !manifest.permissions.notifications {
        return Err("Permission denied: 'notifications' permission is not enabled in manifest.json".to_string());
    }
    Ok(())
}

pub fn require_always_on_top(manifest: &Manifest) -> Result<(), String> {
    if !manifest.permissions.always_on_top {
        return Err("Permission denied: 'always_on_top' permission is not enabled in manifest.json".to_string());
    }
    Ok(())
}

pub fn require_clipboard(manifest: &Manifest) -> Result<(), String> {
    if !manifest.permissions.clipboard {
        return Err("Permission denied: 'clipboard' permission is not enabled in manifest.json".to_string());
    }
    Ok(())
}

pub fn resolve_fs_path(
    manifest: &Manifest,
    data_dir: &Path,
    raw_path: &str,
    for_write: bool,
) -> Result<PathBuf, String> {
    let p = &manifest.permissions;
    if !p.fs_sandbox && !p.fs_full {
        return Err("Permission denied: neither 'fs_sandbox' nor 'fs_full' is enabled in manifest.json".to_string());
    }

    let sandbox_root = data_dir.join("files");
    fs::create_dir_all(&sandbox_root)
        .map_err(|e| format!("Failed to initialize sandbox directory: {}", e))?;

    if p.fs_full && manifest.permission_level == "L2" {
        let req = Path::new(raw_path);
        if req.is_absolute() {
            return Ok(req.to_path_buf());
        }
        return Ok(sandbox_root.join(req));
    }

    // Strict L1 fs_sandbox containment inside <data_dir>/files
    let req = Path::new(raw_path);
    if req.is_absolute() {
        return Err(format!(
            "Permission denied (fs_sandbox): absolute paths are not allowed: {}",
            raw_path
        ));
    }

    let canonical_root = fs::canonicalize(&sandbox_root)
        .map_err(|e| format!("Failed to canonicalize sandbox root: {}", e))?;

    let mut clean_rel = PathBuf::new();
    for comp in req.components() {
        match comp {
            Component::Normal(part) => clean_rel.push(part),
            Component::CurDir => {}
            Component::ParentDir | Component::RootDir | Component::Prefix(_) => {
                return Err(format!(
                    "Permission denied (fs_sandbox): path traversal blocked: {}",
                    raw_path
                ));
            }
        }
    }

    let target = canonical_root.join(&clean_rel);

    // Verify every existing prefix stays inside canonical_root (blocks symlink escapes).
    let mut probe = canonical_root.clone();
    for comp in clean_rel.components() {
        probe.push(comp);
        if fs::symlink_metadata(&probe).is_ok() {
            let resolved = fs::canonicalize(&probe)
                .map_err(|e| format!("Failed to resolve path {}: {}", probe.display(), e))?;
            if !resolved.starts_with(&canonical_root) {
                return Err(format!(
                    "Permission denied (fs_sandbox): symlink escape blocked: {}",
                    raw_path
                ));
            }
        }
    }

    if !for_write && !target.exists() {
        return Err(format!("Path does not exist: {}", raw_path));
    }

    Ok(target)
}

pub fn validate_shell_command(manifest: &Manifest, command: &str) -> Result<(), String> {
    if manifest.permission_level != "L2" || !manifest.permissions.shell {
        return Err("Permission denied: 'shell' requires permission_level L2 and permissions.shell = true".to_string());
    }
    let cmd = command.trim();
    if cmd.is_empty() {
        return Err("Shell command cannot be empty".to_string());
    }
    let allowlist = &manifest.permissions.shell_allowlist;
    if !allowlist.is_empty() {
        let allowed = allowlist.iter().any(|entry| entry == cmd);
        if !allowed {
            return Err(format!(
                "Permission denied: command '{}' is not in shell_allowlist",
                cmd
            ));
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn temp_data_dir(label: &str) -> PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let d = std::env::temp_dir().join(format!("desk_perm_test_{}_{}", label, nanos));
        fs::create_dir_all(&d).unwrap();
        d
    }

    fn l1_fs_manifest() -> Manifest {
        let mut m = Manifest::default();
        m.id = "t".into();
        m.name = "T".into();
        m.version = "0.1.0".into();
        m.permission_level = "L1".into();
        m.permissions.fs_sandbox = true;
        m
    }

    #[test]
    fn test_sandbox_blocks_traversal_and_absolute() {
        let data_dir = temp_data_dir("trav");
        let m = l1_fs_manifest();
        assert!(resolve_fs_path(&m, &data_dir, "../etc/passwd", false).is_err());
        assert!(resolve_fs_path(&m, &data_dir, "/etc/passwd", false).is_err());
        assert!(resolve_fs_path(&m, &data_dir, "sub/../../secret.txt", true).is_err());

        let ok = resolve_fs_path(&m, &data_dir, "notes/todo.txt", true).unwrap();
        assert!(ok.starts_with(fs::canonicalize(data_dir.join("files")).unwrap()));
        let _ = fs::remove_dir_all(&data_dir);
    }

    #[cfg(unix)]
    #[test]
    fn test_sandbox_blocks_symlink_escape() {
        use std::os::unix::fs::symlink;
        let data_dir = temp_data_dir("sym");
        let files_dir = data_dir.join("files");
        fs::create_dir_all(&files_dir).unwrap();
        let outside = temp_data_dir("outside");
        fs::write(outside.join("secret.txt"), b"topsecret").unwrap();
        symlink(&outside, files_dir.join("escape")).unwrap();

        let m = l1_fs_manifest();
        let res = resolve_fs_path(&m, &data_dir, "escape/secret.txt", false);
        assert!(res.is_err());

        let _ = fs::remove_dir_all(&data_dir);
        let _ = fs::remove_dir_all(&outside);
    }

    #[test]
    fn test_shell_allowlist() {
        let mut m = Manifest::default();
        m.permission_level = "L2".into();
        m.permissions.shell = true;
        m.permissions.shell_allowlist = vec!["git".into(), "ls".into()];

        assert!(validate_shell_command(&m, "git").is_ok());
        assert!(validate_shell_command(&m, "/tmp/git").is_err());
        assert!(validate_shell_command(&m, "rm").is_err());
    }
}
