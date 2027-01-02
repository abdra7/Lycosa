//! The part of `pc` that speaks to Windows.

use std::sync::mpsc;
use std::time::{Duration, Instant};

use base64::Engine;
use serde_json::{json, Value};
use windows::core::{w, BOOL, HSTRING, PWSTR};
use windows::Win32::Foundation::{CloseHandle, HANDLE, HWND, LPARAM, POINT, RECT, WPARAM};
use windows::Win32::Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_CLOAKED};
use windows::Win32::Graphics::Gdi::{
    CreateCompatibleBitmap, CreateCompatibleDC, DeleteDC, DeleteObject, GetDC, GetDIBits,
    GetMonitorInfoW, MonitorFromWindow, ReleaseDC, SelectObject, SetStretchBltMode, StretchBlt,
    BITMAPINFO, BITMAPINFOHEADER, BI_RGB, CAPTUREBLT, DIB_RGB_COLORS, HALFTONE, MONITORINFO,
    MONITOR_DEFAULTTOPRIMARY, SRCCOPY,
};
use windows::Win32::Media::Audio::Endpoints::IAudioEndpointVolume;
use windows::Win32::Media::Audio::{eMultimedia, eRender, IMMDeviceEnumerator, MMDeviceEnumerator};
use windows::Win32::Security::{TOKEN_DUPLICATE, TOKEN_QUERY};
use windows::Win32::System::Com::{
    CoCreateInstance, CoInitializeEx, CoTaskMemFree, CLSCTX_ALL, CLSCTX_INPROC_SERVER,
    COINIT_APARTMENTTHREADED, COINIT_DISABLE_OLE1DDE, COINIT_MULTITHREADED,
};
use windows::Win32::System::Environment::{CreateEnvironmentBlock, DestroyEnvironmentBlock};
use windows::Win32::System::Threading::{
    GetCurrentProcess, OpenProcess, OpenProcessToken, QueryFullProcessImageNameW,
    PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION,
};
use windows::Win32::System::Variant::VARIANT;
use windows::Win32::UI::Accessibility::{
    CUIAutomation8, IUIAutomation2, IUIAutomationCondition, TreeScope_Descendants,
    UIA_BoundingRectanglePropertyId, UIA_ButtonControlTypeId, UIA_CheckBoxControlTypeId,
    UIA_ComboBoxControlTypeId, UIA_ControlTypePropertyId, UIA_EditControlTypeId,
    UIA_HyperlinkControlTypeId, UIA_IsOffscreenPropertyId, UIA_ListItemControlTypeId,
    UIA_MenuItemControlTypeId, UIA_NamePropertyId, UIA_RadioButtonControlTypeId,
    UIA_SplitButtonControlTypeId, UIA_TabItemControlTypeId, UIA_TreeItemControlTypeId,
    UIA_CONTROLTYPE_ID,
};
use windows::Win32::UI::HiDpi::{
    SetProcessDpiAwarenessContext, DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2,
};
use windows::Win32::UI::Input::KeyboardAndMouse::{
    SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, INPUT_MOUSE, KEYBDINPUT, KEYBD_EVENT_FLAGS,
    KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE, MOUSEEVENTF_LEFTDOWN,
    MOUSEEVENTF_LEFTUP, MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, MOUSEEVENTF_WHEEL, MOUSEINPUT,
    MOUSE_EVENT_FLAGS, VIRTUAL_KEY,
};
use windows::Win32::UI::Shell::{
    AssocQueryStringW, BHID_EnumItems, FOLDERID_AppsFolder, IEnumShellItems, IShellItem,
    SHCreateItemInKnownFolder, ShellExecuteW, ASSOCF_IS_PROTOCOL, ASSOCSTR_EXECUTABLE,
    ASSOCSTR_FRIENDLYAPPNAME, KF_FLAG_DEFAULT, SIGDN, SIGDN_NORMALDISPLAY,
    SIGDN_PARENTRELATIVEPARSING,
};
use windows::Win32::UI::WindowsAndMessaging::{
    EnumWindows, GetAncestor, GetClassNameW, GetCursorPos, GetForegroundWindow, GetWindowLongPtrW,
    GetWindowRect, GetWindowTextW, GetWindowThreadProcessId, IsIconic, IsWindowVisible,
    PostMessageW, SetCursorPos, SetForegroundWindow, SetWindowPos, ShowWindow, WindowFromPoint,
    GA_ROOT, GWL_EXSTYLE, HWND_NOTOPMOST, HWND_TOPMOST, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE,
    SW_MAXIMIZE, SW_MINIMIZE, SW_RESTORE, SW_SHOWNORMAL, WM_CLOSE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST,
};

