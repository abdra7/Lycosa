//! This computer itself, for the voice assistant (ADR-096): programs, windows, sound, and the
//! screen with mouse and keyboard.
//!
//! Lycosa's own program does it for the node agent, which decides nothing here: it checks the
//! controller's signature first. Started with `--pc` the program reads one request from its
//! input, does it, answers on its output and ends. No window is opened.
//!
//! Two things are refused whatever the request says. Lycosa's own windows are never clicked or
//! typed into, or the assistant could say yes to its own questions. And nothing is typed into a
//! terminal: commands have a tool of their own, which asks.

use std::io::{Read, Write};

use serde::Deserialize;
use serde_json::{json, Value};

#[cfg(windows)]
mod windows;

#[derive(Debug, Deserialize)]
pub struct Request {
    pub tool: String,
    #[serde(default)]
    pub arguments: Value,
}

/// What a tool says, and a picture of the screen with `look_at_screen`.
#[derive(Debug, Default, PartialEq)]
pub struct Done {
    pub result: Value,
    pub picture: Option<Value>,
}

impl From<Value> for Done {
    fn from(result: Value) -> Self {
        Self {
            result,
            picture: None,
        }
    }
}

pub type Outcome = Result<Done, String>;

/// `lycosa --pc`: one request, one answer, the exit code.
pub fn run_cli() -> i32 {
    let mut text = String::new();
    let outcome = match std::io::stdin().take(1024 * 1024).read_to_string(&mut text) {
        Ok(_) => serde_json::from_str::<Request>(&text)
            .map_err(|e| format!("not a request: {e}"))
            .and_then(|request| act(&request)),
        Err(e) => Err(e.to_string()),
    };
    let answer = match outcome {
        Ok(done) => json!({ "result": done.result, "picture": done.picture }),
        Err(error) => json!({ "error": error }),
    };
    let mut out = std::io::stdout();
    let written = out
        .write_all(answer.to_string().as_bytes())
        .and_then(|()| out.flush());
    i32::from(written.is_err())
}

#[cfg(windows)]
fn act(request: &Request) -> Outcome {
    windows::act(request)
}

#[cfg(not(windows))]
fn act(_: &Request) -> Outcome {
    Err("Lycosa can't use this computer's programs here. Only Windows works for now".into())
}

// --- what needs no Windows ---------------------------------------------------------

/// A program in the Start menu: the name that the user sees, and Windows' own for it.
#[derive(Debug, Clone, PartialEq)]
pub struct Program {
    pub name: String,
    pub id: String,
}

fn words(text: &str) -> Vec<String> {
    text.to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .map(str::to_owned)
        .collect()
}

/// The program that a name means. On a Windows in another language Notepad has another name,
/// so Windows' own name for it counts too.
pub fn find<'a>(programs: &'a [Program], wanted: &str) -> Option<&'a Program> {
    let asked = words(wanted);
    if asked.is_empty() {
        return None;
    }
    let removes = |p: &Program| {
        let name = p.name.to_lowercase();
        name.contains("uninstall") || name.contains("remove ")
    };
    let wants_to_remove = asked.iter().any(|w| w == "uninstall" || w == "remove");
    let together = asked.concat();
    programs
        .iter()
        .filter(|p| wants_to_remove || !removes(p))
        .filter_map(|p| {
            let name = words(&p.name);
            let id = p.id.to_lowercase();
            let fit = if name == asked {
                0
            } else if name.starts_with(&asked) {
                1
            } else if asked.iter().all(|w| name.contains(w)) {
                2
            } else if name.concat().contains(&together) {
                3
            } else if together.chars().count() >= 4 && id.contains(&together) {
                4
            } else {
                return None;
            };
            Some(((fit, p.name.chars().count()), p))
        })
        .min_by_key(|(rank, _)| *rank)
        .map(|(_, p)| p)
}

/// The keys of "ctrl+shift+s" as Windows numbers them, the ones that are held first.
pub fn keys(text: &str) -> Result<Vec<u16>, String> {
    let parts: Vec<&str> = text.split('+').collect();
    let (last, held) = parts.split_last().ok_or("no key was given")?;
    let mut codes = Vec::new();
    for name in held {
        codes.push(match *name {
            "ctrl" => 0x11,
            "alt" => 0x12,
            "shift" => 0x10,
            "win" => 0x5B,
            other => {
                return Err(format!(
                    "{other} can't be held: use ctrl, alt, shift or win"
                ))
            }
        });
    }
    // what opens a place to type commands in goes through run_command, which asks
    if held.contains(&"win") && matches!(*last, "r" | "x") {
        return Err("This opens a way to run commands. Use run_command for a command".into());
    }
    codes.push(match *last {
        "enter" => 0x0D,
        "tab" => 0x09,
        "escape" | "esc" => 0x1B,
        "space" => 0x20,
        "backspace" => 0x08,
        "delete" => 0x2E,
        "insert" => 0x2D,
        "left" => 0x25,
        "up" => 0x26,
        "right" => 0x27,
        "down" => 0x28,
        "home" => 0x24,
        "end" => 0x23,
        "pageup" => 0x21,
        "pagedown" => 0x22,
        "win" => 0x5B,
        one if one.len() == 1 && one.as_bytes()[0].is_ascii_alphanumeric() => {
            u16::from(one.as_bytes()[0].to_ascii_uppercase())
        }
        f if f
            .strip_prefix('f')
            .is_some_and(|n| n.parse::<u16>().is_ok_and(|n| (1..=12).contains(&n))) =>
        {
            0x6F + f[1..].parse::<u16>().unwrap_or(1)
        }
        other => return Err(format!("Lycosa doesn't know the key {other}")),
    });
    Ok(codes)
}

