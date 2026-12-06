// No console window in release builds on Windows: the launcher is a window program there.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    restreet_launcher_lib::run()
}