use super::frame::Frame;
use super::{
    find, is_of, keys, opened, plain, plain_program, runs_commands, small, volume, way, Done,
    Outcome, Program, Request, Window,
};

const ALT: u16 = 0x12;
const SHIFT: u16 = 0x10;
const ENTER: u16 = 0x0D;
const MAX_NAMES: usize = 120;
/// How long a program may take to say what stands in its window.
const NAMES_WITHIN: Duration = Duration::from_secs(7);
/// One step of the mouse: its whole way takes 0.4 seconds.
const MOUSE_STEP: Duration = Duration::from_millis(16);
/// How long its frame is seen after a click.
const FRAME_STAYS: Duration = Duration::from_millis(400);

fn said(error: windows::core::Error) -> String {
    error.message().to_string()
}

pub fn act(request: &Request) -> Outcome {
    // the places on the screen are its real points, also where Windows enlarges programs
    unsafe {
        let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        // what the Start menu and a web address open with wants this kind
        CoInitializeEx(None, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE)
            .ok()
            .map_err(said)?;
    }
    let a = &request.arguments;
    let text = |key: &str| a[key].as_str().unwrap_or_default();
    let place = || Some((a["x"].as_i64()? as i32, a["y"].as_i64()? as i32));
    match request.tool.as_str() {
        "open_program" => open_program(text("name")),
        "open_website" => open_website(text("url"), &request.own),
        // not one of the model's tools: the node agent asks for its own browser
        "show_program" => show_program(a["process"].as_u64().unwrap_or(0) as u32),
        "list_windows" => Ok(json!({ "windows": listed() }).into()),
        "use_window" => use_window(text("title"), text("action")),
        "set_sound" => set_sound(text("action"), a["percent"].as_i64()),
        "media_key" => media_key(text("action")),
        "look_at_screen" => look_at_screen(),
        "click_screen" => click(
            place().ok_or("x and y are missing")?,
            text("button") == "right",
            a["twice"].as_bool().unwrap_or(false),
        ),
        "type_text" => type_text(text("text"), a["enter"].as_bool().unwrap_or(false)),
        "press_keys" => press_keys(text("keys")),
        "scroll_screen" => scroll(text("way") == "up", place()),
        other => Err(format!("Lycosa doesn't know {other}")),
    }
}

// --- programs ----------------------------------------------------------------------

fn name_of(item: &IShellItem, kind: SIGDN) -> Option<String> {
    unsafe {
        let text = item.GetDisplayName(kind).ok()?;
        let name = text.to_string().ok();
        CoTaskMemFree(Some(text.0.cast()));
        name
    }
}

/// What the Start menu lists, programs of the Store too.
fn programs() -> Result<Vec<Program>, String> {
    unsafe {
        let folder: IShellItem =
            SHCreateItemInKnownFolder(&FOLDERID_AppsFolder, KF_FLAG_DEFAULT, None).map_err(said)?;
        let items: IEnumShellItems = folder.BindToHandler(None, &BHID_EnumItems).map_err(said)?;
        let mut all = Vec::new();
        loop {
            let mut one = [None];
            let mut got = 0;
            let _ = items.Next(&mut one, Some(&mut got));
            let Some(item) = one[0].take().filter(|_| got == 1) else {
                return Ok(all);
            };
            if let (Some(name), Some(id)) = (
                name_of(&item, SIGDN_NORMALDISPLAY),
                name_of(&item, SIGDN_PARENTRELATIVEPARSING),
            ) {
                all.push(Program { name, id });
            }
        }
    }
}

/// The user's own environment, as Windows gives it to a program of the Start menu: the local node
/// has only the few names that it needs, and a program would start with those.
fn take_the_users_environment() {
    unsafe {
        let mut token = HANDLE::default();
        if OpenProcessToken(
            GetCurrentProcess(),
            TOKEN_QUERY | TOKEN_DUPLICATE,
            &mut token,
        )
        .is_err()
        {
            return;
        }
        let mut block = std::ptr::null_mut();
        if CreateEnvironmentBlock(&mut block, Some(token), false).is_ok() {
            let mut at = block.cast::<u16>();
            while *at != 0 {
                let mut length = 0;
                while *at.add(length) != 0 {
                    length += 1;
                }
                let line = String::from_utf16_lossy(std::slice::from_raw_parts(at, length));
                // "=C:=C:\\" stands there too, and is no variable
                if let Some((name, value)) = line.split_once('=').filter(|(n, _)| !n.is_empty()) {
                    std::env::set_var(name, value);
                }
                at = at.add(length + 1);
            }
            let _ = DestroyEnvironmentBlock(block);
        }
        let _ = CloseHandle(token);
    }
}

