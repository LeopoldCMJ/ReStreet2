//! The commands the page calls (`window.__TAURI__.core.invoke(name, args)`).
//!
//! Every one of them drives the `restreet` command through `protocol.rs` or asks `platform` for something;
//! none of them knows anything about the game. Long commands take a `Channel` (`onEvent` in JS) and stream
//! the `restreet` events to it in the command's own shape (`{"event": "stage", ...}`).

use crate::platform::{Host, HostInfo, Restreet};
use crate::protocol::{self, Current, Event, LogRing, Outcome, Runner, VersionInfo};
use crate::runtime;
use crate::settings::Settings;
use crate::update::{self, UpdateInfo};
use serde::Serialize;
use serde_json::{json, Value};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tauri::ipc::Channel;
use tauri::{AppHandle, State};
use tauri_plugin_clipboard_manager::ClipboardExt;
use tauri_plugin_dialog::DialogExt;

pub struct AppState {
    pub host: Arc<dyn Host>,
    pub ring: Mutex<LogRing>,
    pub current: Mutex<Option<Current>>,
    pub last_log: Mutex<Option<PathBuf>>,
    /// One `restreet` run at a time; others wait their turn.
    pub job: tokio::sync::Mutex<()>,
    pub settings: Arc<Mutex<Settings>>,
    /// The `version --json` result, read once.
    pub version: Mutex<Option<Value>>,
    /// The last `mods --json` list (diagnostics use it without running anything).
    pub mods: Mutex<Option<Value>>,
    pub stop_waiting: AtomicBool,
}

impl AppState {
    pub fn new(host: Arc<dyn Host>) -> Self {
        let settings = Settings::load(&host.data_dir());
        AppState {
            host,
            ring: Mutex::new(LogRing::new(2000)),
            current: Mutex::new(None),
            last_log: Mutex::new(None),
            job: tokio::sync::Mutex::new(()),
            settings: Arc::new(Mutex::new(settings)),
            version: Mutex::new(None),
            mods: Mutex::new(None),
            stop_waiting: AtomicBool::new(false),
        }
    }

    fn runner(&self) -> Runner<'_> {
        Runner { host: self.host.as_ref(), ring: &self.ring, current: &self.current, last_log: &self.last_log }
    }

    /// The `restreet` to run: the active runtime (runtime.rs), else the bundled copy.
    fn restreet(&self) -> Result<Restreet, String> {
        Ok(runtime::select(self.host.restreet()?, &self.host.data_dir()))
    }

    /// Runs `tools/runtimes.py <args> --json` of the launcher's own copy (waiting for any other run to end first).
    async fn run_manager(&self, args: &[&str], channel: Option<&Channel<Event>>) -> Result<Outcome, String> {
        let manager = runtime::manager(self.host.restreet()?);
        let mut args: Vec<String> = args.iter().map(|s| s.to_string()).collect();
        args.push("--json".into());
        let _turn = self.job.lock().await;
        let sink = |e: Event| {
            if let Some(c) = channel {
                let _ = c.send(e);
            }
        };
        self.runner().run(&manager, &args, &sink).await
    }

    /// Runs `restreet <args>` (waiting for any other run to end first).
    async fn run(&self, args: &[&str], channel: Option<&Channel<Event>>) -> Result<Outcome, String> {
        let _turn = self.job.lock().await;
        let restreet = self.restreet()?;
        let args: Vec<String> = args.iter().map(|s| s.to_string()).collect();
        let sink = |e: Event| {
            if let Some(c) = channel {
                let _ = c.send(e);
            }
        };
        self.runner().run(&restreet, &args, &sink).await
    }

    fn update_settings(&self, f: impl FnOnce(&mut Settings)) -> Result<(), String> {
        let mut s = self.settings.lock().unwrap();
        f(&mut s);
        s.save(&self.host.data_dir())
    }

    /// The `restreet` release this app carries: the `.restreet-tag` file `scripts/stage_restreet.sh` writes
    /// into the bundle, else `version --json` (`version`, or `tag`) while developing from a checkout.
    async fn bundled_tag(&self) -> Option<String> {
        if let Ok(r) = self.restreet() {
            let file = std::fs::read_to_string(r.source.join(".restreet-tag")).ok().map(|t| t.trim().to_string());
            if let Some(tag) = file.filter(|t| !t.is_empty()) {
                return Some(tag);
            }
        }
        let v = self.version_info().await?;
        ["version", "tag"].iter().find_map(|k| v.get(*k).and_then(Value::as_str)).map(str::to_string)
    }

    async fn version_info(&self) -> Option<Value> {
        let cached = self.version.lock().unwrap().clone();
        if cached.is_some() {
            return cached;
        }
        let out = self.run(&["version", "--json"], None).await.ok()?;
        let v = out.result.filter(|_| out.ok)?;
        *self.version.lock().unwrap() = Some(v.clone());
        Some(v)
    }

    /// RESTREET_LAUNCHER_SELF_CHECK: what the app finds on this computer, without the page (CI and support): the
    /// machine, where `restreet` and its Python are, and the `version` and `doctor` results of running it for real.
    pub async fn self_check(&self) -> Value {
        let restreet = self.restreet();
        let version = self.run(&["version", "--json"], None).await;
        let doctor = self.run(&["doctor", "--json"], None).await;
        let outcome = |o: &Result<Outcome, String>| match o {
            Ok(o) => json!({"ok": o.ok, "exit_code": o.exit_code, "result": o.result, "error": o.error.as_ref().map(|e| &e.text), "tail": o.tail}),
            Err(e) => json!({"ok": false, "error": e}),
        };
        json!({
            "host": self.host.info(),
            "data_dir": self.host.data_dir(),
            "restreet": restreet.as_ref().map_err(|e| e.clone()).map(|r| json!({"python": r.python, "script": r.script, "bundled": r.bundled})).unwrap_or_else(|e| json!({"error": e})),
            "tag": self.bundled_tag().await,
            "version": outcome(&version),
            "versions": version.as_ref().ok().and_then(|o| o.result.as_ref()).map(VersionInfo::from_result),
            "doctor": outcome(&doctor),
        })
    }

    /// When the launcher quits: stop setup, build and the rest (setup resumes later), but leave a game
    /// that is being played running.
    pub fn kill_running(&self) {
        self.stop_waiting.store(true, Ordering::SeqCst);
        // a match in its window outlives the launcher; the save card and warm-up before it do not
        let playing = self.current.lock().unwrap().as_ref().is_some_and(|c| c.cmd == "play" && c.game_open.load(Ordering::SeqCst));
        if !playing {
            protocol::cancel(self.host.as_ref(), &self.current);
        }
    }
}

