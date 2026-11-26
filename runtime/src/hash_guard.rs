use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Component, Path};
use std::time::{SystemTime, UNIX_EPOCH};
use walkdir::{DirEntry, WalkDir};

fn should_skip(entry: &DirEntry) -> bool {
    if entry.depth() == 0 {
        return false;
    }
    let name = entry.file_name().to_string_lossy();
    if name.starts_with('.') {
        return true;
    }
    if name == "__pycache__" || name == "node_modules" || name == "target" {
        return true;
    }
    if !entry.file_type().is_dir() && (name.ends_with(".pyc") || name.ends_with(".pyo")) {
        return true;
    }
    false
}

fn to_posix_rel(app_dir: &Path, full_path: &Path) -> Result<String, String> {
    let rel = full_path
        .strip_prefix(app_dir)
        .map_err(|e| format!("Failed to strip prefix: {}", e))?;
    let mut parts = Vec::new();
    for comp in rel.components() {
        match comp {
            Component::Normal(os_str) => {
                let s = os_str.to_str().ok_or_else(|| {
                    format!("Non-UTF-8 path component in {}", full_path.display())
                })?;
                parts.push(s);
            }
            _ => {}
        }
    }
    Ok(parts.join("/"))
}

/// Deterministic SHA-256 hash of <app-dir>, matching Python `hash_guard.py` byte-for-byte.
pub fn compute_app_hash(app_dir: &Path) -> Result<String, String> {
    if !app_dir.is_dir() {
        return Err(format!("App directory does not exist: {}", app_dir.display()));
    }

    let mut files: Vec<(String, std::path::PathBuf)> = Vec::new();

    for entry_res in WalkDir::new(app_dir)
        .follow_links(false)
        .into_iter()
        .filter_entry(|e| !should_skip(e))
    {
        let entry = entry_res.map_err(|e| format!("Directory walk error: {}", e))?;
        if entry.file_type().is_file() {
            let rel_posix = to_posix_rel(app_dir, entry.path())?;
            files.push((rel_posix, entry.path().to_path_buf()));
        }
    }

    // Sort lexicographically in UTF-8 byte order (ascending).
    files.sort_by(|a, b| a.0.as_bytes().cmp(b.0.as_bytes()));

    let mut hasher = Sha256::new();
    for (rel_path, full_path) in files {
        let bytes = fs::read(&full_path)
            .map_err(|e| format!("Failed to read {}: {}", full_path.display(), e))?;
        hasher.update(rel_path.as_bytes());
        hasher.update([0x00]);
        hasher.update(&bytes);
        hasher.update([0x0A]);
    }

    Ok(hex::encode(hasher.finalize()))
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct RegistryAppRecord {
    pub approved_hash: Option<String>,
    pub permission_level: Option<String>,
}

pub fn read_registry_record(registry_path: &Path, app_id: &str) -> Option<RegistryAppRecord> {
    let raw = fs::read_to_string(registry_path).ok()?;
    let json: Value = serde_json::from_str(&raw).ok()?;
    let app = json.get("apps")?.get(app_id)?;
    Some(RegistryAppRecord {
        approved_hash: app
            .get("approved_hash")
            .and_then(|v| v.as_str())
            .map(String::from),
        permission_level: app
            .get("permission_level")
            .and_then(|v| v.as_str())
            .map(String::from),
    })
}

#[cfg_attr(not(test), allow(dead_code))]
pub fn read_approved_hash(registry_path: &Path, app_id: &str) -> Option<String> {
    read_registry_record(registry_path, app_id).and_then(|r| r.approved_hash)
}

fn permission_rank(level: &str) -> u8 {
    match level.trim() {
        "L2" => 2,
        "L1" => 1,
        _ => 0,
    }
}

pub fn strictest_permission_level(
    registry_level: Option<&str>,
    manifest_level: &str,
) -> &'static str {
    let r = registry_level.map(permission_rank).unwrap_or(0);
    let m = permission_rank(manifest_level);
    match r.max(m) {
        2 => "L2",
        1 => "L1",
        _ => "L0",
    }
}

