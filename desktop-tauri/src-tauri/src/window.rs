//! The window itself: on Windows the page draws its own title bar, so the
//! buttons of it come here. And the sign of the system that an agent waits.

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, UserAttentionType, WebviewWindow};
use tauri_plugin_notification::NotificationExt;

#[derive(Debug, Clone, Copy, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum WindowAction {
    Minimize,
    ToggleMaximize,
    Close,
    /// The mouse is down on the title bar: the system moves the window, and
    /// snaps it at the edges as it does with every other one.
    Drag,
}

#[derive(Debug, Clone, Copy, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct WindowFrame {
    /// The page has to draw the title bar; the system doesn't.
    pub own_title_bar: bool,
    pub maximized: bool,
}

#[tauri::command]
pub fn window_action(window: WebviewWindow, action: WindowAction) -> Result<(), String> {
    match action {
        WindowAction::Minimize => window.minimize(),
        WindowAction::ToggleMaximize => match window.is_maximized() {
            Ok(true) => window.unmaximize(),
            Ok(false) => window.maximize(),
            Err(error) => Err(error),
        },
        WindowAction::Close => window.close(),
        WindowAction::Drag => window.start_dragging(),
    }
    .map_err(|error| error.to_string())
}

#[tauri::command]
pub fn window_frame(window: WebviewWindow) -> Result<WindowFrame, String> {
    let decorated = window.is_decorated().map_err(|error| error.to_string())?;
    Ok(WindowFrame {
        own_title_bar: !decorated,
        maximized: window.is_maximized().map_err(|error| error.to_string())?,
    })
}

/// A name as one short line: it comes from the page and goes to the system.
fn one_line(text: &str) -> String {
    let line = text.split_whitespace().collect::<Vec<_>>().join(" ");
    let short: String = line.chars().filter(|c| !c.is_control()).take(60).collect();
    if short.is_empty() {
        "An agent".into()
    } else {
        short
    }
}

/// An agent waits for the user. In front of him the card in the app is
/// enough; otherwise the system says it. Only who waits: what it wants to do
/// can be private, and a notification is seen on a locked screen too.
/// Returns whether the system was asked.
#[tauri::command]
pub fn notify_waiting(app: AppHandle, window: WebviewWindow, who: String) -> Result<bool, String> {
    if window.is_focused().unwrap_or(false) {
        return Ok(false);
    }
    let _ = window.request_user_attention(Some(UserAttentionType::Informational));
    app.notification()
        .builder()
        .title(format!("{} waits for you", one_line(&who)))
        .body("Open Lycosa to answer.")
        .show()
        .map_err(|error| error.to_string())?;
    Ok(true)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_name_is_one_short_line() {
        assert_eq!(one_line("  Writer\n\u{7}of  texts "), "Writer of texts");
        assert_eq!(one_line("الكاتب"), "الكاتب");
        assert_eq!(one_line(" \n "), "An agent");
        assert_eq!(one_line(&"a".repeat(500)).len(), 60);
    }

    /// Windows has its own file because Tauri replaces the list of windows as
    /// a whole. Everything but the frame has to stay the same.
    #[test]
    fn windows_differs_from_the_others_only_in_its_frame() {
        let read = |text: &str| -> serde_json::Value { serde_json::from_str(text).unwrap() };
        let all = read(include_str!("../tauri.conf.json"));
        let windows = read(include_str!("../tauri.windows.conf.json"));
        let mut own = windows["app"]["windows"][0].clone();
        assert_eq!(
            own.as_object_mut().unwrap().remove("decorations"),
            Some(serde_json::Value::Bool(false))
        );
        assert_eq!(own, all["app"]["windows"][0]);
        assert_eq!(windows["app"].as_object().unwrap().len(), 1);
    }
}
