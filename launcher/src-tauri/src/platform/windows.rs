//! Windows 10 and 11 (x86-64): %LOCALAPPDATA%\ReStreetData, Explorer, process trees.
//!
//! Package layout (filled by `launcher/scripts/make_windows.sh`, Tauri's `resources` in `tauri.windows.conf.json`):
//!   <exe folder>\restreet\   the pinned `restreet` release (git archive)
//!   <exe folder>\python\     python-build-standalone (python.exe) with numpy, Pillow, cmake, ninja
//!
//! The compiler is not installed by the player: `restreet setup` downloads llvm-mingw, SDL2 and wgpu-native into the
//! data folder (tools/win_toolchain.py). While developing, the repository checkout this launcher sits in (or
//! RESTREET_SOURCE) and a Python from PATH or the `py` launcher (or RESTREET_PYTHON) are used instead.

use super::{Host, HostInfo, Restreet};
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

/// No console window for a child of this window program (python, cmake, ninja, clang); the game opens its own window.
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;

pub struct Windows {
    resources: Option<PathBuf>,
}

impl Windows {
    pub fn new(resources: Option<PathBuf>) -> Self {
        Windows { resources: resources.map(super::dunce) }
    }

    fn bundled(&self) -> Option<(PathBuf, PathBuf)> {
        let r = self.resources.as_ref()?;
        let source = r.join("restreet");
        let python = r.join("python").join("python.exe");
        (source.join("restreet").is_file() && python.is_file()).then_some((source, python))
    }

    fn dev(&self) -> Result<(PathBuf, PathBuf), String> {
        let launcher = super::dev_launcher_dir();
        let source = super::dev_source()?;
        let candidates = [
            std::env::var_os("RESTREET_PYTHON").map(PathBuf::from),
            Some(launcher.join("resources").join("python").join("python.exe")),
            Some(source.join(".venv").join("Scripts").join("python.exe")),
            py_launcher(),
            which_python(),
        ];
        let python = candidates
            .into_iter()
            .flatten()
            .find(|p| p.is_file())
            .ok_or_else(|| "No Python 3 found (install it from python.org, or set RESTREET_PYTHON while developing).".to_string())?;
        Ok((source, python))
    }
}

/// A command without a console window, its output read.
fn hidden(program: &str) -> Command {
    let mut c = Command::new(program);
    c.creation_flags(CREATE_NO_WINDOW).stdin(Stdio::null()).stderr(Stdio::null());
    c
}

fn output(program: &str, args: &[&str]) -> Option<String> {
    let out = hidden(program).args(args).output().ok()?;
    out.status.success().then(|| String::from_utf8_lossy(&out.stdout).trim().to_string())
}

fn spawn(program: &str, args: &[&str]) -> Result<(), String> {
    hidden(program)
        .args(args)
        .stdout(Stdio::null())
        .spawn()
        .map(|mut child| {
            std::thread::spawn(move || child.wait());
        })
        .map_err(|e| format!("{program}: {e}"))
}

/// `py -3` names the newest Python it knows.
fn py_launcher() -> Option<PathBuf> {
    output("py", &["-3", "-c", "import sys; print(sys.executable)"]).map(PathBuf::from)
}

/// python.exe on PATH, but not the Microsoft Store's stand-in in WindowsApps (it opens the Store instead of running).
fn which_python() -> Option<PathBuf> {
    let path = std::env::var_os("PATH")?;
    std::env::split_paths(&path)
        .filter(|d| !d.display().to_string().to_ascii_lowercase().contains("windowsapps"))
        .map(|d| d.join("python.exe"))
        .find(|p| p.is_file())
}

/// The data folder of a Windows user: %LOCALAPPDATA%\ReStreetData (tools/paths.py uses the same one). Not
/// %LOCALAPPDATA%\ReStreet: the per-user installer puts the app itself there.
fn local_app_data() -> PathBuf {
    std::env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .or_else(|| std::env::var_os("USERPROFILE").map(|h| PathBuf::from(h).join("AppData").join("Local")))
        .unwrap_or_else(std::env::temp_dir)
}

impl Host for Windows {
    fn data_dir(&self) -> PathBuf {
        if let Some(d) = std::env::var_os("RESTREET_DATA") {
            return PathBuf::from(d);
        }
        local_app_data().join("ReStreetData")
    }

