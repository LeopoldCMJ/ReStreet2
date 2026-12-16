//! Which `restreet` the launcher runs: its own bundled copy, or a runtime chosen with `tools/runtimes.py`
//! (docs/runtime-releases.md). `<data>/runtime.json` names it, `<data>/runtimes/<id>/` holds it and `<data>/build/<id>/` its build.
//!
//! The launcher only reads runtime.json: `tools/runtimes.py` (run from the launcher's own copy, so an old runtime cannot break
//! switching) is the one writer, and only when the player chooses. A launcher update therefore never changes the runtime.
//! A runtime that is not whole (no `restreet` or `versions.json`) is never run: the bundled copy is, as for every install made
//! before runtimes existed.

use crate::platform::Restreet;
use crate::semver;
use serde_json::Value;
use std::path::{Path, PathBuf};

pub const BUNDLED: &str = "bundled";
pub const DEFAULT_CHANNEL: &str = "latest-beta";

/// `bundled`, a release tag (`v0.1.0`, `v0.2.0-beta.1`) or `main-<full commit SHA>`; nothing that could name another folder.
pub fn valid_id(id: &str) -> bool {
    if id == BUNDLED {
        return true;
    }
    if let Some(sha) = id.strip_prefix("main-") {
        return sha.len() == 40 && sha.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b));
    }
    id.strip_prefix('v').and_then(semver::parse).is_some() && !id.contains(['/', '\\']) && !id.contains("..")
}

fn state(data: &Path) -> Option<Value> {
    let v: Value = serde_json::from_str(&std::fs::read_to_string(data.join("runtime.json")).ok()?).ok()?;
    (v.get("schema").and_then(Value::as_u64) == Some(1)).then_some(v)
}

pub fn folder(data: &Path, id: &str) -> PathBuf {
    data.join("runtimes").join(id)
}

/// Whole: the `restreet` command and versions.json are there (tools/runtimes.py renames a runtime in only once it is).
pub fn whole(data: &Path, id: &str) -> bool {
    valid_id(id) && id != BUNDLED && folder(data, id).join("restreet").is_file() && folder(data, id).join("versions.json").is_file()
}

/// The runtime to run: runtime.json's `active` when it is whole, else `bundled`.
pub fn active(data: &Path) -> String {
    state(data)
        .and_then(|s| s.get("active").and_then(Value::as_str).map(str::to_string))
        .filter(|id| whole(data, id))
        .unwrap_or_else(|| BUNDLED.to_string())
}

/// The release channel the player chose (latest-beta when none was).
pub fn channel(data: &Path) -> String {
    state(data)
        .and_then(|s| s.get("channel").and_then(Value::as_str).map(str::to_string))
        .unwrap_or_else(|| DEFAULT_CHANNEL.to_string())
}

/// `restreet` as the platform found it (the bundled copy, or the checkout while developing), moved to the active runtime:
/// its source, and its own build folder (RESTREET_BUILD) so switching back needs no rebuild. RESTREET_RUNTIME_ID tells
/// `restreet status` and `version` which one runs.
pub fn select(base: Restreet, data: &Path) -> Restreet {
    let id = active(data);
    let mut r = base;
    if id != BUNDLED {
        r.source = folder(data, &id);
        r.script = r.source.join("restreet");
        r.env.retain(|(k, _)| k != "RESTREET_BUILD" && k != "RESTREET_EXE");
        r.env_remove.push("RESTREET_EXE".into());
        r.env.push(("RESTREET_BUILD".into(), data.join("build").join(&id).display().to_string()));
    }
    r.env.push(("RESTREET_RUNTIME_ID".into(), id));
    r
}

/// The runtime manager: `tools/runtimes.py` of the launcher's own copy (never of a downloaded runtime).
pub fn manager(base: Restreet) -> Restreet {
    let mut r = base;
    r.script = r.source.join("tools").join("runtimes.py");
    r
}

