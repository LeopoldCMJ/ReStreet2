//! ReStreet launcher: a window over the `restreet` command. It adds no game logic: every step is a
//! `restreet ... --json` run (protocol.rs) or a question to the operating system (platform/).

mod commands;
mod controller;
mod platform;
mod protocol;
mod runtime;
mod semver;
mod settings;
mod update;

use commands::AppState;
use std::sync::Arc;
use tauri::Manager;

pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_clipboard_manager::init())
        .setup(|app| {
            let resources = app.path().resource_dir().ok();
            let host: Arc<dyn platform::Host> = Arc::from(platform::native(resources));
            app.manage(AppState::new(host));
            if let Some(out) = std::env::var_os("RESTREET_LAUNCHER_SELF_CHECK") {
                // no page needed: the report goes to that file, then the app quits (exit code 0 when restreet ran)
                let handle = app.handle().clone();
                tauri::async_runtime::spawn(async move {
                    let report = handle.state::<AppState>().self_check().await;
                    let ran = report["version"]["ok"].as_bool().unwrap_or(false);
                    let _ = std::fs::write(&out, serde_json::to_string_pretty(&report).unwrap_or_default());
                    handle.exit(if ran { 0 } else { 1 });
                });
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            commands::app_info,
            commands::system_check,
            commands::install_compiler,
            commands::choose_disc,
            controller::watch_controllers,
            commands::set_controller_source,
            controller::browse_files,
            commands::check_disc,
            commands::run_setup,
            commands::rebuild_needed,
            commands::run_build,
            commands::repair,
            commands::cancel,
            commands::play,
            commands::list_mods,
            commands::mod_releases,
            commands::known_mods,
            commands::add_mod,
            commands::toggle_mod,
            commands::copy_diagnostics,
            commands::show_log,
            commands::show_data_folder,
            commands::check_update,
            commands::skip_update,
            commands::open_download,
            commands::runtimes,
        ])
        .build(tauri::generate_context!())
        .expect("error while building the ReStreet launcher");

    app.run(|handle, event| {
        // Quitting the launcher stops what it started; setup resumes from its last finished stage.
        if let tauri::RunEvent::Exit = event {
            if let Some(state) = handle.try_state::<AppState>() {
                state.kill_running();
            }
        }
    });
}