fn start(what: &str) -> Result<(), String> {
    take_the_users_environment();
    let code = unsafe {
        ShellExecuteW(
            None,
            w!("open"),
            &HSTRING::from(what),
            None,
            None,
            SW_SHOWNORMAL,
        )
    };
    // Windows says it with a number: more than 32 is good
    if code.0 as usize > 32 {
        Ok(())
    } else {
        Err(format!("Windows could not open it ({})", code.0 as usize))
    }
}

fn open_program(name: &str) -> Outcome {
    let all = programs()?;
    let Some(program) = find(&all, name) else {
        let mut names: Vec<&str> = all.iter().map(|p| p.name.as_str()).collect();
        names.sort_unstable();
        names.truncate(250);
        return Err(format!(
            "There is no program called {name:?} in the Start menu. These are there: {}",
            names.join(", ")
        ));
    };
    let before = windows_now();
    start(&format!("shell:AppsFolder\\{}", program.id))?;
    Ok(match show_opened(&before, &[], &[], Duration::from_secs(5)) {
        Some(window) => json!({ "opened": program.name, "window": window.title }),
        None => json!({ "opened": program.name, "note": "No new window showed up yet. It may have been open already" }),
    }
    .into())
}

/// What was started from behind stays behind, where the user doesn't see it (F-68). Bring the
/// window to the front in which it opened, or else the one of `programs` that was used last.
fn show_opened(
    before: &[Window],
    programs: &[String],
    own: &[u32],
    longest: Duration,
) -> Option<Window> {
    // a page that was open already changes nothing that can be seen
    const SAME_AGAIN: Duration = Duration::from_millis(1_500);
    let begun = Instant::now();
    while begun.elapsed() < longest {
        std::thread::sleep(Duration::from_millis(250));
        let mut now = windows_now();
        now.retain(|w| !own.contains(&w.process));
        let last_used = || {
            now.iter()
                .find(|w| begun.elapsed() >= SAME_AGAIN && is_of(w, programs))
        };
        if let Some(window) = opened(before, &now, programs).or_else(last_used) {
            to_front(window.handle());
            return Some(window.clone());
        }
    }
    None
}

/// The programs that open such an address here: by the file, and by the name that the user sees,
/// because for one of the Store Windows names a file that only starts it.
fn browsers_for(url: &str) -> Vec<String> {
    let scheme = HSTRING::from(url.split(':').next().unwrap_or_default());
    [ASSOCSTR_EXECUTABLE, ASSOCSTR_FRIENDLYAPPNAME]
        .into_iter()
        .filter_map(|what| {
            let mut buffer = [0u16; 1024];
            let mut length = buffer.len() as u32;
            unsafe {
                AssocQueryStringW(
                    ASSOCF_IS_PROTOCOL,
                    what,
                    &scheme,
                    w!("open"),
                    Some(PWSTR(buffer.as_mut_ptr())),
                    &mut length,
                )
            }
            .ok()
            .ok()?;
            let end = buffer.iter().position(|&unit| unit == 0)?;
            Some(plain_program(&String::from_utf16_lossy(&buffer[..end])))
        })
        .filter(|name| !name.is_empty())
        .collect()
}

fn open_website(url: &str, own: &[u32]) -> Outcome {
    if !(url.starts_with("https://") || url.starts_with("http://")) {
        return Err("Only an address that begins with https:// or http://".into());
    }
    let (before, browsers) = (windows_now(), browsers_for(url));
    start(url)?;
    // a browser that wasn't open takes longer than most programs
    Ok(match show_opened(&before, &browsers, own, Duration::from_secs(10)) {
        Some(window) => json!({ "opened": url, "window": plain(&window.title) }),
        None => json!({ "opened": url, "note": "The window of the browser didn't come to the front. The user finds it in the taskbar" }),
    }
    .into())
}

/// Bring the window of Lycosa's own browser to the front, by the number of its program.
fn show_program(process: u32) -> Outcome {
    let until = Instant::now() + Duration::from_secs(3);
    loop {
        if let Some(window) = windows_now().iter().find(|w| w.process == process) {
            return Ok(json!({ "front": to_front(window.handle()) }).into());
        }
        if Instant::now() >= until {
            return Err("This program has no window".into());
        }
        std::thread::sleep(Duration::from_millis(100));
    }
}

// --- windows -----------------------------------------------------------------------

impl Window {
    fn handle(&self) -> HWND {
        HWND(self.id as *mut _)
    }
}

