// No console window in release builds on Windows (kept from the Tauri template; the launcher targets macOS).
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    restreet_launcher_lib::run()
}