type Res<T> = Result<T, String>;

fn home_relative(path: &str) -> String {
    match std::env::var("HOME").or_else(|_| std::env::var("USERPROFILE")) {
        Ok(home) if !home.is_empty() && path.starts_with(&home) => format!("~{}", &path[home.len()..]),
        _ => path.to_string(),
    }
}

// ---------------------------------------------------------------------------------------------------------
// App and system check

#[derive(Serialize)]
pub struct AppInfo {
    launcher_version: String,
    data_dir: String,
    host: HostInfo,
    bundled: bool,
    source: Option<String>,
    restreet_problem: Option<String>,
    /// What `restreet version --json` reported (components, formats, protocol), once the launcher has asked it.
    restreet_versions: Option<VersionInfo>,
    /// The runtime that runs: "bundled", a release tag or main-<SHA> (docs/runtime-releases.md).
    runtime: String,
    settings: Settings,
}

#[tauri::command]
pub fn app_info(app: AppHandle, state: State<'_, AppState>) -> AppInfo {
    let restreet = state.restreet();
    // A previous setup may have lost its build or extracted files. Offer
    // resumable setup instead of repeatedly reporting a crash on Play.
    let mut settings = state.settings.lock().unwrap().clone();
    let data = state.host.data_dir();
    let exe = if cfg!(windows) { "ps2run.exe" } else { "ps2run" };
    let build = match &restreet {
        Ok(r) => runtime::build_dir(r, &data),
        Err(_) => std::env::var_os("RESTREET_BUILD").map(PathBuf::from).unwrap_or_else(|| data.join("build")),
    };
    let game = match (runtime::active(&data).as_str(), std::env::var_os("RESTREET_EXE")) {
        (runtime::BUNDLED, Some(path)) => PathBuf::from(path),
        _ => build.join("game").join(exe),
    };
    settings.setup_done &= game.is_file() && data.join("disc/disc_manifest.tsv").is_file();
    AppInfo {
        launcher_version: app.package_info().version.to_string(),
        data_dir: state.host.data_dir().display().to_string(),
        host: state.host.info(),
        bundled: restreet.as_ref().map(|r| r.bundled).unwrap_or(false),
        source: restreet.as_ref().ok().map(|r| r.source.display().to_string()),
        restreet_problem: restreet.err(),
        restreet_versions: state.version.lock().unwrap().as_ref().map(VersionInfo::from_result),
        runtime: runtime::active(&data),
        settings,
    }
}

