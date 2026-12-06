//! The only part of the launcher that knows about the operating system.
//!
//! Screens (`commands.rs`) and the protocol runner (`protocol.rs`) talk to the [`Host`] trait and the plain
//! structs below; everything macOS-specific (bundle layout, `xcode-select`, Finder, `sysctl`, process groups)
//! is in `macos.rs`. The launcher targets Apple Silicon Macs only; on other systems a stub keeps the crate
//! compiling so the unit tests run anywhere.

use serde::Serialize;
use std::path::{Path, PathBuf};

#[cfg(target_os = "macos")]
mod macos;

/// How to run the `restreet` command: `<python> <script> <args...>` with `env` added.
#[derive(Debug, Clone, Serialize)]
pub struct Restreet {
    /// The Python interpreter (bundled `Resources/python/bin/python3`, or a system one while developing).
    pub python: PathBuf,
    /// The `restreet` script.
    pub script: PathBuf,
    /// The folder holding the `restreet` source (contains `game/mods.json`).
    pub source: PathBuf,
    /// True when both come from inside the app bundle.
    pub bundled: bool,
    /// Environment the child gets on top of the launcher's own (RESTREET_DATA, PATH, SDL2 paths, ...).
    pub env: Vec<(String, String)>,
}

/// What diagnostics and the system check show about the machine.
#[derive(Debug, Clone, Serialize, Default)]
pub struct HostInfo {
    pub os: String,
    pub os_version: String,
    pub chip: String,
    pub machine: String,
    /// False on an Intel Mac or under Rosetta; the launcher is for Apple Silicon only.
    pub supported: bool,
}

pub trait Host: Send + Sync {
    /// Where the player's files live (disc, card, mods, build, logs). Passed to `restreet` as RESTREET_DATA.
    fn data_dir(&self) -> PathBuf;
    /// How to run the `restreet` command, or a sentence saying what is missing.
    fn restreet(&self) -> Result<Restreet, String>;
    fn info(&self) -> HostInfo;
    /// A C/C++ compiler is installed (on macOS: the Command Line Tools or Xcode).
    fn compiler_ready(&self) -> bool;
    /// Opens the system's own compiler installer; returns at once. Poll [`Host::compiler_ready`] afterwards.
    fn start_compiler_install(&self) -> Result<(), String>;
    /// Shows the file selected in the file manager.
    fn reveal(&self, path: &Path) -> Result<(), String>;
    /// Opens a log in the system's log viewer.
    fn open_log_viewer(&self, path: &Path) -> Result<(), String>;
    /// Opens an https:// address in the default browser.
    fn open_url(&self, url: &str) -> Result<(), String>;
    /// Called on every child before it starts: its own process group, so [`Host::kill_tree`] also stops
    /// what it started (cmake, ninja, the game).
    fn prepare_child(&self, cmd: &mut std::process::Command);
    /// Stops a child started with [`Host::prepare_child`] and everything it started.
    fn kill_tree(&self, pid: u32);
}

/// The host for this computer. `resource_dir` is the app bundle's resource folder (`Contents/Resources`),
/// or `None`/a folder without the bundled files while developing.
pub fn native(resource_dir: Option<PathBuf>) -> Box<dyn Host> {
    #[cfg(target_os = "macos")]
    {
        Box::new(macos::MacOs::new(resource_dir))
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = resource_dir;
        Box::new(unsupported::Unsupported)
    }
}

#[cfg(not(target_os = "macos"))]
mod unsupported {
    //! Keeps the crate compiling (and its unit tests running) off macOS. Not a supported launcher.
    use super::*;

    pub struct Unsupported;

    const NO: &str = "This launcher is for Apple Silicon Macs only.";

    impl Host for Unsupported {
        fn data_dir(&self) -> PathBuf {
            std::env::var_os("RESTREET_DATA").map(PathBuf::from).unwrap_or_else(std::env::temp_dir)
        }
        fn restreet(&self) -> Result<Restreet, String> {
            Err(NO.into())
        }
        fn info(&self) -> HostInfo {
            HostInfo { os: std::env::consts::OS.into(), machine: std::env::consts::ARCH.into(), ..Default::default() }
        }
        fn compiler_ready(&self) -> bool {
            false
        }
        fn start_compiler_install(&self) -> Result<(), String> {
            Err(NO.into())
        }
        fn reveal(&self, _: &Path) -> Result<(), String> {
            Err(NO.into())
        }
        fn open_log_viewer(&self, _: &Path) -> Result<(), String> {
            Err(NO.into())
        }
        fn open_url(&self, _: &str) -> Result<(), String> {
            Err(NO.into())
        }
        fn prepare_child(&self, _: &mut std::process::Command) {}
        fn kill_tree(&self, _: u32) {}
    }
}