/// The build folder of what `select` runs (as `restreet` reads it: RESTREET_BUILD, else <data>/build).
pub fn build_dir(r: &Restreet, data: &Path) -> PathBuf {
    r.env
        .iter()
        .rev()
        .find(|(k, _)| k == "RESTREET_BUILD")
        .map(|(_, v)| PathBuf::from(v))
        .or_else(|| std::env::var_os("RESTREET_BUILD").map(PathBuf::from))
        .unwrap_or_else(|| data.join("build"))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("restreet-runtime-test-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    fn base(source: &str) -> Restreet {
        Restreet {
            python: PathBuf::from("/usr/bin/python3"),
            script: PathBuf::from(source).join("restreet"),
            source: PathBuf::from(source),
            bundled: true,
            env: vec![("RESTREET_DATA".into(), "/d".into())],
            env_remove: vec![],
        }
    }

    fn install(data: &Path, id: &str) {
        let at = folder(data, id);
        std::fs::create_dir_all(&at).unwrap();
        std::fs::write(at.join("restreet"), "#!/usr/bin/env python3\n").unwrap();
        std::fs::write(at.join("versions.json"), "{}").unwrap();
    }

    fn env<'a>(r: &'a Restreet, k: &str) -> Option<&'a str> {
        r.env.iter().rev().find(|(n, _)| n == k).map(|(_, v)| v.as_str())
    }

    #[test]
    fn ids() {
        for ok in ["bundled", "v0.1.0", "v0.2.0-beta.1", "main-0123456789abcdef0123456789abcdef01234567"] {
            assert!(valid_id(ok), "{ok}");
        }
        for bad in ["", "v1", "0.1.0", "../x", "v0.1.0/../../x", "main-abc", "main-0123456789ABCDEF0123456789abcdef01234567", "launcher-v0.1.0"] {
            assert!(!valid_id(bad), "{bad}");
        }
    }

    #[test]
    fn a_legacy_install_runs_the_bundled_copy() {
        let data = temp("legacy");
        let r = select(base("/app/restreet"), &data);
        assert_eq!(r.script, PathBuf::from("/app/restreet/restreet"));
        assert_eq!(env(&r, "RESTREET_RUNTIME_ID"), Some("bundled"));
        assert_eq!(env(&r, "RESTREET_BUILD"), None);
        assert_eq!(build_dir(&r, &data), data.join("build"));
        assert_eq!(channel(&data), "latest-beta");
        assert!(!data.join("runtime.json").exists());
        std::fs::write(data.join("runtime.json"), "{broken").unwrap();
        assert_eq!(active(&data), "bundled");
        let _ = std::fs::remove_dir_all(&data);
    }

    #[test]
    fn the_active_runtime_runs_with_its_own_build() {
        let data = temp("active");
        install(&data, "v0.1.0");
        std::fs::write(data.join("runtime.json"), r#"{"schema": 1, "active": "v0.1.0", "channel": "pinned", "pinned": "v0.1.0"}"#).unwrap();
        let r = select(base("/app/restreet"), &data);
        assert_eq!(r.source, folder(&data, "v0.1.0"));
        assert!(r.env_remove.iter().any(|k| k == "RESTREET_EXE"));
        assert_eq!(r.script, folder(&data, "v0.1.0").join("restreet"));
        assert_eq!(env(&r, "RESTREET_RUNTIME_ID"), Some("v0.1.0"));
        assert_eq!(build_dir(&r, &data), data.join("build").join("v0.1.0"));
        assert_eq!(channel(&data), "pinned");
        // the manager is always the launcher's own copy
        assert_eq!(manager(base("/app/restreet")).script, PathBuf::from("/app/restreet/tools/runtimes.py"));
        let _ = std::fs::remove_dir_all(&data);
    }

    #[test]
    fn a_half_made_or_foreign_runtime_is_never_run() {
        let data = temp("partial");
        std::fs::create_dir_all(folder(&data, "v0.2.0")).unwrap(); // a folder without restreet / versions.json
        std::fs::write(data.join("runtime.json"), r#"{"schema": 1, "active": "v0.2.0"}"#).unwrap();
        assert_eq!(active(&data), "bundled");
        std::fs::write(data.join("runtime.json"), r#"{"schema": 1, "active": "../../etc"}"#).unwrap();
        assert_eq!(active(&data), "bundled");
        std::fs::write(data.join("runtime.json"), r#"{"schema": 2, "active": "v0.2.0"}"#).unwrap();
        install(&data, "v0.2.0");
        assert_eq!(active(&data), "bundled"); // a schema this launcher does not know
        let _ = std::fs::remove_dir_all(&data);
    }

    #[test]
    fn a_launcher_update_keeps_the_selected_runtime() {
        let data = temp("update");
        install(&data, "v0.1.0");
        let text = r#"{"schema": 1, "active": "v0.1.0", "channel": "pinned", "pinned": "v0.1.0", "previous": "bundled"}"#;
        std::fs::write(data.join("runtime.json"), text).unwrap();
        // the old launcher's bundled copy, then the new one's: the same runtime, and runtime.json untouched
        for bundle in ["/old-app/restreet", "/new-app/restreet"] {
            assert_eq!(select(base(bundle), &data).source, folder(&data, "v0.1.0"));
        }
        assert_eq!(std::fs::read_to_string(data.join("runtime.json")).unwrap(), text);
        let _ = std::fs::remove_dir_all(&data);
    }
}