#[derive(Serialize, Clone)]
pub struct CheckItem {
    id: String,
    ok: bool,
    label: String,
    /// What the Fix button does: "xcode-select" (install the compiler), or null (no automatic fix).
    fix: Option<String>,
}

#[derive(Serialize)]
pub struct CheckReport {
    ok: bool,
    items: Vec<CheckItem>,
    /// Lines of the doctor's own words (speed hints and such), for the details box.
    notes: Vec<String>,
}

fn item(id: &str, ok: bool, label: &str, fix: Option<&str>) -> CheckItem {
    CheckItem { id: id.into(), ok, label: label.into(), fix: fix.map(str::to_string) }
}

/// `restreet doctor --json`, plus what only the launcher can know (the machine, the app's own files).
#[tauri::command]
pub async fn system_check(state: State<'_, AppState>) -> Res<CheckReport> {
    let mut items = Vec::new();
    let info = state.host.info();
    items.push(item("machine", info.supported, &info.requirement, None));
    if let Err(problem) = state.restreet() {
        items.push(item("restreet", false, &problem, None));
        return Ok(CheckReport { ok: false, items, notes: vec![] });
    }
    let out = state.run(&["doctor", "--json"], None).await?;
    let mut notes = out.tail.clone();
    let listed = out.result.as_ref().and_then(|r| r.get("items")).and_then(Value::as_array).cloned();
    match listed {
        Some(list) => {
            for v in list {
                let get = |k: &str| v.get(k).and_then(Value::as_str).map(str::to_string);
                let Some(id) = get("id") else { continue };
                let ok = v.get("ok").and_then(Value::as_bool).unwrap_or(false);
                items.push(CheckItem { label: get("label").unwrap_or_else(|| id.clone()), id, ok, fix: get("fix") });
            }
        }
        None => {
            // An older `restreet` without `doctor --json`: one line from its exit code and words.
            items.push(item("doctor", out.ok, "Everything the build needs", None));
            if let Some(e) = &out.error {
                notes.push(e.text.clone());
            }
        }
    }
    // The compiler check the launcher can always do itself (macOS), even if the doctor did not list it.
    if let Some((label, fix)) = &info.compiler_fix {
        if !items.iter().any(|i| i.fix.as_deref() == Some(fix.as_str())) && !state.host.compiler_ready() {
            items.push(item("compiler", false, label, Some(fix)));
        }
    }
    let ok = items.iter().all(|i| i.ok);
    if !ok {
        if let Some(hint) = &info.install_hint {
            notes.insert(0, hint.clone());
        }
    }
    Ok(CheckReport { ok, items, notes })
}

/// Opens Apple's installer for the Command Line Tools, then waits (up to an hour) until they are there.
/// Sends `log` events while waiting. Returns whether the compiler is ready.
#[tauri::command]
pub async fn install_compiler(state: State<'_, AppState>, on_event: Channel<Event>) -> Res<bool> {
    if state.host.compiler_ready() {
        return Ok(true);
    }
    state.stop_waiting.store(false, Ordering::SeqCst);
    state.host.start_compiler_install()?;
    let _ = on_event.send(Event::Log {
        level: "info".into(),
        text: "Apple's installer is open: click Install there and accept. This window waits for it.".into(),
    });
    for tick in 0..720u32 {
        tokio::time::sleep(Duration::from_secs(5)).await;
        if state.stop_waiting.load(Ordering::SeqCst) {
            return Ok(false);
        }
        if state.host.compiler_ready() {
            return Ok(true);
        }
        if tick % 12 == 11 {
            let _ = on_event.send(Event::Log { level: "info".into(), text: format!("Still installing ({} min)...", (tick + 1) / 12) });
        }
    }
    Ok(state.host.compiler_ready())
}

// ---------------------------------------------------------------------------------------------------------
// Disc and setup

/// The native file picker, for `.iso` files. None when the player cancels.
#[tauri::command]
pub async fn choose_disc(app: AppHandle) -> Res<Option<String>> {
    let (tx, rx) = tokio::sync::oneshot::channel();
    app.dialog()
        .file()
        .set_title("Choose your FIFA Street 2 disc image (SLES-53797)")
        .add_filter("Disc image", &["iso"])
        .pick_file(move |picked| {
            let _ = tx.send(picked);
        });
    let picked = rx.await.map_err(|e| e.to_string())?;
    Ok(picked.and_then(|p| p.into_path().ok()).map(|p| p.display().to_string()))
}

