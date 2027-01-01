//! The keys that start and end a talk while another program is in front.

use tauri::{AppHandle, Emitter};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, Shortcut, ShortcutState};

/// The page hears this, and starts a talk or ends it as its button does.
pub const SHORTCUT_CHANNEL: &str = "lycosa://voice-shortcut";

/// What the page may ask for: two keys that are held, and one more. A single letter would be
/// taken from every other program.
fn read(keys: &str) -> Result<Shortcut, String> {
    let held = keys.split('+').count();
    let shortcut: Shortcut = keys
        .parse()
        .map_err(|_| format!("{keys} can't be a shortcut"))?;
    if held < 3 {
        return Err("Use two of Ctrl, Alt and Shift, and one more key".into());
    }
    Ok(shortcut)
}

pub fn set(app: &AppHandle, keys: Option<&str>) -> Result<(), String> {
    let all = app.global_shortcut();
    all.unregister_all().map_err(|e| e.to_string())?;
    let Some(keys) = keys else { return Ok(()) };
    all.on_shortcut(read(keys)?, |app, _, event| {
        if event.state == ShortcutState::Pressed {
            let _ = app.emit(SHORTCUT_CHANNEL, ());
        }
    })
    .map_err(|_| format!("Another program uses {keys} already"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_shortcut_needs_two_held_keys() {
        assert!(read("Ctrl+Shift+Space").is_ok());
        assert!(read("Ctrl+Alt+P").is_ok());
        for wrong in ["Space", "Ctrl+C", "", "Ctrl+Shift+Nothing"] {
            assert!(read(wrong).is_err(), "{wrong}");
        }
    }
}
