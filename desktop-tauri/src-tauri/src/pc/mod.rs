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
pub(crate) mod frame;
#[cfg(windows)]
mod windows;

#[derive(Debug, Deserialize)]
pub struct Request {
    pub tool: String,
    #[serde(default)]
    pub arguments: Value,
    /// The browsers that Lycosa leads, by their number: none of them is the user's own.
    #[serde(default)]
    pub own: Vec<u32>,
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

/// Lycosa's own window to the front, and the mouse with its frame to a place of it.
#[cfg(windows)]
pub fn lead(window: isize, place: Option<(i32, i32)>) {
    windows::lead(window, place);
}

/// A window that the taskbar shows.
#[derive(Debug, Clone, PartialEq)]
pub struct Window {
    pub id: isize,
    pub title: String,
    pub program: String,
    pub process: u32,
}

/// The name of a program's file as people compare it: "C:\\…\\Chrome.EXE" is chrome.
pub fn plain_program(file: &str) -> String {
    let name = file.rsplit('\\').next().unwrap_or_default().to_lowercase();
    name.strip_suffix(".exe").unwrap_or(&name).to_owned()
}

/// Whether a window belongs to one of these programs.
pub fn is_of(window: &Window, programs: &[String]) -> bool {
    programs.contains(&plain_program(&window.program))
}

/// The window in which something opened (F-68): a new one, or one of `programs` that shows
/// something else now, as a browser does with a new tab. Without programs any new one counts.
pub fn opened<'a>(before: &[Window], now: &'a [Window], programs: &[String]) -> Option<&'a Window> {
    now.iter().find(|w| {
        let old = before.iter().find(|b| b.id == w.id);
        if programs.is_empty() {
            old.is_none()
        } else {
            is_of(w, programs) && old.is_none_or(|b| b.title != w.title)
        }
    })
}

/// The way of the mouse to a place, for one step after the other. In one jump nobody sees where
/// it went (F-68). It ends exactly at the place.
pub fn way(from: (i32, i32), to: (i32, i32)) -> Vec<(i32, i32)> {
    const STEPS: i32 = 25;
    if from == to {
        return vec![to];
    }
    (1..=STEPS)
        .map(|n| {
            // fast at first, slow at the end
            let done = 1.0 - (1.0 - f64::from(n) / f64::from(STEPS)).powi(3);
            let between = |a: i32, b: i32| {
                (f64::from(a) + (f64::from(b) - f64::from(a)) * done).round() as i32
            };
            (between(from.0, to.0), between(from.1, to.1))
        })
        .collect()
}

/// How much of a point something covers, 0 to 255, when it was drawn once on black and once on
/// white: all that shines through is the ground. A mouse that turns the ground around, as the
/// one above a text does, covers it too.
pub fn covered(on_black: u8, on_white: u8) -> u8 {
    255 - on_white.saturating_sub(on_black)
}