pub fn requires_hash_guard(
    registry_record: Option<&RegistryAppRecord>,
    manifest_level: &str,
    effective_tier: &str,
) -> bool {
    let reg_level = registry_record.and_then(|r| r.permission_level.as_deref());
    let strictest = strictest_permission_level(reg_level, manifest_level);
    strictest != "L0" || effective_tier == "sidecar"
}

pub fn write_approved_hash(
    registry_path: &Path,
    app_id: &str,
    approved_hash: &str,
) -> Result<(), String> {
    let mut root: Value = if registry_path.is_file() {
        let raw = fs::read_to_string(registry_path)
            .map_err(|e| format!("Failed to read registry {}: {}", registry_path.display(), e))?;
        serde_json::from_str(&raw)
            .map_err(|e| format!("Failed to parse registry {}: {}", registry_path.display(), e))?
    } else {
        let mut obj = Map::new();
        obj.insert("schema_version".to_string(), Value::String("1.0".to_string()));
        obj.insert("apps".to_string(), Value::Object(Map::new()));
        Value::Object(obj)
    };

    if root.get("apps").and_then(|v| v.as_object()).is_none() {
        if let Some(obj) = root.as_object_mut() {
            obj.insert("apps".to_string(), Value::Object(Map::new()));
        }
    }

    if let Some(apps_obj) = root.get_mut("apps").and_then(|v| v.as_object_mut()) {
        if let Some(app_entry) = apps_obj.get_mut(app_id).and_then(|v| v.as_object_mut()) {
            app_entry.insert(
                "approved_hash".to_string(),
                Value::String(approved_hash.to_string()),
            );
            app_entry.insert(
                "source_hash".to_string(),
                Value::String(approved_hash.to_string()),
            );
        } else {
            let mut new_entry = Map::new();
            new_entry.insert("id".to_string(), Value::String(app_id.to_string()));
            new_entry.insert(
                "source_hash".to_string(),
                Value::String(approved_hash.to_string()),
            );
            new_entry.insert(
                "approved_hash".to_string(),
                Value::String(approved_hash.to_string()),
            );
            apps_obj.insert(app_id.to_string(), Value::Object(new_entry));
        }
    }

    let parent = registry_path
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or_else(|| Path::new("."));
    fs::create_dir_all(parent)
        .map_err(|e| format!("Failed to create registry parent dir: {}", e))?;

    let serialized = serde_json::to_string_pretty(&root)
        .map_err(|e| format!("Failed to serialize registry: {}", e))?;

    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let file_name = registry_path
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("registry.json");
    let tmp_path = parent.join(format!(".{}.tmp.{}.{}", file_name, std::process::id(), nanos));

    let write_res = (|| -> Result<(), String> {
        let mut file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&tmp_path)
            .map_err(|e| format!("Failed to create temp registry {}: {}", tmp_path.display(), e))?;
        file.write_all(serialized.as_bytes())
            .map_err(|e| format!("Failed to write temp registry {}: {}", tmp_path.display(), e))?;
        file.flush()
            .map_err(|e| format!("Failed to flush temp registry {}: {}", tmp_path.display(), e))?;
        file.sync_all()
            .map_err(|e| format!("Failed to sync temp registry {}: {}", tmp_path.display(), e))?;
        drop(file);
        fs::rename(&tmp_path, registry_path)
            .map_err(|e| format!("Failed to rename temp registry to {}: {}", registry_path.display(), e))?;
        Ok(())
    })();

    if write_res.is_err() {
        let _ = fs::remove_file(&tmp_path);
    }
    write_res
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn make_temp_dir(label: &str) -> std::path::PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let p = std::env::temp_dir().join(format!("desk_runtime_test_{}_{}", label, nanos));
        fs::create_dir_all(&p).unwrap();
        p
    }

    #[test]
    fn test_deterministic_hash_matches_spec() {
        let dir = make_temp_dir("hash_spec");
        fs::create_dir_all(dir.join("ui")).unwrap();
        fs::create_dir_all(dir.join(".git")).unwrap();
        fs::create_dir_all(dir.join("__pycache__")).unwrap();
        fs::create_dir_all(dir.join("node_modules")).unwrap();
        fs::create_dir_all(dir.join("target")).unwrap();

        fs::write(dir.join("manifest.json"), b"{\"id\":\"a\"}").unwrap();
        fs::write(dir.join("ui/index.html"), b"<h1>hi</h1>").unwrap();
        // Ignored artifacts:
        fs::write(dir.join(".DS_Store"), b"junk").unwrap();
        fs::write(dir.join(".git/HEAD"), b"ref: refs/heads/main").unwrap();
        fs::write(dir.join("__pycache__/a.pyc"), b"pyc").unwrap();
        fs::write(dir.join("node_modules/pkg.js"), b"js").unwrap();
        fs::write(dir.join("target/bin"), b"bin").unwrap();
        fs::write(dir.join("mod.pyc"), b"pyc").unwrap();
        fs::write(dir.join("mod.pyo"), b"pyo").unwrap();

        let got = compute_app_hash(&dir).unwrap();

        // Compute expected manually in UTF-8 order: "manifest.json", then "ui/index.html"
        let mut h = Sha256::new();
        h.update(b"manifest.json");
        h.update([0x00]);
        h.update(b"{\"id\":\"a\"}");
        h.update([0x0A]);
        h.update(b"ui/index.html");
        h.update([0x00]);
        h.update(b"<h1>hi</h1>");
        h.update([0x0A]);
        let expected = hex::encode(h.finalize());

        assert_eq!(got, expected);
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn test_hidden_parent_dir_not_skipped() {
        let parent = make_temp_dir(".desk-apps-hidden-parent");
        let app_dir = parent.join("app");
        fs::create_dir_all(&app_dir).unwrap();
        fs::write(app_dir.join("manifest.json"), b"{}").unwrap();

        let h1 = compute_app_hash(&app_dir).unwrap();
        let mut h = Sha256::new();
        h.update(b"manifest.json\x00{}\x0A");
        assert_eq!(h1, hex::encode(h.finalize()));
        let _ = fs::remove_dir_all(&parent);
    }

    #[test]
    fn test_registry_read_write_roundtrip() {
        let dir = make_temp_dir("reg");
        let reg = dir.join("registry.json");
        assert_eq!(read_approved_hash(&reg, "demo"), None);
        write_approved_hash(&reg, "demo", "abc123").unwrap();
        assert_eq!(read_approved_hash(&reg, "demo"), Some("abc123".to_string()));
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn test_stricter_registry_level_requires_hash_guard() {
        let dir = make_temp_dir("stricter");
        let reg = dir.join("registry.json");
        fs::write(
            &reg,
            r#"{
  "schema_version": "1.0",
  "apps": {
    "demo": {
      "id": "demo",
      "permission_level": "L2",
      "approved_hash": "deadbeef"
    }
  }
}"#,
        )
        .unwrap();

        let rec = read_registry_record(&reg, "demo").unwrap();
        assert_eq!(rec.permission_level.as_deref(), Some("L2"));
        assert_eq!(rec.approved_hash.as_deref(), Some("deadbeef"));

        // Tampering manifest.json down from L2 -> L0 must NOT bypass Hash Guard
        assert_eq!(
            strictest_permission_level(rec.permission_level.as_deref(), "L0"),
            "L2"
        );
        assert!(requires_hash_guard(Some(&rec), "L0", "instant"));

        // Sidecar tier always requires Hash Guard even when both levels are L0
        let l0_rec = RegistryAppRecord {
            approved_hash: Some("aaa".into()),
            permission_level: Some("L0".into()),
        };
        assert!(!requires_hash_guard(Some(&l0_rec), "L0", "instant"));
        assert!(requires_hash_guard(Some(&l0_rec), "L0", "sidecar"));
        assert!(requires_hash_guard(None, "L0", "sidecar"));
        assert!(!requires_hash_guard(None, "L0", "instant"));

        // Atomic write updates hash without stripping registry permission_level
        write_approved_hash(&reg, "demo", "cafebabe").unwrap();
        let rec_after = read_registry_record(&reg, "demo").unwrap();
        assert_eq!(rec_after.permission_level.as_deref(), Some("L2"));
        assert_eq!(rec_after.approved_hash.as_deref(), Some("cafebabe"));

        let _ = fs::remove_dir_all(&dir);
    }
}