/// `restreet check-disc ISO --json`. Remembers the disc when it is the right one.
#[tauri::command]
pub async fn check_disc(state: State<'_, AppState>, path: String, on_event: Channel<Event>) -> Res<Outcome> {
    let out = state.run(&["check-disc", path.as_str(), "--json"], Some(&on_event)).await?;
    if out.ok {
        state.update_settings(|s| s.disc = Some(path.clone()))?;
    }
    Ok(out)
}

/// `restreet setup ISO --json`: stages and progress; resumable, so Quit (cancel) then Resume starts it again.
#[tauri::command]
pub async fn run_setup(state: State<'_, AppState>, path: Option<String>, on_event: Channel<Event>) -> Res<Outcome> {
    let disc = path.or_else(|| state.settings.lock().unwrap().disc.clone()).ok_or("Choose your disc image first.")?;
    state.update_settings(|s| s.disc = Some(disc.clone()))?;
    let out = state.run(&["setup", disc.as_str(), "--json"], Some(&on_event)).await?;
    if out.error.as_ref().is_some_and(|e| matches!(e.code.as_str(), "wrong_disc" | "no_file")) {
        state.update_settings(|s| s.disc = None)?;
    } else if out.ok {
        let tag = state.bundled_tag().await;
        state.update_settings(|s| {
            s.setup_done = true;
            s.restreet_tag = tag;
        })?;
    }
    Ok(out)
}

#[derive(Serialize, Debug, PartialEq)]
pub struct RebuildInfo {
    needed: bool,
    built_with: Option<String>,
    bundled: Option<String>,
    /// Why, in words (from `status`; empty when the tags decided).
    reasons: Vec<String>,
    /// `status` decided (false: an older `restreet` without it, so the tags were compared).
    from_status: bool,
    /// `status` asks for setup again (the extracted disc is gone): a build cannot do it, the player chooses the disc again.
    setup_needed: bool,
}

/// What `restreet status --json` says (docs/json-protocol.md): (build needed, setup needed, reasons). A build only for operations
/// `when` "build"; "setup" ones need the disc image; "play" ones the game's start does on its own. None when this `restreet` has no
/// `status` (older than install records: it answers with usage or no result).
fn rebuild_from_status(out: &Outcome) -> Option<(bool, bool, Vec<String>)> {
    let ops = out.result.as_ref().filter(|_| out.ok)?.get("operations")?.as_array()?;
    let when = |o: &Value, w: &str| o.get("when").and_then(Value::as_str) == Some(w);
    let setup = ops.iter().any(|o| when(o, "setup"));
    let reasons: Vec<String> = ops
        .iter()
        .filter(|o| if setup { when(o, "setup") } else { when(o, "build") })
        .map(|o| o.get("reason").and_then(Value::as_str).unwrap_or("the game needs building again").to_string())
        .collect();
    Some((!setup && !reasons.is_empty(), setup, reasons))
}

/// Before `status`: the game was built with another `restreet` release than the one inside.
fn decide_rebuild(done: bool, built_with: Option<String>, bundled: Option<String>, status: Option<&Outcome>) -> RebuildInfo {
    if let Some((needed, setup, reasons)) = status.and_then(rebuild_from_status) {
        return RebuildInfo { needed: done && needed, built_with, bundled, reasons, from_status: true, setup_needed: done && setup };
    }
    let needed = done && bundled.is_some() && built_with != bundled;
    RebuildInfo { needed, built_with, bundled, reasons: vec![], from_status: false, setup_needed: false }
}

/// After an update of the app, or a change of the source while developing: `restreet status` says whether the game must be built
/// again (content fingerprints, so a launcher-only update needs nothing); an older `restreet` without it: the tags are compared.
#[tauri::command]
pub async fn rebuild_needed(state: State<'_, AppState>) -> Res<RebuildInfo> {
    let (done, built_with) = {
        let s = state.settings.lock().unwrap();
        (s.setup_done, s.restreet_tag.clone())
    };
    let bundled = state.bundled_tag().await;
    let status = if done { state.run(&["status", "--json"], None).await.ok() } else { None };
    Ok(decide_rebuild(done, built_with, bundled, status.as_ref()))
}

/// `restreet build --json` (after an update), with stages and progress like setup.
#[tauri::command]
pub async fn run_build(state: State<'_, AppState>, on_event: Channel<Event>) -> Res<Outcome> {
    let out = state.run(&["build", "--json"], Some(&on_event)).await?;
    if out.ok {
        let tag = state.bundled_tag().await;
        state.update_settings(|s| s.restreet_tag = tag)?;
    }
    Ok(out)
}

