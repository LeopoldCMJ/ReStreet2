//! Native controller input for the launcher, independent of the webview and the game's SDL.
use gilrs::{Axis, Button, Gilrs};
use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Duration;
use tauri::ipc::Channel;

// Valve's virtual pad on Linux, distinct from the Deck itself (28de:1205).
type Device = (u16, u16);
const STEAM_PAD: Device = (0x28de, 0x11ff);

#[derive(Clone, Copy, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Source {
    Steam,
    Direct,
    Mixed,
    #[default]
    #[serde(other)]
    Auto,
}

impl Source {
    pub fn name(self) -> &'static str {
        match self {
            Self::Auto => "auto",
            Self::Steam => "steam",
            Self::Direct => "direct",
            Self::Mixed => "mixed",
        }
    }

    fn accepts(self, is_steam: bool) -> bool {
        self == Self::Mixed || (self == Self::Steam) == is_steam
    }
}

// gilrs sees Linux input devices independently of SDL. Apply the same device
// lists Steam supplies to the game, including SDL's @file form.
fn device_list(value: &str) -> Vec<Device> {
    let file;
    let list = if let Some(path) = value.strip_prefix('@') {
        file = std::fs::read_to_string(path).unwrap_or_default();
        file.as_str()
    } else {
        value
    };
    let hex = |s: &str| u16::from_str_radix(s.trim().trim_start_matches("0x").trim_start_matches("0X"), 16).ok();
    list.split([',', '\n'])
        .filter_map(|pair| {
            let (vendor, product) = pair.split_once('/')?;
            Some((hex(vendor)?, hex(product)?))
        })
        .collect()
}

#[derive(Default)]
struct Filters {
    steam_enabled: bool,
    ignore: Vec<Device>,
    only: Vec<Device>,
}

impl Filters {
    fn from_env() -> Self {
        let env = |name| std::env::var(name).unwrap_or_default();
        let steam_enabled = match env("SDL_GAMECONTROLLER_ALLOW_STEAM_VIRTUAL_GAMEPAD")
            .to_ascii_lowercase()
            .as_str()
        {
            "" => !env("SteamAppId").is_empty() || !env("SteamGameId").is_empty(),
            "0" | "false" => false,
            _ => true,
        };
        Self {
            steam_enabled,
            ignore: device_list(&env("SDL_GAMECONTROLLER_IGNORE_DEVICES")),
            only: device_list(&env("SDL_GAMECONTROLLER_IGNORE_DEVICES_EXCEPT")),
        }
    }

    fn visible(&self, id: Device, mode: Source) -> bool {
        if id == STEAM_PAD {
            self.steam_enabled || matches!(mode, Source::Steam | Source::Mixed)
        } else if self.only.is_empty() {
            !self.ignore.contains(&id)
        } else {
            self.only.contains(&id)
        }
    }

    fn route(&self, mode: Source, steam: bool, direct: bool) -> Source {
        match mode {
            Source::Auto if steam => Source::Steam,
            Source::Auto => Source::Direct,
            // A missing manual source must not lock a player out of the
            // launcher. The game still uses exactly the selected source.
            Source::Steam if !steam && direct => Source::Direct,
            Source::Direct if !direct && steam => Source::Steam,
            _ => mode,
        }
    }
}

#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct Input {
    connected: bool,
    source: Source,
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

fn read(pads: &Gilrs, last: &Input, filters: &Filters, mode: Source) -> Input {
    let devices = || {
        pads.gamepads().filter_map(|(_, pad)| {
            let id = (pad.vendor_id().unwrap_or_default(), pad.product_id().unwrap_or_default());
            (!cfg!(target_os = "linux") || filters.visible(id, mode)).then_some((id == STEAM_PAD, pad))
        })
    };
    let source = if cfg!(target_os = "linux") {
        filters.route(mode, devices().any(|(steam, _)| steam), devices().any(|(steam, _)| !steam))
    } else {
        Source::Mixed
    };
    let mut keys = Input {
        source,
        ..Input::default()
    };
    for (steam, pad) in devices() {
        if !source.accepts(steam) {
            continue;
        }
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
pub fn watch_controllers(state: tauri::State<'_, crate::commands::AppState>, on_event: Channel<Input>) -> Result<(), String> {
    let settings = state.settings.clone();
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
            let filters = Filters::from_env();
            let mut last = Input::default();
            while pads.next_event().is_some() {}
            while SUBSCRIPTION.load(Ordering::Relaxed) == id {
                let mode = settings.lock().unwrap().controller_source;
                let keys = read(&pads, &last, &filters, mode);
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
    fn linux_sources_and_steam_filters() {
        use Source::*;
        let deck = (0x28de, 0x1205);
        let xbox = (0x045e, 0x028e);
        let mut filters = Filters::default();
        assert!(!filters.visible(STEAM_PAD, Auto));
        assert!(filters.visible(STEAM_PAD, Steam));
        filters.steam_enabled = true;
        assert!(filters.visible(STEAM_PAD, Auto));
        assert!(filters.visible(deck, Auto) && filters.visible(xbox, Auto));
        for mode in [Auto, Steam, Direct, Mixed] {
            let route = filters.route(mode, true, true);
            assert_eq!(route.accepts(true), mode != Direct);
            assert_eq!(route.accepts(false), matches!(mode, Direct | Mixed));
        }
        assert_eq!(filters.route(Auto, false, true), Direct);
        assert_eq!(filters.route(Steam, false, true), Direct);
        assert_eq!(filters.route(Direct, true, false), Steam);
        filters.ignore = device_list("0x28DE/0x1205,0x054c/0x09cc,invalid");
        assert!(!filters.visible(deck, Auto) && filters.visible(xbox, Auto));
        filters.only = device_list("0x28de/0x1205");
        assert!(filters.visible(deck, Auto) && !filters.visible(xbox, Auto));
    }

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