    fn restreet(&self) -> Result<Restreet, String> {
        let (source, python, bundled) = match self.bundled() {
            Some((s, p)) => (s, p, true),
            None => {
                let (s, p) = self.dev()?;
                (s, p, false)
            }
        };
        let python_dir = python.parent().map(Path::to_path_buf).unwrap_or_default();
        let inherited = std::env::var("PATH").unwrap_or_default();
        // the bundled Python, then the cmake and ninja wheels' own programs (pip's Scripts\*.exe name the python.exe of the
        // machine that made the package), then Scripts\ for a developer's Python; restreet adds llvm-mingw's bin\ itself
        let site = python_dir.join("Lib").join("site-packages");
        let mut dirs = vec![python_dir.clone()];
        dirs.extend(["cmake", "ninja"].iter().map(|w| site.join(w).join("data").join("bin")).filter(|d| d.is_dir()));
        dirs.push(python_dir.join("Scripts"));
        let mut path = dirs.iter().map(|d| d.display().to_string()).collect::<Vec<_>>().join(";");
        path = format!("{path};{inherited}");
        let mut env = vec![
            ("RESTREET_DATA".to_string(), self.data_dir().display().to_string()),
            ("PATH".to_string(), path),
            ("PYTHONUNBUFFERED".to_string(), "1".to_string()),
            ("PYTHONIOENCODING".to_string(), "utf-8".to_string()),
            ("PYTHONUTF8".to_string(), "1".to_string()),
        ];
        if bundled {
            env.push(("PYTHONDONTWRITEBYTECODE".to_string(), "1".to_string()));
            env.push(("PYTHONNOUSERSITE".to_string(), "1".to_string()));
        }
        Ok(Restreet { script: source.join("restreet"), source, python, bundled, env, env_remove: vec![] })
    }

    fn info(&self) -> HostInfo {
        // `ver` says "Microsoft Windows [Version 10.0.22631.4602]"; build 22000 and up is Windows 11
        let os_version = output("cmd", &["/d", "/c", "ver"])
            .and_then(|v| v.split("Version ").nth(1).map(|s| s.trim_end_matches(']').to_string()))
            .unwrap_or_default();
        let chip = output(
            "reg",
            &["query", r"HKLM\HARDWARE\DESCRIPTION\System\CentralProcessor\0", "/v", "ProcessorNameString"],
        )
        .and_then(|t| t.lines().find_map(|l| l.split_once("REG_SZ").map(|(_, v)| v.trim().to_string())))
        .or_else(|| std::env::var("PROCESSOR_IDENTIFIER").ok())
        .unwrap_or_default();
        // under x64 emulation on an ARM PC this process says x86_64; PROCESSOR_ARCHITEW6432/ARCHITECTURE name the machine
        let native = std::env::var("PROCESSOR_ARCHITEW6432").or_else(|_| std::env::var("PROCESSOR_ARCHITECTURE")).unwrap_or_default();
        let machine = std::env::consts::ARCH.to_string();
        HostInfo {
            os: "Windows".into(),
            os_version,
            chip,
            supported: machine == "x86_64" && native.eq_ignore_ascii_case("AMD64"),
            machine,
            device: "PC".into(),
            requirement: "A 64-bit Windows 10 or 11 PC (x86-64)".into(),
            compiler_fix: None,
            install_hint: None,
        }
    }

    fn compiler_ready(&self) -> bool {
        // downloaded by `restreet setup` (tools/win_toolchain.py) into the data folder
        self.data_dir().join(r"third_party\llvm-mingw\bin\clang++.exe").is_file()
    }

    fn start_compiler_install(&self) -> Result<(), String> {
        Err("The compiler is downloaded by the setup: choose your disc and start it.".into())
    }

    fn reveal(&self, path: &Path) -> Result<(), String> {
        // explorer.exe exits with 1 even when it worked, so only starting it counts
        if path.exists() {
            hidden("explorer.exe")
                .raw_arg(format!("/select,\"{}\"", path.display()))
                .stdout(Stdio::null())
                .spawn()
                .map(|_| ())
                .map_err(|e| format!("explorer: {e}"))
        } else if let Some(parent) = path.parent().filter(|d| d.exists()) {
            spawn("explorer.exe", &[&parent.display().to_string()])
        } else {
            Err(format!("{} does not exist", path.display()))
        }
    }

    fn open_log_viewer(&self, path: &Path) -> Result<(), String> {
        spawn("notepad.exe", &[&path.display().to_string()])
    }

    fn open_url(&self, url: &str) -> Result<(), String> {
        if !url.starts_with("https://") {
            return Err("only https:// addresses are opened".into());
        }
        // the default browser, without cmd's `start` (which reads & and ^ in a URL)
        spawn("rundll32.exe", &["url.dll,FileProtocolHandler", url])
    }

    fn prepare_child(&self, cmd: &mut Command) {
        cmd.creation_flags(CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP);
    }

    fn kill_tree(&self, pid: u32) {
        // the whole tree (python, cmake, ninja, clang, the game): Windows has no process groups to signal
        let _ = hidden("taskkill").args(["/PID", &pid.to_string(), "/T", "/F"]).stdout(Stdio::null()).status();
    }
}