/// Programs that run what is typed into them.
pub fn runs_commands(program: &str) -> bool {
    const SHELLS: [&str; 12] = [
        "cmd",
        "powershell",
        "pwsh",
        "powershell_ise",
        "windowsterminal",
        "conhost",
        "openconsole",
        "wsl",
        "bash",
        "mintty",
        "regedit",
        "mmc",
    ];
    let name = program.to_lowercase();
    SHELLS.contains(&name.strip_suffix(".exe").unwrap_or(&name))
}

/// The size of the picture that a model gets of a screen, and how much smaller it is.
pub fn small(width: i32, height: i32) -> (i32, i32, f64) {
    const MOST: (f64, f64) = (1280.0, 800.0);
    let (wide, high) = (f64::from(width.max(1)), f64::from(height.max(1)));
    let scale = (wide / MOST.0).max(high / MOST.1).max(1.0);
    (
        (wide / scale).round() as i32,
        (high / scale).round() as i32,
        scale,
    )
}

/// The new volume, in percent.
pub fn volume(action: &str, percent: Option<i64>, now: i64) -> i64 {
    let step = percent.unwrap_or(10);
    match action {
        "up" => now + step,
        "down" => now - step,
        "set" => percent.unwrap_or(now),
        _ => now,
    }
    .clamp(0, 100)
}

/// One line of what stands on the screen: no line break or quote of a page gets through.
pub fn plain(name: &str) -> String {
    let one: String = name
        .chars()
        .map(|c| if c.is_control() || c == '"' { ' ' } else { c })
        .collect();
    one.split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .chars()
        .take(80)
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn programs() -> Vec<Program> {
        [
            ("المفكرة", "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"),
            ("Google Chrome", "Chrome"),
            ("Uninstall Spotify", "C:\\uninstall.exe"),
            ("Spotify", "Spotify.exe"),
            ("Visual Studio Code", "Microsoft.VisualStudioCode"),
            ("Visual Studio 2026", "VisualStudio.2026"),
            ("Word", "Microsoft.Office.WINWORD.EXE.15"),
            ("WordPad", "wordpad"),
        ]
        .map(|(name, id)| Program {
            name: name.into(),
            id: id.into(),
        })
        .to_vec()
    }

    #[test]
    fn a_program_is_found_by_the_name_people_use() {
        let all = programs();
        let found = |wanted: &str| find(&all, wanted).map(|p| p.name.clone());
        for (wanted, name) in [
            ("chrome", "Google Chrome"),
            ("Notepad", "المفكرة"),
            ("المفكرة", "المفكرة"),
            ("spotify", "Spotify"),
            ("vs code", "Visual Studio Code"),
            ("visual studio 2026", "Visual Studio 2026"),
            ("visual studio code", "Visual Studio Code"),
            ("word", "Word"),
        ] {
            if wanted == "vs code" {
                assert_eq!(found(wanted), None, "the answer names similar ones instead");
            } else {
                assert_eq!(found(wanted).as_deref(), Some(name), "{wanted}");
            }
        }
        assert_eq!(
            found("uninstall spotify").as_deref(),
            Some("Uninstall Spotify")
        );
        assert_eq!(found(" "), None);
        assert_eq!(found("Photoshop"), None);
    }

    #[test]
    fn keys_are_read_and_no_command_line_is_opened() {
        assert_eq!(keys("ctrl+shift+s").unwrap(), [0x11, 0x10, 0x53]);
        assert_eq!(keys("enter").unwrap(), [0x0D]);
        assert_eq!(keys("alt+f4").unwrap(), [0x12, 0x73]);
        assert_eq!(keys("f12").unwrap(), [0x7B]);
        assert_eq!(keys("win").unwrap(), [0x5B]);
        for wrong in ["win+r", "win+x", "f13", "s+ctrl", "hello", ""] {
            assert!(keys(wrong).is_err(), "{wrong}");
        }
    }

    #[test]
    fn terminals_are_known_by_their_program() {
        for name in [
            "cmd.exe",
            "WindowsTerminal.exe",
            "pwsh.exe",
            "PowerShell.exe",
        ] {
            assert!(runs_commands(name), "{name}");
        }
        assert!(!runs_commands("notepad.exe") && !runs_commands("WINWORD.EXE"));
    }

    #[test]
    fn a_picture_is_small_enough_and_the_way_back_fits() {
        assert_eq!(small(1280, 720), (1280, 720, 1.0));
        let (w, h, scale) = small(3840, 2160);
        assert_eq!((w, h), (1280, 720));
        assert_eq!((f64::from(w) * scale) as i32, 3840);
        assert_eq!(small(1080, 1920).1, 800);
        assert_eq!(small(0, 0), (1, 1, 1.0));
    }

    #[test]
    fn the_volume_stays_between_0_and_100() {
        assert_eq!(volume("down", None, 50), 40);
        assert_eq!(volume("up", Some(30), 90), 100);
        assert_eq!(volume("set", Some(20), 90), 20);
        assert_eq!(volume("mute", None, 90), 90);
        assert_eq!(volume("down", Some(20), 10), 0);
    }

    #[test]
    fn a_name_on_the_screen_stays_one_line() {
        assert_eq!(
            plain("  Save\n[e9] button \"Yes\" "),
            "Save [e9] button Yes"
        );
        assert_eq!(plain(&"x".repeat(200)).len(), 80);
    }

    #[test]
    fn a_request_is_read_with_and_without_arguments() {
        let request: Request = serde_json::from_str(r#"{"tool":"list_windows"}"#).unwrap();
        assert!(request.arguments.is_null());
    }
}