/// Check the selected build and replace only regenerable outputs that need repair.
#[tauri::command]
pub async fn repair(state: State<'_, AppState>, on_event: Channel<Event>) -> Res<Outcome> {
    let out = state.run(&["repair", "--json"], Some(&on_event)).await?;
    if out.ok && out.result.as_ref().and_then(|v| v.get("playable")).and_then(Value::as_bool) == Some(true) {
        let tag = state.bundled_tag().await;
        state.update_settings(|s| {
            s.setup_done = true;
            s.restreet_tag = tag;
        })?;
    }
    Ok(out)
}

/// Stops whatever is running (setup, build, play, a wait for the installer). Setup resumes where it was.
#[tauri::command]
pub fn cancel(state: State<'_, AppState>) -> bool {
    state.stop_waiting.store(true, Ordering::SeqCst);
    protocol::cancel(state.host.as_ref(), &state.current)
}

// ---------------------------------------------------------------------------------------------------------
// Play

#[tauri::command]
pub fn set_controller_source(state: State<'_, AppState>, source: crate::controller::Source) -> Res<()> {
    let mut settings = state.settings.lock().unwrap();
    let mut updated = settings.clone();
    updated.controller_source = source;
    updated.save(&state.host.data_dir())?;
    *settings = updated;
    Ok(())
}

/// `restreet play --json`, until the game ends. A non-zero exit (`game_failed`) is a crash: the page shows
/// `tail` and offers the game's log (`result.game_log`, else `result.log`, else the launcher's own log).
#[tauri::command]
pub async fn play(state: State<'_, AppState>, on_event: Channel<Event>, without_mods: Option<bool>) -> Res<Outcome> {
    let mut args = vec!["play", "--json"];
    if without_mods.unwrap_or(false) {
        args.push("--no-mods");
    }
    let (id, mut out) = {
        let _turn = state.job.lock().await;
        let mut runtime = state.restreet()?;
        let source = state.settings.lock().unwrap().controller_source;
        runtime.env.push(("RESTREET_CONTROLLER_SOURCE".into(), source.name().into()));
        let id = runtime.env.iter().rev().find(|(k, _)| k == "RESTREET_RUNTIME_ID").ok_or("Missing runtime ID")?.1.clone();
        let args: Vec<String> = args.iter().map(|s| s.to_string()).collect();
        let sink = |e: Event| { let _ = on_event.send(e); };
        (id, state.runner().run(&runtime, &args, &sink).await?)
    };
    if out.mentioned_log.is_none() {
        out.mentioned_log = out.log_path.clone();
    }
    if out.ok {
        // the runtime's game started and ended well: the one before it is no longer needed to go back (runtimes.py gc)
        let _ = state.run_manager(&["confirm-start", id.as_str()], None).await;
    }
    Ok(out)
}

// ---------------------------------------------------------------------------------------------------------
// Mods

/// `restreet mods --json`: `result.mods` is `[{folder, name, path, enabled, errors, warnings}]`.
#[tauri::command]
pub async fn list_mods(state: State<'_, AppState>) -> Res<Outcome> {
    let out = state.run(&["mods", "--json"], None).await?;
    if let Some(mods) = out.result.as_ref().and_then(|r| r.get("mods")) {
        *state.mods.lock().unwrap() = Some(mods.clone());
    }
    Ok(out)
}

#[derive(Serialize)]
pub struct KnownMod {
    name: String,
    source: String,
    pinned: bool,
}

/// The names `mod-add` knows (`game/mods.json` of the bundled `restreet`).
#[tauri::command]
pub fn known_mods(state: State<'_, AppState>) -> Res<Vec<KnownMod>> {
    read_known_mods(&state)
}

fn read_known_mods(state: &AppState) -> Res<Vec<KnownMod>> {
    let source = state.restreet()?.source;
    let text = std::fs::read_to_string(source.join("game/mods.json")).map_err(|e| e.to_string())?;
    let map: serde_json::Map<String, Value> = serde_json::from_str(&text).map_err(|e| e.to_string())?;
    Ok(map
        .into_iter()
        .filter_map(|(name, v)| {
            let source = v.as_str().or_else(|| v.get("repo")?.as_str())?.to_string();
            Some(KnownMod { name, source, pinned: v.get("tag").is_some() && v.get("sha256").is_some() })
        })
        .collect())
}

async fn pick(app: &AppHandle, folder: bool) -> Res<Option<String>> {
    let (tx, rx) = tokio::sync::oneshot::channel();
    let dialog = app.dialog().file();
    if folder {
        dialog.set_title("Choose the mod's folder").pick_folder(move |p| {
            let _ = tx.send(p);
        });
    } else {
        dialog.set_title("Choose the mod's .zip file").add_filter("Mod archive", &["zip"]).pick_file(move |p| {
            let _ = tx.send(p);
        });
    }
    let picked = rx.await.map_err(|e| e.to_string())?;
    Ok(picked.and_then(|p| p.into_path().ok()).map(|p| p.display().to_string()))
}

