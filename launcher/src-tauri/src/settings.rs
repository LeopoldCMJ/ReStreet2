//! What the launcher remembers between starts: `<data>/launcher.json`. Nothing about the game itself.

use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default)]
pub struct Settings {
    /// The disc image chosen last (setup resumes with it).
    pub disc: Option<String>,
    /// `setup` finished once.
    pub setup_done: bool,
    /// The `restreet` release tag the game was last built with; a different bundled tag means `build` again.
    pub restreet_tag: Option<String>,
    /// A launcher release the player chose not to be told about again.
    pub skipped_update: Option<String>,
    pub controller_source: crate::controller::Source,
}

pub fn file(data: &Path) -> PathBuf {
    data.join("launcher.json")
}

impl Settings {
    pub fn load(data: &Path) -> Settings {
        std::fs::read_to_string(file(data)).ok().and_then(|s| serde_json::from_str(&s).ok()).unwrap_or_default()
    }

    pub fn save(&self, data: &Path) -> Result<(), String> {
        std::fs::create_dir_all(data).map_err(|e| e.to_string())?;
        let tmp = data.join("launcher.json.new");
        let text = serde_json::to_string_pretty(self).map_err(|e| e.to_string())?;
        std::fs::write(&tmp, text).map_err(|e| e.to_string())?;
        std::fs::rename(&tmp, file(data)).map_err(|e| e.to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unknown_or_missing_fields_load() {
        let s: Settings = serde_json::from_str(r#"{"disc":"/a.iso","future":1}"#).unwrap();
        assert_eq!(s.disc.as_deref(), Some("/a.iso"));
        assert!(!s.setup_done);
        assert_eq!(s.controller_source, crate::controller::Source::Auto);
        let s: Settings = serde_json::from_str(r#"{"setup_done":true,"controller_source":"steam"}"#).unwrap();
        assert_eq!(s.controller_source, crate::controller::Source::Steam);
        assert!(s.setup_done);
    }
}