fn text_of(handle: HWND) -> String {
    let mut buffer = [0u16; 512];
    let length = unsafe { GetWindowTextW(handle, &mut buffer) };
    String::from_utf16_lossy(&buffer[..length.max(0) as usize])
}

/// The number of the program that a window belongs to.
fn process_of(handle: HWND) -> u32 {
    let mut id = 0;
    unsafe { GetWindowThreadProcessId(handle, Some(&mut id)) };
    id
}

/// The file of that program.
fn file_of(handle: HWND) -> String {
    unsafe {
        let Ok(process) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, process_of(handle))
        else {
            return String::new();
        };
        let mut buffer = [0u16; 1024];
        let mut length = buffer.len() as u32;
        let found = QueryFullProcessImageNameW(
            process,
            PROCESS_NAME_WIN32,
            PWSTR(buffer.as_mut_ptr()),
            &mut length,
        );
        let _ = CloseHandle(process);
        match found {
            Ok(()) => String::from_utf16_lossy(&buffer[..length as usize]),
            Err(_) => String::new(),
        }
    }
}

fn program_of(handle: HWND) -> String {
    let file = file_of(handle);
    file.rsplit('\\').next().unwrap_or_default().to_string()
}

fn is_lycosa(handle: HWND) -> bool {
    let own = std::env::current_exe()
        .map(|p| p.to_string_lossy().to_lowercase())
        .unwrap_or_default();
    let file = file_of(handle).to_lowercase();
    // also another one: the installed app beside one in dev mode
    let name = |path: &str| path.rsplit('\\').next().unwrap_or_default().to_string();
    !own.is_empty() && !file.is_empty() && name(&file) == name(&own)
}

unsafe extern "system" fn collect(handle: HWND, list: LPARAM) -> BOOL {
    let all = unsafe { &mut *(list.0 as *mut Vec<HWND>) };
    all.push(handle);
    true.into()
}

/// The windows that the taskbar shows, the one in front first.
fn windows_now() -> Vec<Window> {
    let mut all: Vec<HWND> = Vec::new();
    unsafe {
        let _ = EnumWindows(Some(collect), LPARAM(&raw mut all as isize));
        all.into_iter()
            .filter(|&handle| {
                let mut hidden = 0u32;
                let _ = DwmGetWindowAttribute(
                    handle,
                    DWMWA_CLOAKED,
                    (&raw mut hidden).cast(),
                    size_of::<u32>() as u32,
                );
                let style = GetWindowLongPtrW(handle, GWL_EXSTYLE) as u32;
                IsWindowVisible(handle).as_bool() && hidden == 0 && style & WS_EX_TOOLWINDOW.0 == 0
            })
            .map(|handle| Window {
                id: handle.0 as isize,
                title: text_of(handle),
                program: program_of(handle),
                process: process_of(handle),
            })
            .filter(|w| !w.title.trim().is_empty() && w.title != "Program Manager")
            .collect()
    }
}

fn listed() -> Vec<Value> {
    windows_now()
        .iter()
        .map(|w| json!({ "title": w.title, "program": w.program }))
        .collect()
}

/// Windows lets a program in the background bring nothing to the front, unless a key was just
/// pressed. The Alt key alone does nothing else.
fn to_front(handle: HWND) -> bool {
    unsafe {
        if IsIconic(handle).as_bool() {
            let _ = ShowWindow(handle, SW_RESTORE);
        }
        if GetForegroundWindow() == handle {
            return true;
        }
        let _ = send(&[key(ALT, false), key(ALT, true)]);
        let _ = SetForegroundWindow(handle);
        std::thread::sleep(Duration::from_millis(150));
        if GetForegroundWindow() == handle {
            return true;
        }
        // Windows refused it. Above the others the user sees it all the same
        if GetWindowLongPtrW(handle, GWL_EXSTYLE) as u32 & WS_EX_TOPMOST.0 == 0 {
            for place in [HWND_TOPMOST, HWND_NOTOPMOST] {
                let still = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE;
                let _ = SetWindowPos(handle, Some(place), 0, 0, 0, 0, still);
            }
        }
        false
    }
}