/// `restreet mod-add SOURCE --json`. `kind` is "folder" or "zip" (a picker opens) or "known" (`name` from
/// `known_mods`). None when the player cancels the picker.
#[tauri::command]
pub async fn add_mod(app: AppHandle, state: State<'_, AppState>, kind: String, name: Option<String>, path: Option<PathBuf>, on_event: Channel<Event>) -> Res<Option<Outcome>> {
    let source = match (kind.as_str(), path) {
        ("folder" | "zip", Some(path)) => {
            let valid = if kind == "folder" {
                path.is_dir()
            } else {
                path.is_file() && path.extension().is_some_and(|ext| ext.eq_ignore_ascii_case("zip"))
            };
            if !path.is_absolute() || !valid { return Err("Choose a local mod folder or ZIP file.".into()); }
            Some(path.display().to_string())
        }
        ("folder", None) => pick(&app, true).await?,
        ("zip", None) => pick(&app, false).await?,
        ("known", None) => {
            let name = name.ok_or("No mod name given.")?;
            let known = read_known_mods(&state)?;
            if !known.iter().any(|k| k.name == name) {
                return Err(format!("{name} is not a known mod."));
            }
            Some(name)
        }
        (other, _) => return Err(format!("unknown kind {other}")),
    };
    let Some(source) = source else { return Ok(None) };
    Ok(Some(state.run(&["mod-add", source.as_str(), "--json"], Some(&on_event)).await?))
}

/// `restreet mod-switch FOLDER on|off --json` (as the game's own Mods page does; counts from the next start).
/// `folder` is the mod's folder name in `<data>/mods` (`mods --json`: `folder`, else the last part of `path`).
#[tauri::command]
pub async fn toggle_mod(state: State<'_, AppState>, folder: String, enabled: bool) -> Res<Outcome> {
    if folder.is_empty() || folder.contains('/') || folder.starts_with('.') {
        return Err(format!("{folder} is not a mod folder name"));
    }
    state.run(&["mod-switch", folder.as_str(), if enabled { "on" } else { "off" }, "--json"], None).await
}

// ---------------------------------------------------------------------------------------------------------
// Diagnostics and logs

/// System version, chip, launcher version, `restreet` tag, mods and the last 200 log lines, to the clipboard.
/// Paths under the home folder are shown as `~/...`. Returns the text too.
#[tauri::command]
pub async fn copy_diagnostics(app: AppHandle, state: State<'_, AppState>) -> Res<String> {
    let info = state.host.info();
    let tag = state.bundled_tag().await;
    let version = state.version.lock().unwrap().clone();
    let settings = state.settings.lock().unwrap().clone();
    let restreet = state.restreet();
    let mut t = String::from("ReStreet launcher diagnostics\n");
    t += &format!("Launcher: {}\n", app.package_info().version);
    t += &format!("{} {} ({}), chip: {}\n", info.os, info.os_version, info.machine, info.chip);
    t += &format!("restreet: {}\n", tag.as_deref().unwrap_or("version unknown"));
    if let Some(v) = &version {
        t += &format!("restreet version: {}\n", serde_json::to_string(v).unwrap_or_default());
        t += &format!("restreet components: {}\n", VersionInfo::from_result(v).summary());
    }
    match &restreet {
        Ok(r) => t += &format!("restreet files: {} (bundled: {})\n", home_relative(&r.source.display().to_string()), r.bundled),
        Err(e) => t += &format!("restreet files: {e}\n"),
    }
    t += &format!("Runtime: {} (channel {})\n", runtime::active(&state.host.data_dir()), runtime::channel(&state.host.data_dir()));
    t += &format!("Data folder: {}\n", home_relative(&state.host.data_dir().display().to_string()));
    t += &format!("Setup done: {}, built with: {}\n", settings.setup_done, settings.restreet_tag.as_deref().unwrap_or("-"));
    t += &format!("Compiler: {}\n", if state.host.compiler_ready() { "ready" } else { "missing" });
    t += "Mods:\n";
    match state.mods.lock().unwrap().as_ref().and_then(Value::as_array) {
        Some(list) if !list.is_empty() => {
            for m in list {
                let name = ["folder", "name"].iter().find_map(|k| m.get(*k).and_then(Value::as_str)).unwrap_or("?");
                let on = m.get("enabled").and_then(Value::as_bool).unwrap_or(true);
                let errors = m.get("errors").and_then(Value::as_array).map(|e| e.len()).unwrap_or(0);
                t += &format!("  - {name} ({}{})\n", if on { "on" } else { "off" }, if errors > 0 { format!(", {errors} error(s)") } else { String::new() });
            }
        }
        Some(_) => t += "  (none)\n",
        None => t += "  (not listed yet)\n",
    }
    t += "Last log lines:\n";
    for line in state.ring.lock().unwrap().tail(200) {
        // event lines as the text they carry, so the issue reads like a log
        let line = match protocol::parse_line(&line) {
            Some(protocol::Event::Log { text, .. }) => text,
            _ => line,
        };
        t += &home_relative(&line);
        t.push('\n');
    }
    app.clipboard().write_text(t.clone()).map_err(|e| e.to_string())?;
    Ok(t)
}

