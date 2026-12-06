//! Update offer (goal 8): the latest GitHub release of antpln/ReStreet2, compared with this launcher's version.
//! The launcher never installs anything itself: it shows the release and opens its download link.

use serde::Serialize;
use serde_json::Value;
use std::cmp::Ordering;
use std::time::Duration;

pub const LATEST: &str = "https://api.github.com/repos/antpln/ReStreet2/releases/latest";
pub const RELEASES_PAGE: &str = "https://github.com/antpln/ReStreet2/releases";

#[derive(Debug, Clone, Serialize, Default)]
pub struct UpdateInfo {
    pub current: String,
    pub latest: Option<String>,
    pub newer: bool,
    /// The release page.
    pub url: String,
    /// The package of that release for this system (.dmg, AppImage/.deb, setup .exe/.msi), if it has one.
    pub download_url: Option<String>,
    pub notes: Option<String>,
}

/// (major, minor, patch, pre-release) from "v1.2.3", "1.2", "v1.2.3-beta.1" or "1.2.3+build". None when it is no version.
pub fn parse_version(text: &str) -> Option<(u64, u64, u64, Option<String>)> {
    let t = text.trim().trim_start_matches(['v', 'V']);
    let t = t.split('+').next()?;
    let (core, pre) = match t.split_once('-') {
        Some((c, p)) => (c, Some(p.to_string()).filter(|p| !p.is_empty())),
        None => (t, None),
    };
    let nums: Vec<&str> = core.split('.').collect();
    if nums.is_empty() || nums.len() > 3 || nums[0].is_empty() {
        return None;
    }
    let part = |i: usize| -> Option<u64> { nums.get(i).map_or(Some(0), |p| p.parse().ok()) };
    let (major, minor, patch) = (part(0)?, part(1)?, part(2)?);
    Some((major, minor, patch, pre))
}

/// Semantic-version order; a release sorts after its pre-releases. None when either is no version.
pub fn compare(a: &str, b: &str) -> Option<Ordering> {
    let (a, b) = (parse_version(a)?, parse_version(b)?);
    let core = (a.0, a.1, a.2).cmp(&(b.0, b.1, b.2));
    Some(core.then_with(|| match (&a.3, &b.3) {
        (None, None) => Ordering::Equal,
        (None, Some(_)) => Ordering::Greater,
        (Some(_), None) => Ordering::Less,
        (Some(x), Some(y)) => compare_pre(x, y),
    }))
}

fn compare_pre(a: &str, b: &str) -> Ordering {
    let (mut x, mut y) = (a.split('.'), b.split('.'));
    loop {
        match (x.next(), y.next()) {
            (None, None) => return Ordering::Equal,
            (None, Some(_)) => return Ordering::Less,
            (Some(_), None) => return Ordering::Greater,
            (Some(p), Some(q)) => {
                let o = match (p.parse::<u64>(), q.parse::<u64>()) {
                    (Ok(m), Ok(n)) => m.cmp(&n),
                    (Ok(_), Err(_)) => Ordering::Less,
                    (Err(_), Ok(_)) => Ordering::Greater,
                    _ => p.cmp(q),
                };
                if o != Ordering::Equal {
                    return o;
                }
            }
        }
    }
}

/// The release file for this system: kinds in order of preference, and for Linux and Windows the right processor
/// (Tauri names them ReStreet_0.2.0_amd64.AppImage, ReStreet_0.2.0_x64-setup.exe, ReStreet_0.2.0_aarch64.dmg).
pub fn pick_asset(assets: &[(String, String)], os: &str, arch: &str) -> Option<String> {
    let kinds: &[&str] = match os {
        "macos" => &[".dmg"],
        "windows" => &["-setup.exe", ".msi", ".exe"],
        "linux" => &[".appimage", ".deb"],
        _ => &[],
    };
    let ours: &[&str] = match arch {
        "x86_64" => &["x86_64", "amd64", "x64"],
        "aarch64" => &["aarch64", "arm64"],
        _ => &[],
    };
    let others: Vec<&str> = ["x86_64", "amd64", "x64", "aarch64", "arm64", "i686", "x86"]
        .into_iter()
        .filter(|a| !ours.contains(a))
        .collect();
    // a name for another processor is never ours; a name with no processor in it is
    let fits = |name: &str| {
        let words: Vec<&str> = name.split(|c: char| !c.is_ascii_alphanumeric() && c != '_').flat_map(|w| w.split('_')).collect();
        words.iter().any(|w| ours.contains(w)) || !words.iter().any(|w| others.contains(w))
    };
    kinds.iter().find_map(|kind| {
        assets.iter().find_map(|(name, link)| {
            let lower = name.to_ascii_lowercase();
            (lower.ends_with(kind) && fits(&lower)).then(|| link.clone())
        })
    })
}