fn use_window(title: &str, action: &str) -> Outcome {
    let wanted = title.to_lowercase();
    let all = windows_now();
    let window = all
        .iter()
        .find(|w| w.title.to_lowercase() == wanted)
        .or_else(|| {
            all.iter()
                .find(|w| w.title.to_lowercase().contains(&wanted))
        })
        .or_else(|| {
            all.iter()
                .find(|w| w.program.to_lowercase().contains(&wanted))
        });
    let Some(window) = window else {
        return Err(format!(
            "No open window is called {title:?}. Open are: {}",
            json!(listed())
        ));
    };
    if action == "close" && is_lycosa(window.handle()) {
        return Err("Lycosa itself is closed by the user only".into());
    }
    unsafe {
        match action {
            "minimize" => {
                let _ = ShowWindow(window.handle(), SW_MINIMIZE);
            }
            "maximize" => {
                let _ = ShowWindow(window.handle(), SW_MAXIMIZE);
                to_front(window.handle());
            }
            "close" => {
                PostMessageW(Some(window.handle()), WM_CLOSE, WPARAM(0), LPARAM(0))
                    .map_err(said)?;
                std::thread::sleep(Duration::from_millis(600));
                if windows_now().iter().any(|w| w.id == window.id) {
                    return Ok(json!({ "window": window.title, "note": "It is still open. It may ask the user something, such as to save" }).into());
                }
            }
            _ => {
                if !to_front(window.handle()) {
                    return Err("Windows didn't let it come to the front. A click on it in the taskbar does".into());
                }
            }
        }
    }
    Ok(json!({ "window": window.title, "done": action }).into())
}

// --- sound -------------------------------------------------------------------------

fn set_sound(action: &str, percent: Option<i64>) -> Outcome {
    unsafe {
        let devices: IMMDeviceEnumerator =
            CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL).map_err(said)?;
        let speaker = devices
            .GetDefaultAudioEndpoint(eRender, eMultimedia)
            .map_err(|_| "This computer has no loudspeaker")?;
        let sound: IAudioEndpointVolume = speaker.Activate(CLSCTX_ALL, None).map_err(said)?;
        let now = (sound.GetMasterVolumeLevelScalar().map_err(said)? * 100.0).round() as i64;
        let new = volume(action, percent, now);
        if new != now {
            sound
                .SetMasterVolumeLevelScalar(new as f32 / 100.0, std::ptr::null())
                .map_err(said)?;
        }
        match action {
            "mute" => sound.SetMute(true, std::ptr::null()).map_err(said)?,
            "unmute" | "up" | "set" => sound.SetMute(false, std::ptr::null()).map_err(said)?,
            _ => {}
        }
        let mute = sound.GetMute().map_err(said)?.as_bool();
        Ok(json!({ "percent": new, "was": now, "muted": mute }).into())
    }
}

fn media_key(action: &str) -> Outcome {
    let code = match action {
        "next" => 0xB0,
        "previous" => 0xB1,
        "stop" => 0xB2,
        _ => 0xB3,
    };
    send(&[key(code, false), key(code, true)])?;
    Ok(json!({ "done": action }).into())
}

// --- mouse and keyboard ------------------------------------------------------------

fn key(code: u16, up: bool) -> INPUT {
    // arrows, Home, Delete, the Windows and the media keys are "extended" ones
    let extended = matches!(code, 0x21..=0x28 | 0x2D | 0x2E | 0x5B | 0xA6..=0xB7);
    let mut flags = KEYBD_EVENT_FLAGS(0);
    if extended {
        flags |= KEYEVENTF_EXTENDEDKEY;
    }
    if up {
        flags |= KEYEVENTF_KEYUP;
    }
    keyboard(KEYBDINPUT {
        wVk: VIRTUAL_KEY(code),
        dwFlags: flags,
        ..Default::default()
    })
}

fn letter(unit: u16, up: bool) -> INPUT {
    let flags = if up {
        KEYEVENTF_UNICODE | KEYEVENTF_KEYUP
    } else {
        KEYEVENTF_UNICODE
    };
    keyboard(KEYBDINPUT {
        wScan: unit,
        dwFlags: flags,
        ..Default::default()
    })
}

fn keyboard(ki: KEYBDINPUT) -> INPUT {
    INPUT {
        r#type: INPUT_KEYBOARD,
        Anonymous: INPUT_0 { ki },
    }
}

fn mouse(flags: MOUSE_EVENT_FLAGS, data: i32) -> INPUT {
    INPUT {
        r#type: INPUT_MOUSE,
        Anonymous: INPUT_0 {
            mi: MOUSEINPUT {
                mouseData: data as u32,
                dwFlags: flags,
                ..Default::default()
            },
        },
    }
}

fn send(inputs: &[INPUT]) -> Result<(), String> {
    let sent = unsafe { SendInput(inputs, size_of::<INPUT>() as i32) };
    if sent as usize == inputs.len() {
        Ok(())
    } else {
        Err("Windows didn't take the keys or the click. A program that runs as administrator can't be used".into())
    }
}