/// Shows a log in the file manager (default) or opens it in the log viewer (Console, a text editor). Without `path`, the launcher's latest log.
#[tauri::command]
pub fn show_log(state: State<'_, AppState>, path: Option<String>, console: Option<bool>) -> Res<()> {
    let path = match path {
        Some(p) => PathBuf::from(p),
        None => state.last_log.lock().unwrap().clone().unwrap_or_else(|| state.host.data_dir().join("logs")),
    };
    if console.unwrap_or(false) && path.is_file() {
        state.host.open_log_viewer(&path)
    } else {
        state.host.reveal(&path)
    }
}

/// Shows the data folder (disc, card, mods) in the file manager.
#[tauri::command]
pub fn show_data_folder(state: State<'_, AppState>, sub: Option<String>) -> Res<()> {
    let mut dir = state.host.data_dir();
    if let Some(sub) = sub.filter(|s| !s.contains("..")) {
        dir = dir.join(sub);
    }
    let _ = std::fs::create_dir_all(&dir);
    state.host.reveal(&dir)
}

// ---------------------------------------------------------------------------------------------------------
// Updates

#[tauri::command]
pub async fn check_update(app: AppHandle, state: State<'_, AppState>) -> Res<Value> {
    let current = app.package_info().version.to_string();
    // pre-releases of the launcher too while the player follows betas or main
    let pre = matches!(runtime::channel(&state.host.data_dir()).as_str(), "latest-beta" | "latest-commit");
    let info: UpdateInfo = update::check(&current, pre).await?;
    let skipped = state.settings.lock().unwrap().skipped_update.clone();
    let mut v = serde_json::to_value(&info).map_err(|e| e.to_string())?;
    v["skipped"] = json!(info.latest.is_some() && info.latest == skipped);
    Ok(v)
}

#[tauri::command]
pub fn skip_update(state: State<'_, AppState>, tag: String) -> Res<()> {
    state.update_settings(|s| s.skipped_update = Some(tag))
}

/// Opens a release page or download link (GitHub only) in the browser.
#[tauri::command]
pub fn open_download(state: State<'_, AppState>, url: String) -> Res<()> {
    if !url.starts_with("https://github.com/") {
        return Err("Only GitHub links are opened.".into());
    }
    state.host.open_url(&url)
}

// ---------------------------------------------------------------------------------------------------------
// Version selection (docs/runtime-releases.md and docs/mod-releases.md)

/// Discover published versions or install the exact tag and digest the player chose.
#[tauri::command]
pub async fn mod_releases(state: State<'_, AppState>, args: Vec<String>, on_event: Channel<Event>) -> Res<Outcome> {
    let valid = match args.first().map(String::as_str) {
        Some("list") => args.len() == 2 || (args.len() == 3 && args[2] == "prereleases"),
        Some("install") => args.len() == 4,
        _ => false,
    };
    if !valid || args.iter().any(|a| a == "--json") {
        return Err("Invalid mod release request".into());
    }
    let mut refs = vec!["mod-releases"];
    refs.extend(args.iter().map(String::as_str));
    refs.push("--json");
    state.run(&refs, Some(&on_event)).await
}

/// What `tools/runtimes.py` may be asked from the page. Nothing switches unless the page asks for `use` or `rollback`.
const RUNTIME_COMMANDS: &[&str] = &["state", "list", "plan", "mod-list", "use", "rollback", "channel"];

