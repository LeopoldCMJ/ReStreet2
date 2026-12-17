//! Native controller input for the launcher, independent of the webview and the game's SDL.
use gilrs::{Axis, Button, Gilrs};
use serde::Serialize;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Duration;
use tauri::ipc::Channel;

#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct Input {
    connected: bool,
    up: bool,
    down: bool,
    left: bool,
    right: bool,
    accept: bool,
    back: bool,
    start: bool,
    next: bool,
    previous: bool,
}

// Combine the D-pad and stick by position, keeping a dead zone between press and release.
fn direction(value: f32, held: bool) -> bool {
    value > if held { 0.35 } else { 0.6 }
}

fn read(pads: &Gilrs, last: &Input) -> Input {
    let mut keys = Input::default();
    for (_, pad) in pads.gamepads() {
        keys.connected = true;
        let x = pad.value(Axis::LeftStickX);
        let y = pad.value(Axis::LeftStickY);
        keys.up |= pad.is_pressed(Button::DPadUp) || direction(y, last.up);
        keys.down |= pad.is_pressed(Button::DPadDown) || direction(-y, last.down);
        keys.left |= pad.is_pressed(Button::DPadLeft) || direction(-x, last.left);
        keys.right |= pad.is_pressed(Button::DPadRight) || direction(x, last.right);
        keys.accept |= pad.is_pressed(Button::South);
        keys.back |= pad.is_pressed(Button::East);
        keys.start |= pad.is_pressed(Button::Start);
        keys.previous |= pad.is_pressed(Button::LeftTrigger);
        keys.next |= pad.is_pressed(Button::RightTrigger);
    }
    keys
}

// A webview reload replaces the previous subscription. Send changes only, never raw device
// identifiers. No controller is grabbed exclusively, so the game can open it as usual.
#[tauri::command]
pub fn watch_controllers(on_event: Channel<Input>) -> Result<(), String> {
    static SUBSCRIPTION: AtomicUsize = AtomicUsize::new(0);
    let id = SUBSCRIPTION.fetch_add(1, Ordering::Relaxed) + 1;
    std::thread::Builder::new()
        .name("launcher controllers".into())
        .spawn(move || {
            let mut pads = match Gilrs::new() {
                Ok(pads) => pads,
                Err(e) => {
                    eprintln!("Controller input unavailable: {e}");
                    return;
                }
            };
            let mut last = Input::default();
            while pads.next_event().is_some() {}
            while SUBSCRIPTION.load(Ordering::Relaxed) == id {
                let keys = read(&pads, &last);
                if keys != last {
                    if on_event.send(keys.clone()).is_err() {
                        break;
                    }
                    last = keys;
                }
                pads.inc();
                // Wake for each transition, even a short tap. The timeout lets an
                // idle reader notice a webview reload without polling at frame rate.
                pads.next_event_blocking(Some(Duration::from_millis(250)));
            }
        })
        .map(|_| ())
        .map_err(|e| e.to_string())
}

#[derive(Serialize)]
pub struct Entry {
    label: String,
    path: String,
    folder: bool,
}

fn entry(path: &Path, label: &str, folder: bool) -> Option<Entry> {
    Some(Entry {
        label: label.to_owned(),
        path: path.to_str()?.to_owned(),
        folder,
    })
}

fn contents(dir: &Path, kind: &str) -> Result<Vec<Entry>, String> {
    if !dir.is_absolute() || !matches!(kind, "iso" | "zip" | "folder") {
        return Err("Choose a local folder.".into());
    }
    let mut entries = Vec::new();
    for item in std::fs::read_dir(dir).map_err(|e| e.to_string())?.flatten() {
        let path = item.path();
        let folder = path.is_dir();
        if !folder && (kind == "folder" || !path.extension().is_some_and(|ext| ext.eq_ignore_ascii_case(kind)) || !path.is_file())
        {
            continue;
        }
        if let Some(label) = path.file_name().and_then(|n| n.to_str()) {
            entries.extend(entry(&path, label, folder));
        }
    }
    entries.sort_by_cached_key(|e| (e.label.starts_with('.'), e.folder, e.label.to_lowercase()));
    Ok(entries)
}

// The system file chooser may require a mouse under Gamescope. List one directory at a
// time for the controller picker. Selecting a file still goes through normal setup checks.
#[tauri::command]
pub async fn browse_files(app: tauri::AppHandle, kind: String, path: Option<PathBuf>) -> Result<Vec<Entry>, String> {
    use tauri::Manager;
    if let Some(dir) = path {
        return tauri::async_runtime::spawn_blocking(move || contents(&dir, &kind))
            .await
            .map_err(|e| e.to_string())?;
    }
    let mut roots = Vec::new();
    let mut add = |path: PathBuf, title: &str| {
        if path.is_dir() {
            roots.extend(entry(&path, title, true));
        }
    };
    if let Ok(home) = app.path().home_dir() {
        add(home, "Home");
    }
    if let Ok(downloads) = app.path().download_dir() {
        add(downloads, "Downloads");
    }
    #[cfg(target_os = "linux")]
    for path in ["/run/media", "/media", "/mnt"] {
        add(path.into(), path);
    }
    #[cfg(target_os = "macos")]
    add("/Volumes".into(), "Volumes");
    #[cfg(unix)]
    add("/".into(), "File system");
    #[cfg(windows)]
    for drive in 'C'..='Z' {
        let label = format!("{drive}:\\");
        add(PathBuf::from(&label), &label);
    }
    Ok(roots)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stick_thresholds() {
        assert!(!direction(0.5, false));
        assert!(direction(0.65, false));
        assert!(direction(0.5, true));
        assert!(!direction(0.1, true));
        assert!(!direction(-1.0, true));
    }

    #[test]
    fn picker_filters_files_and_keeps_folders() {
        let root = std::env::temp_dir().join(format!("launcher-picker-{}", std::process::id()));
        std::fs::create_dir_all(root.join("Games")).unwrap();
        for name in ["disc image.ISO", "mod.ZiP", "other.txt"] {
            std::fs::write(root.join(name), b"").unwrap();
        }
        let labels = |kind| {
            contents(&root, kind)
                .unwrap()
                .into_iter()
                .map(|e| e.label)
                .collect::<Vec<_>>()
        };
        assert_eq!(labels("iso"), ["disc image.ISO", "Games"]);
        assert_eq!(labels("zip"), ["mod.ZiP", "Games"]);
        assert_eq!(labels("folder"), ["Games"]);
        assert!(contents(Path::new("relative"), "iso").is_err());
        assert!(contents(&root, "txt").is_err());
        std::fs::remove_dir_all(root).unwrap();
    }
}