/// Why this window may not be clicked or typed into.
fn refused(handle: HWND) -> Option<String> {
    if is_lycosa(handle) {
        return Some("This is Lycosa's own window. Only the user clicks and types there. open_in_lycosa and press_in_lycosa work there".into());
    }
    None
}

fn refused_for_text() -> Option<String> {
    let front = unsafe { GetForegroundWindow() };
    if front.is_invalid() {
        return Some("No window is in front".into());
    }
    if let Some(why) = refused(front) {
        return Some(why);
    }
    let program = program_of(front);
    let mut class = [0u16; 64];
    let length = unsafe { GetClassNameW(front, &mut class) };
    let class = String::from_utf16_lossy(&class[..length.max(0) as usize]);
    // "Run" and the other small windows of Explorer that take a command
    let run = class == "#32770" && program.eq_ignore_ascii_case("explorer.exe");
    if runs_commands(&program) || run {
        return Some("What is typed there runs as a command. Use run_command instead".into());
    }
    None
}

/// The mouse goes there so that the user can follow it, with a blue frame as long as the answer
/// of this lives.
fn go_to(place: (i32, i32)) -> Result<Frame, String> {
    let mut from = POINT::default();
    unsafe { GetCursorPos(&mut from) }.map_err(said)?;
    let mut frame = Frame::new();
    for (x, y) in way((from.x, from.y), place) {
        let begun = Instant::now();
        frame.go((x, y));
        unsafe { SetCursorPos(x, y) }.map_err(said)?;
        std::thread::sleep(MOUSE_STEP.saturating_sub(begun.elapsed()));
    }
    Ok(frame)
}

/// For what Lycosa opens on its own pages: the mouse is there when this ends, and its frame
/// stays a moment longer.
pub fn lead(window: isize, place: Option<(i32, i32)>) {
    to_front(HWND(window as *mut _));
    let Some(place) = place else { return };
    let (there, wait) = mpsc::channel();
    std::thread::spawn(move || {
        let frame = go_to(place);
        let _ = there.send(());
        if let Ok(mut frame) = frame {
            frame.stay(FRAME_STAYS);
        }
    });
    let _ = wait.recv_timeout(Duration::from_secs(2));
}

fn click((x, y): (i32, i32), right: bool, twice: bool) -> Outcome {
    let under = || {
        let window = unsafe { GetAncestor(WindowFromPoint(POINT { x, y }), GA_ROOT) };
        refused(window).map_or(Ok(window), Err)
    };
    under()?;
    let mut frame = go_to((x, y))?;
    frame.stay(Duration::from_millis(60));
    let window = under()?; // another one may have come there meanwhile
    let (down, up) = if right {
        (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP)
    } else {
        (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP)
    };
    for _ in 0..if twice { 2 } else { 1 } {
        send(&[mouse(down, 0), mouse(up, 0)])?;
        std::thread::sleep(Duration::from_millis(60));
    }
    let title = text_of(window); // the click may close it soon
    frame.stay(FRAME_STAYS);
    Ok(json!({ "clicked": true, "window": title }).into())
}

/// Whether the cursor is in a field for a password.
fn in_a_password() -> bool {
    within(Duration::from_secs(2), || unsafe {
        let all: IUIAutomation2 =
            CoCreateInstance(&CUIAutomation8, None, CLSCTX_INPROC_SERVER).ok()?;
        let field = all.GetFocusedElement().ok()?;
        Some(field.CurrentIsPassword().ok()?.as_bool())
    })
    .unwrap_or(false)
}

fn type_text(text: &str, enter: bool) -> Outcome {
    if let Some(why) = refused_for_text() {
        return Err(why);
    }
    if in_a_password() {
        return Err("This field is for a password. Only the user types it".into());
    }
    let text = text.replace("\r\n", "\n");
    for (at, line) in text.split('\n').enumerate() {
        if at > 0 {
            // a new line, and in a chat no message that is sent too early
            send(&[
                key(SHIFT, false),
                key(ENTER, false),
                key(ENTER, true),
                key(SHIFT, true),
            ])?;
        }
        let units: Vec<u16> = line.encode_utf16().collect();
        for part in units.chunks(20) {
            let strokes: Vec<INPUT> = part
                .iter()
                .flat_map(|&unit| [letter(unit, false), letter(unit, true)])
                .collect();
            send(&strokes)?;
            std::thread::sleep(Duration::from_millis(15));
        }
    }
    if enter {
        std::thread::sleep(Duration::from_millis(80));
        send(&[key(ENTER, false), key(ENTER, true)])?;
    }
    let window = text_of(unsafe { GetForegroundWindow() });
    Ok(json!({ "typed": text.chars().count(), "enter": enter, "window": window }).into())
}

