use crate::manifest::Manifest;
use std::fs;
use std::net::TcpListener;
#[cfg(unix)]
use std::os::unix::process::CommandExt;
use std::path::{Component, Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

pub struct SidecarProcess {
    pub base_url: String,
    pub token: String,
    child: Mutex<Option<Child>>,
}

pub fn resolve_sidecar_entry(app_dir: &Path, raw_entry: &str) -> Result<PathBuf, String> {
    let entry_rel = if raw_entry.trim().is_empty() {
        "backend/main.py"
    } else {
        raw_entry.trim()
    };

    let rel_path = Path::new(entry_rel);
    if rel_path.as_os_str().is_empty() {
        return Err("Sidecar entry path cannot be empty".to_string());
    }
    for comp in rel_path.components() {
        match comp {
            Component::Normal(_) => {}
            _ => {
                return Err(format!(
                    "Invalid sidecar.entry path (non-normal path component rejected): {}",
                    entry_rel
                ));
            }
        }
    }

    let canonical_app = fs::canonicalize(app_dir)
        .map_err(|e| format!("Failed to canonicalize app directory {}: {}", app_dir.display(), e))?;
    let candidate = canonical_app.join(rel_path);
    if !candidate.exists() {
        return Err(format!(
            "Sidecar entry script not found: {}",
            candidate.display()
        ));
    }

    let canonical_entry = fs::canonicalize(&candidate).map_err(|e| {
        format!(
            "Failed to canonicalize sidecar entry {}: {}",
            candidate.display(),
            e
        )
    })?;
    if !canonical_entry.starts_with(&canonical_app) || !canonical_entry.is_file() {
        return Err(format!(
            "Sidecar entry escapes app directory or is not a file: {}",
            entry_rel
        ));
    }

    Ok(canonical_entry)
}

fn generate_sidecar_token() -> Result<String, String> {
    let mut buf = [0u8; 32];
    getrandom::getrandom(&mut buf)
        .map_err(|e| format!("Failed to generate sidecar token: {}", e))?;
    Ok(hex::encode(buf))
}

impl SidecarProcess {
    pub fn spawn_and_wait(
        app_dir: &Path,
        data_dir: &Path,
        desk_apps_home: &Path,
        bridge_url: &str,
        manifest: &Manifest,
    ) -> Result<Self, String> {
        let listener = TcpListener::bind("127.0.0.1:0")
            .map_err(|e| format!("Failed to allocate ephemeral port for sidecar: {}", e))?;
        let port = listener
            .local_addr()
            .map_err(|e| format!("Failed to read ephemeral port: {}", e))?
            .port();
        drop(listener);

        let entry_abs = resolve_sidecar_entry(app_dir, &manifest.sidecar.entry)?;
        let entry_content = fs::read_to_string(&entry_abs)
            .map_err(|e| format!("Failed to read sidecar entry {}: {}", entry_abs.display(), e))?;
        let is_pep723_script = entry_content
            .trim_start_matches('\u{feff}')
            .starts_with("# /// script");

        let token = generate_sidecar_token()?;
        let venv_dir = data_dir.join("sidecar-venv");

        let mut cmd = Command::new("uv");
        cmd.arg("run");

        if is_pep723_script {
            cmd.arg("--no-config").arg("--script").arg(&entry_abs);
        } else {
            let backend_dir = app_dir.join("backend");
            let pyproject_src = backend_dir.join("pyproject.toml");
            let requirements_src = backend_dir.join("requirements.txt");

            if pyproject_src.is_file() {
                let project_dir = data_dir.join("sidecar-project");
                fs::create_dir_all(&project_dir).map_err(|e| {
                    format!(
                        "Failed to create sidecar project dir {}: {}",
                        project_dir.display(),
                        e
                    )
                })?;
                fs::copy(&pyproject_src, project_dir.join("pyproject.toml")).map_err(|e| {
                    format!(
                        "Failed to copy {} into {}: {}",
                        pyproject_src.display(),
                        project_dir.display(),
                        e
                    )
                })?;
                let lock_src = backend_dir.join("uv.lock");
                let lock_dst = project_dir.join("uv.lock");
                if lock_src.is_file() {
                    fs::copy(&lock_src, &lock_dst).map_err(|e| {
                        format!(
                            "Failed to copy {} into {}: {}",
                            lock_src.display(),
                            project_dir.display(),
                            e
                        )
                    })?;
                } else if lock_dst.exists() {
                    let _ = fs::remove_file(&lock_dst);
                }

                cmd.arg("--project")
                    .arg(&project_dir)
                    .arg("python")
                    .arg(&entry_abs);
            } else if requirements_src.is_file() {
                cmd.arg("--no-project")
                    .arg("--with-requirements")
                    .arg(&requirements_src)
                    .arg("python")
                    .arg(&entry_abs);
            } else {
                cmd.arg("--no-project").arg("python").arg(&entry_abs);
            }
        }

        cmd.arg("--port")
            .arg(port.to_string())
            .arg("--data-dir")
            .arg(data_dir)
            .current_dir(data_dir)
            .env("PYTHONDONTWRITEBYTECODE", "1")
            .env("UV_PROJECT_ENVIRONMENT", &venv_dir)
            .env("DESK_APP_PORT", port.to_string())
            .env("DESK_APP_DATA_DIR", data_dir)
            .env("DESK_APP_ID", &manifest.id)
            .env("DESK_APPS_HOME", desk_apps_home)
            .env("DESK_APPS_BRIDGE_URL", bridge_url)
            .env("DESK_APP_SIDECAR_TOKEN", &token)
            .stdin(Stdio::piped())
            .stdout(Stdio::inherit())
            .stderr(Stdio::inherit());

        #[cfg(unix)]
        {
            cmd.process_group(0);
        }

        let mut child = cmd.spawn().map_err(|e| {
            format!(
                "Failed to spawn sidecar via `uv run` ({}): {}",
                entry_abs.display(),
                e
            )
        })?;

        let base_url = format!("http://127.0.0.1:{}", port);
        let health_path = if manifest.sidecar.health_path.starts_with('/') {
            manifest.sidecar.health_path.clone()
        } else {
            format!("/{}", manifest.sidecar.health_path)
        };
        let health_url = format!("{}{}", base_url, health_path);
        let timeout = Duration::from_millis(manifest.sidecar.startup_timeout_ms.max(500));
        let deadline = Instant::now() + timeout;

        let client = reqwest::Client::builder()
            .timeout(Duration::from_millis(500))
            .build()
            .map_err(|e| format!("Failed to build HTTP client for sidecar healthcheck: {}", e))?;

        let mut healthy = false;
        while Instant::now() < deadline {
            if let Ok(Some(status)) = child.try_wait() {
                return Err(format!(
                    "Sidecar process exited prematurely with status {} while waiting for {}",
                    status, health_url
                ));
            }

            let ok = tauri::async_runtime::block_on(async {
                match client.get(&health_url).send().await {
                    Ok(resp) => resp.status().is_success(),
                    Err(_) => false,
                }
            });

            if ok {
                healthy = true;
                break;
            }
            std::thread::sleep(Duration::from_millis(120));
        }

        if !healthy {
            terminate_child(&mut child);
            return Err(format!(
                "Sidecar failed healthcheck at {} within {}ms",
                health_url, timeout.as_millis()
            ));
        }

        Ok(Self {
            base_url,
            token,
            child: Mutex::new(Some(child)),
        })
    }

    pub fn shutdown(&self) {
        if let Ok(mut guard) = self.child.lock() {
            if let Some(mut child) = guard.take() {
                terminate_child(&mut child);
            }
        }
    }
}

impl Drop for SidecarProcess {
    fn drop(&mut self) {
        self.shutdown();
    }
}

fn terminate_child(child: &mut Child) {
    if let Ok(Some(_)) = child.try_wait() {
        return;
    }

    #[cfg(unix)]
    {
        let pgid = -(child.id() as libc::pid_t);
        unsafe {
            libc::kill(pgid, libc::SIGTERM);
        }

        let wait_until = Instant::now() + Duration::from_millis(1200);
        while Instant::now() < wait_until {
            if let Ok(Some(_)) = child.try_wait() {
                return;
            }
            std::thread::sleep(Duration::from_millis(50));
        }

        unsafe {
            libc::kill(pgid, libc::SIGKILL);
        }
    }

    let _ = child.kill();
    let _ = child.wait();
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::UNIX_EPOCH;

    fn make_temp_dir(label: &str) -> PathBuf {
        let nanos = std::time::SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let p = std::env::temp_dir().join(format!("desk_sidecar_test_{}_{}", label, nanos));
        fs::create_dir_all(&p).unwrap();
        p
    }

    #[test]
    fn test_sidecar_entry_rejects_traversal_and_absolute() {
        let app_dir = make_temp_dir("entry");
        fs::create_dir_all(app_dir.join("backend")).unwrap();
        fs::write(app_dir.join("backend/main.py"), b"print('ok')").unwrap();

        assert!(resolve_sidecar_entry(&app_dir, "../escape.py").is_err());
        assert!(resolve_sidecar_entry(&app_dir, "backend/../../escape.py").is_err());
        assert!(resolve_sidecar_entry(&app_dir, "/etc/passwd").is_err());
        assert!(resolve_sidecar_entry(&app_dir, "./backend/main.py").is_err());

        let resolved = resolve_sidecar_entry(&app_dir, "backend/main.py").unwrap();
        assert_eq!(
            resolved,
            fs::canonicalize(app_dir.join("backend/main.py")).unwrap()
        );

        let default_resolved = resolve_sidecar_entry(&app_dir, "").unwrap();
        assert_eq!(default_resolved, resolved);

        let _ = fs::remove_dir_all(&app_dir);
    }

    #[cfg(unix)]
    #[test]
    fn test_sidecar_entry_rejects_symlink_escape() {
        use std::os::unix::fs::symlink;
        let app_dir = make_temp_dir("sym_app");
        let outside_dir = make_temp_dir("sym_outside");
        fs::create_dir_all(app_dir.join("backend")).unwrap();
        fs::write(outside_dir.join("evil.py"), b"print('evil')").unwrap();
        symlink(outside_dir.join("evil.py"), app_dir.join("backend/link.py")).unwrap();

        assert!(resolve_sidecar_entry(&app_dir, "backend/link.py").is_err());

        let _ = fs::remove_dir_all(&app_dir);
        let _ = fs::remove_dir_all(&outside_dir);
    }

    #[test]
    fn test_generate_sidecar_token_is_64_hex() {
        let t1 = generate_sidecar_token().unwrap();
        let t2 = generate_sidecar_token().unwrap();
        assert_eq!(t1.len(), 64);
        assert_eq!(t2.len(), 64);
        assert_ne!(t1, t2);
        assert!(t1.chars().all(|c| c.is_ascii_hexdigit()));
    }
}