/// The frame around the mouse (F-68): how strong it is at each point, 0 to 255, when the mouse
/// covers this much of each. It is `wide` points wide and stands only where the mouse isn't.
pub fn frame(covers: &[u8], side: usize, wide: usize) -> Vec<u8> {
    let reach = wide as isize + 1;
    (0..covers.len())
        .map(|at| {
            let (x, y) = ((at % side) as isize, (at / side) as isize);
            let mut nearest = f64::MAX;
            for (down, right) in
                (-reach..=reach).flat_map(|d| (-reach..=reach).map(move |r| (d, r)))
            {
                let (left, top) = (x + right, y + down);
                let inside = (0..side as isize).contains(&left) && top >= 0;
                let there = inside.then(|| covers.get(top as usize * side + left as usize));
                if there.flatten().is_some_and(|&c| c > 127) {
                    nearest = nearest.min(((down * down + right * right) as f64).sqrt());
                }
            }
            // soft at its outer edge
            let near = (wide as f64 + 1.0 - nearest).clamp(0.0, 1.0);
            (near * f64::from(255 - covers[at])).round() as u8
        })
        .collect()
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
    SHELLS.contains(&plain_program(program).as_str())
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
        assert!(request.arguments.is_null() && request.own.is_empty());
        let request: Request =
            serde_json::from_str(r#"{"tool":"open_website","own":[41,42]}"#).unwrap();
        assert_eq!(request.own, [41, 42]);
    }

    fn window(id: isize, title: &str, program: &str) -> Window {
        Window {
            id,
            title: title.into(),
            program: program.into(),
            process: 1,
        }
    }

    #[test]
    fn the_window_that_something_opened_in_is_found() {
        let browser = [plain_program(r"C:\Program Files\Chrome\Chrome.EXE")];
        let notes = window(1, "Notes", "notepad.exe");
        let before = [notes.clone(), window(2, "News - Chrome", "chrome.exe")];
        let found = |now: &[Window], of: &[String]| opened(&before, now, of).map(|w| w.id);

        assert_eq!(found(&before, &browser), None, "nothing happened yet");
        let tab = [notes.clone(), window(2, "Maps - Chrome", "chrome.exe")];
        assert_eq!(found(&tab, &browser), Some(2), "a new tab");
        let new = [window(3, "Maps - Chrome", "chrome.exe"), before[1].clone()];
        assert_eq!(found(&new, &browser), Some(3), "a new window");

        let typed = [window(1, "*Notes", "notepad.exe"), before[1].clone()];
        assert_eq!(found(&typed, &browser), None, "another program's window");
        assert_eq!(found(&typed, &[]), None, "no new one");
        let paint = [window(4, "Paint", "mspaint.exe"), notes];
        assert_eq!(found(&paint, &browser), None);
        assert_eq!(found(&paint, &[]), Some(4));
    }

    #[test]
    fn what_the_mouse_covers_is_seen_from_two_grounds() {
        assert_eq!(covered(0, 255), 0, "nothing is there");
        assert_eq!(covered(0, 0), 255, "black");
        assert_eq!(covered(255, 255), 255, "white");
        assert_eq!(covered(0, 127), 128, "its soft edge");
        assert_eq!(covered(255, 0), 255, "it turns the ground around");
    }

    #[test]
    fn the_frame_stands_around_the_mouse_and_never_on_it() {
        const SIDE: usize = 11;
        let mut mouse = vec![0u8; SIDE * SIDE];
        for (x, y) in [(5, 5), (5, 6), (6, 6)] {
            mouse[y * SIDE + x] = 255;
        }
        mouse[5 * SIDE + 6] = 64; // a soft edge
        let drawn = frame(&mouse, SIDE, 2);
        let at = |x: usize, y: usize| drawn[y * SIDE + x];
        assert_eq!(
            [at(5, 5), at(5, 6), at(6, 6)],
            [0, 0, 0],
            "the mouse itself"
        );
        assert_eq!(at(6, 5), 191, "the soft edge has blue behind it");
        assert_eq!(
            [at(4, 5), at(3, 5), at(5, 3), at(8, 6)],
            [255; 4],
            "around it"
        );
        assert_eq!(
            [at(2, 5), at(5, 1), at(0, 0), at(10, 10)],
            [0; 4],
            "further away"
        );
        assert!(frame(&[0; 9], 3, 2).iter().all(|&s| s == 0), "no mouse");
    }

    #[test]
    fn the_mouse_goes_its_way_and_ends_at_the_place() {
        for (from, to) in [((0, 0), (1900, 1000)), ((900, 20), (-1200, 700))] {
            let steps = way(from, to);
            assert!(steps.len() > 20, "{} steps are a jump", steps.len());
            assert_eq!(steps.last(), Some(&to));
            let far = |p: &(i32, i32)| (p.0 - to.0).abs() + (p.1 - to.1).abs();
            assert!(steps.windows(2).all(|two| far(&two[1]) <= far(&two[0])));
            let first = (steps[0].0 - from.0).abs() + (steps[0].1 - from.1).abs();
            assert!(first * 4 < far(&from), "the first step is a jump: {first}");
        }
        assert_eq!(way((5, 5), (5, 5)), [(5, 5)], "it is there already");
    }
}