fn press_keys(text: &str) -> Outcome {
    let codes = keys(text)?;
    // the Windows key opens the Start menu, whatever is in front
    if codes[0] != 0x5B {
        if let Some(why) = refused_for_text() {
            return Err(why);
        }
    }
    let down = codes.iter().map(|&code| key(code, false));
    let up = codes.iter().rev().map(|&code| key(code, true));
    send(&down.chain(up).collect::<Vec<_>>())?;
    std::thread::sleep(Duration::from_millis(150));
    let window = text_of(unsafe { GetForegroundWindow() });
    Ok(json!({ "pressed": text, "window": window }).into())
}

fn scroll(up: bool, place: Option<(i32, i32)>) -> Outcome {
    let middle = || {
        let mut area = RECT::default();
        unsafe { GetWindowRect(GetForegroundWindow(), &mut area) }.ok()?;
        let (across, down) = (area.left + area.right, area.top + area.bottom);
        Some((across / 2, down / 2))
    };
    let mut frame = place.or_else(middle).map(go_to).transpose()?;
    let turn = if up { 120 } else { -120 };
    for _ in 0..5 {
        send(&[mouse(MOUSEEVENTF_WHEEL, turn)])?;
        std::thread::sleep(Duration::from_millis(30));
    }
    if let Some(frame) = &mut frame {
        frame.stay(FRAME_STAYS);
    }
    Ok(json!({ "scrolled": if up { "up" } else { "down" } }).into())
}

// --- the screen --------------------------------------------------------------------

fn look_at_screen() -> Outcome {
    let front = unsafe { GetForegroundWindow() };
    let screen = screen_of(front)?;
    let (width, height) = (screen.right - screen.left, screen.bottom - screen.top);
    let (small_width, small_height, scale) = small(width, height);
    let names = if is_lycosa(front) {
        Vec::new() // nothing there is for the assistant to click
    } else {
        names_in(front, screen)
    };
    let picture = picture_of(screen, small_width, small_height)?;
    Ok(Done {
        result: json!({
            "window": plain(&text_of(front)),
            "program": program_of(front),
            "width": small_width,
            "height": small_height,
            "left": screen.left,
            "top": screen.top,
            "scale": scale,
            "elements": names,
        }),
        picture: Some(picture),
    })
}

/// The screen on which a window stands.
fn screen_of(window: HWND) -> Result<RECT, String> {
    let mut info = MONITORINFO {
        cbSize: size_of::<MONITORINFO>() as u32,
        ..Default::default()
    };
    unsafe {
        let monitor = MonitorFromWindow(window, MONITOR_DEFAULTTOPRIMARY);
        if !GetMonitorInfoW(monitor, &mut info).as_bool() {
            return Err("There is no screen to look at".into());
        }
    }
    Ok(info.rcMonitor)
}

fn picture_of(area: RECT, width: i32, height: i32) -> Result<Value, String> {
    let mut points = vec![0u8; (width * height * 4) as usize];
    let whole = unsafe {
        let screen = GetDC(None);
        let memory = CreateCompatibleDC(Some(screen));
        let bitmap = CreateCompatibleBitmap(screen, width, height);
        let before = SelectObject(memory, bitmap.into());
        SetStretchBltMode(memory, HALFTONE);
        let drawn = StretchBlt(
            memory,
            0,
            0,
            width,
            height,
            Some(screen),
            area.left,
            area.top,
            area.right - area.left,
            area.bottom - area.top,
            SRCCOPY | CAPTUREBLT,
        );
        SelectObject(memory, before);
        let mut about = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: width,
                biHeight: -height, // the first line is the one at the top
                biPlanes: 1,
                biBitCount: 32,
                biCompression: BI_RGB.0,
                ..Default::default()
            },
            ..Default::default()
        };
        let lines = GetDIBits(
            memory,
            bitmap,
            0,
            height as u32,
            Some(points.as_mut_ptr().cast()),
            &mut about,
            DIB_RGB_COLORS,
        );
        let _ = DeleteObject(bitmap.into());
        let _ = DeleteDC(memory);
        ReleaseDC(None, screen);
        drawn.as_bool() && lines == height
    };
    if !whole {
        return Err("Windows gave no picture of the screen. It may be locked".into());
    }
    let mut file = Vec::new();
    jpeg_encoder::Encoder::new(&mut file, 75)
        .encode(
            &points,
            width as u16,
            height as u16,
            jpeg_encoder::ColorType::Bgra,
        )
        .map_err(|e| e.to_string())?;
    let digest = ring::digest::digest(&ring::digest::SHA256, &file);
    let sha256: String = digest.as_ref().iter().map(|b| format!("{b:02x}")).collect();
    Ok(json!({
        "media_type": "image/jpeg",
        "base64": base64::engine::general_purpose::STANDARD.encode(&file),
        "sha256": sha256,
    }))
}