/// Reads the release JSON (GitHub REST "get the latest release").
pub fn from_release(current: &str, release: &Value) -> UpdateInfo {
    let latest = release.get("tag_name").and_then(Value::as_str).map(str::to_string);
    let newer = latest.as_deref().and_then(|l| compare(l, current)) == Some(Ordering::Greater);
    let url = release
        .get("html_url")
        .and_then(Value::as_str)
        .filter(|u| u.starts_with("https://github.com/"))
        .unwrap_or(RELEASES_PAGE)
        .to_string();
    let assets: Vec<(String, String)> = release
        .get("assets")
        .and_then(Value::as_array)
        .map(|assets| {
            assets
                .iter()
                .filter_map(|a| {
                    let name = a.get("name").and_then(Value::as_str)?;
                    let link = a.get("browser_download_url").and_then(Value::as_str)?;
                    link.starts_with("https://github.com/").then(|| (name.to_string(), link.to_string()))
                })
                .collect()
        })
        .unwrap_or_default();
    let download_url = pick_asset(&assets, std::env::consts::OS, std::env::consts::ARCH);
    let notes = release.get("body").and_then(Value::as_str).map(|b| b.chars().take(2000).collect());
    UpdateInfo { current: current.to_string(), latest, newer, url, download_url, notes }
}

pub async fn check(current: &str) -> Result<UpdateInfo, String> {
    let client = reqwest::Client::builder()
        .user_agent(concat!("ReStreet-Launcher/", env!("CARGO_PKG_VERSION")))
        .timeout(Duration::from_secs(15))
        .build()
        .map_err(|e| e.to_string())?;
    let resp = client
        .get(LATEST)
        .header("Accept", "application/vnd.github+json")
        .header("X-GitHub-Api-Version", "2022-11-28")
        .send()
        .await
        .map_err(|e| format!("Could not reach GitHub: {e}"))?;
    if resp.status() == reqwest::StatusCode::NOT_FOUND {
        // No release published yet.
        return Ok(UpdateInfo { current: current.to_string(), url: RELEASES_PAGE.to_string(), ..Default::default() });
    }
    let resp = resp.error_for_status().map_err(|e| format!("GitHub answered: {e}"))?;
    let release: Value = resp.json().await.map_err(|e| e.to_string())?;
    Ok(from_release(current, &release))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn versions() {
        assert_eq!(parse_version("v1.2.3"), Some((1, 2, 3, None)));
        assert_eq!(parse_version("1.2"), Some((1, 2, 0, None)));
        assert_eq!(parse_version("v2"), Some((2, 0, 0, None)));
        assert_eq!(parse_version("v1.2.3-beta.1+abc"), Some((1, 2, 3, Some("beta.1".into()))));
        assert_eq!(parse_version("nightly"), None);
        assert_eq!(parse_version("v1.x"), None);
    }

    #[test]
    fn order() {
        use Ordering::*;
        assert_eq!(compare("v0.2.0", "0.1.9"), Some(Greater));
        assert_eq!(compare("v1.0.0", "1.0.0"), Some(Equal));
        assert_eq!(compare("1.0.0", "1.0.0-rc.1"), Some(Greater));
        assert_eq!(compare("1.0.0-rc.2", "1.0.0-rc.10"), Some(Less));
        assert_eq!(compare("1.0.0-alpha", "1.0.0-alpha.1"), Some(Less));
        assert_eq!(compare("1.10.0", "1.9.9"), Some(Greater));
        assert_eq!(compare("latest", "1.0.0"), None);
    }

    #[test]
    fn asset_for_each_system() {
        let a: Vec<(String, String)> = [
            "ReStreet_0.2.0_aarch64.dmg",
            "ReStreet_0.2.0_amd64.AppImage",
            "ReStreet_0.2.0_aarch64.AppImage",
            "ReStreet_0.2.0_amd64.deb",
            "ReStreet_0.2.0_x64-setup.exe",
            "ReStreet_0.2.0_x64_en-US.msi",
        ]
        .iter()
        .map(|n| (n.to_string(), format!("https://github.com/r/{n}")))
        .collect();
        let pick = |os, arch| pick_asset(&a, os, arch).map(|l| l.rsplit('/').next().unwrap().to_string());
        assert_eq!(pick("macos", "aarch64").as_deref(), Some("ReStreet_0.2.0_aarch64.dmg"));
        assert_eq!(pick("linux", "x86_64").as_deref(), Some("ReStreet_0.2.0_amd64.AppImage"));
        assert_eq!(pick("linux", "aarch64").as_deref(), Some("ReStreet_0.2.0_aarch64.AppImage"));
        assert_eq!(pick("windows", "x86_64").as_deref(), Some("ReStreet_0.2.0_x64-setup.exe"));
        assert_eq!(pick("windows", "aarch64"), None);
        assert_eq!(pick("freebsd", "x86_64"), None);
    }

    #[test]
    fn release_json() {
        let r = json!({
            "tag_name": "v0.2.0", "html_url": "https://github.com/antpln/ReStreet2/releases/tag/v0.2.0", "body": "notes",
            "assets": [{"name": "src.zip", "browser_download_url": "https://github.com/x/src.zip"},
                       {"name": "ReStreet-0.2.0.dmg", "browser_download_url": "https://github.com/antpln/ReStreet2/releases/download/v0.2.0/ReStreet-0.2.0.dmg"}]
        });
        let u = from_release("0.1.0", &r);
        assert!(u.newer);
        assert_eq!(u.latest.as_deref(), Some("v0.2.0"));
        if cfg!(target_os = "macos") {
            assert!(u.download_url.unwrap().ends_with(".dmg"));
        }
        assert!(!from_release("0.2.0", &r).newer);
        assert_eq!(from_release("0.1.0", &json!({"html_url": "http://evil"})).url, RELEASES_PAGE);
    }
}