/// Invoke the bundled manager. Switching requires the confirmation token from a reviewed plan.
#[tauri::command]
pub async fn runtimes(state: State<'_, AppState>, args: Vec<String>, on_event: Channel<Event>) -> Res<Outcome> {
    let cmd = args.first().map(String::as_str).unwrap_or("");
    if !RUNTIME_COMMANDS.contains(&cmd) || args.iter().any(|a| a.starts_with('-')) {
        return Err(format!("not a runtimes command: {}", args.join(" ")));
    }
    let refs: Vec<&str> = args.iter().map(String::as_str).collect();
    let out = state.run_manager(&refs, Some(&on_event)).await?;
    if out.ok && matches!(cmd, "use" | "rollback") {
        *state.version.lock().unwrap() = None; // another runtime answers `version` now
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn outcome(lines: &[&str]) -> Outcome {
        let mut out = Outcome::default();
        for line in lines {
            match protocol::parse_line(line) {
                Some(Event::Result { data }) => out.result = Some(data),
                Some(Event::Error { code, text }) => out.error = Some(protocol::ErrorInfo { code, text }),
                Some(Event::Done { ok }) => out.ok = ok,
                _ => {}
            }
        }
        out
    }

    #[test]
    fn status_decides_rebuild() {
        let tags = (Some("v0.1.0".to_string()), Some("v0.2.0".to_string()));
        let nothing = outcome(&[
            r#"{"event": "result", "installed": {"components": {"runtime": "0.1.0"}, "commit": "a"}, "bundled": {"components": {"runtime": "0.2.0"}, "commit": "b"}, "operations": [], "playable": true, "legacy": false}"#,
            r#"{"event": "done", "ok": true}"#,
        ]);
        // a launcher-only update: other tags, but nothing to build
        let r = decide_rebuild(true, tags.0.clone(), tags.1.clone(), Some(&nothing));
        assert!(!r.needed && r.from_status && r.reasons.is_empty());
        let engine = outcome(&[
            r#"{"event": "result", "installed": null, "bundled": {}, "operations": [{"op": "reconvert_mods", "component": "mod_converter", "reason": "the mod converters changed", "when": "play"}, {"op": "compile", "component": "engine", "reason": "the engine's sources changed", "when": "build"}], "playable": true, "legacy": true}"#,
            r#"{"event": "done", "ok": true}"#,
        ]);
        let r = decide_rebuild(true, tags.1.clone(), tags.1.clone(), Some(&engine));
        assert_eq!((r.needed, r.reasons), (true, vec!["the engine's sources changed".to_string()]));
        let play_only = outcome(&[
            r#"{"event": "result", "operations": [{"op": "regenerate_layers", "component": "menu_layers/play", "reason": "x", "when": "play"}]}"#,
            r#"{"event": "done", "ok": true}"#,
        ]);
        assert!(!decide_rebuild(true, None, None, Some(&play_only)).needed);
        // the extracted disc is gone: `build` cannot extract it, so no build; the player is sent to setup
        let disc = outcome(&[
            r#"{"event": "result", "operations": [{"op": "extract_disc", "component": "disc", "reason": "the game's files are not extracted yet", "when": "setup"}, {"op": "compile", "component": "engine", "reason": "x", "when": "build"}]}"#,
            r#"{"event": "done", "ok": true}"#,
        ]);
        let r = decide_rebuild(true, None, None, Some(&disc));
        assert!(!r.needed && r.setup_needed);
        assert_eq!(r.reasons, vec!["the game's files are not extracted yet".to_string()]);
        assert!(!decide_rebuild(true, None, None, Some(&engine)).setup_needed);
        assert!(!decide_rebuild(false, None, None, Some(&engine)).needed); // not set up: setup, not a rebuild
    }

    #[test]
    fn older_restreet_falls_back_to_tags() {
        // an older `restreet` prints its help for an unknown command (no JSON), or a usage error
        let old = [outcome(&["ReStreet 2: build and play", "  ./restreet doctor"]), outcome(&[
            r#"{"event": "error", "code": "usage", "text": "unknown command or arguments: status"}"#,
            r#"{"event": "done", "ok": false}"#,
        ])];
        for out in old.iter().map(Some).chain([None]) {
            let r = decide_rebuild(true, Some("v0.1.0".into()), Some("v0.2.0".into()), out);
            assert!(r.needed && !r.from_status && !r.setup_needed);
            assert!(!decide_rebuild(true, Some("v0.2.0".into()), Some("v0.2.0".into()), out).needed);
            assert!(!decide_rebuild(true, Some("v0.1.0".into()), None, out).needed);
        }
    }

    #[test]
    fn home_is_hidden() {
        if let Ok(home) = std::env::var("HOME") {
            assert_eq!(home_relative(&format!("{home}/Library/x")), "~/Library/x");
        }
        assert_eq!(home_relative("/opt/x"), "/opt/x");
    }
}