/// `work` in a thread of its own; None when it takes too long. Programs answer these questions
/// themselves, and one that hangs would hold Lycosa up.
fn within<T: Send + 'static>(
    time: Duration,
    work: impl FnOnce() -> Option<T> + Send + 'static,
) -> Option<T> {
    let (done, wait) = mpsc::channel();
    std::thread::spawn(move || {
        unsafe {
            let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
        }
        let _ = done.send(work());
    });
    wait.recv_timeout(time).ok().flatten()
}

const KINDS: [(UIA_CONTROLTYPE_ID, &str); 12] = [
    (UIA_ButtonControlTypeId, "button"),
    (UIA_SplitButtonControlTypeId, "button"),
    (UIA_HyperlinkControlTypeId, "link"),
    (UIA_EditControlTypeId, "text field"),
    (UIA_ComboBoxControlTypeId, "list"),
    (UIA_CheckBoxControlTypeId, "checkbox"),
    (UIA_RadioButtonControlTypeId, "choice"),
    (UIA_MenuItemControlTypeId, "menu item"),
    (UIA_TabItemControlTypeId, "tab"),
    (UIA_ListItemControlTypeId, "list item"),
    (UIA_TreeItemControlTypeId, "tree item"),
    (UIA_CONTROLTYPE_ID(0), ""),
];

/// What can be clicked in a window, by the names that Windows gives to screen readers.
fn names_in(window: HWND, screen: RECT) -> Vec<Value> {
    let handle = window.0 as isize;
    within(NAMES_WITHIN, move || {
        named(HWND(handle as *mut _), screen).ok()
    })
    .unwrap_or_default()
}

fn named(window: HWND, screen: RECT) -> windows::core::Result<Vec<Value>> {
    unsafe {
        let all: IUIAutomation2 = CoCreateInstance(&CUIAutomation8, None, CLSCTX_INPROC_SERVER)?;
        let _ = all.SetConnectionTimeout(2_000);
        let _ = all.SetTransactionTimeout(3_000);
        let kinds: Vec<Option<IUIAutomationCondition>> = KINDS
            .iter()
            .filter(|(id, _)| id.0 != 0)
            .map(|(id, _)| {
                all.CreatePropertyCondition(UIA_ControlTypePropertyId, &VARIANT::from(id.0))
                    .map(Some)
            })
            .collect::<windows::core::Result<_>>()?;
        let wanted = all.CreateAndCondition(
            &all.CreatePropertyCondition(UIA_IsOffscreenPropertyId, &VARIANT::from(false))?,
            &all.CreateOrConditionFromNativeArray(&kinds)?,
        )?;
        let with = all.CreateCacheRequest()?;
        with.AddProperty(UIA_NamePropertyId)?;
        with.AddProperty(UIA_ControlTypePropertyId)?;
        with.AddProperty(UIA_BoundingRectanglePropertyId)?;
        let found = all.ElementFromHandle(window)?.FindAllBuildCache(
            TreeScope_Descendants,
            &wanted,
            &with,
        )?;
        let mut out = Vec::new();
        for at in 0..found.Length()? {
            if out.len() >= MAX_NAMES {
                break;
            }
            let element = found.GetElement(at)?;
            let (Ok(kind), Ok(area)) = (
                element.CachedControlType(),
                element.CachedBoundingRectangle(),
            ) else {
                continue;
            };
            let name = plain(
                &element
                    .CachedName()
                    .map(|n| n.to_string())
                    .unwrap_or_default(),
            );
            let what = KINDS
                .iter()
                .find(|(id, _)| *id == kind)
                .map_or("", |(_, word)| word);
            let (x, y) = ((area.left + area.right) / 2, (area.top + area.bottom) / 2);
            let inside = (screen.left..screen.right).contains(&x)
                && (screen.top..screen.bottom).contains(&y)
                && area.right > area.left
                && area.bottom > area.top;
            if what.is_empty() || !inside || (name.is_empty() && what != "text field") {
                continue;
            }
            out.push(json!({
                "name": name,
                "kind": what,
                "x": x,
                "y": y,
                "wide": area.right - area.left,
                "high": area.bottom - area.top,
            }));
        }
        Ok(out)
    }
}
