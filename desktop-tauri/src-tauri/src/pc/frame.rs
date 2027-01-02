//! The blue frame around the mouse while the assistant leads it (F-68), so that the user sees
//! who moves it. It is a window of its own around the mouse, which nothing can click. The mouse
//! itself stays as the user chose it: nothing has to be put back, also when this program stops.

use std::time::{Duration, Instant};

use windows::core::w;
use windows::Win32::Foundation::{COLORREF, HWND, POINT, SIZE};
use windows::Win32::Graphics::Dwm::DwmFlush;
use windows::Win32::Graphics::Gdi::{
    CreateCompatibleDC, CreateDIBSection, DeleteDC, DeleteObject, GetObjectW, MonitorFromPoint,
    SelectObject, AC_SRC_ALPHA, AC_SRC_OVER, BITMAP, BITMAPINFO, BITMAPINFOHEADER, BLENDFUNCTION,
    DIB_RGB_COLORS, HBITMAP, HDC, HGDIOBJ, MONITOR_DEFAULTTONEAREST,
};
use windows::Win32::System::Registry::{RegGetValueW, HKEY_CURRENT_USER, RRF_RT_REG_DWORD};
use windows::Win32::UI::HiDpi::{GetDpiForMonitor, MDT_EFFECTIVE_DPI};
use windows::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DestroyWindow, DispatchMessageW, DrawIconEx, GetCursorInfo, GetCursorPos,
    GetIconInfo, LoadCursorW, PeekMessageW, SetWindowPos, ShowWindow, UpdateLayeredWindow,
    CURSORINFO, CURSOR_SHOWING, DI_NORMAL, HCURSOR, HICON, HWND_TOPMOST, ICONINFO, IDC_ARROW, MSG,
    PM_REMOVE, SWP_NOACTIVATE, SWP_NOSIZE, SW_HIDE, SW_SHOWNOACTIVATE, ULW_ALPHA, WS_EX_LAYERED,
    WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_POPUP,
};

use super::{covered, frame};

/// The blue of Lycosa's icon: red, green, blue.
const BLUE: [u8; 3] = [0x6E, 0x9B, 0xF9];
/// How often it looks whether the mouse has another form now, as above a text.
const LOOK: Duration = Duration::from_millis(16);

/// Without a frame, for example when Windows gives no window, the mouse works all the same.
pub struct Frame {
    window: Option<HWND>,
    /// The form of the mouse and its size, as it is framed now.
    form: Option<(isize, i32)>,
    /// From the corner of the window to the place where the mouse points.
    point: (i32, i32),
}

impl Frame {
    pub fn new() -> Self {
        let window = unsafe {
            CreateWindowExW(
                // the mouse goes through it, and the taskbar doesn't show it
                WS_EX_LAYERED
                    | WS_EX_TRANSPARENT
                    | WS_EX_TOPMOST
                    | WS_EX_NOACTIVATE
                    | WS_EX_TOOLWINDOW,
                w!("STATIC"),
                None,
                WS_POPUP,
                0,
                0,
                0,
                0,
                None,
                None,
                None,
                None,
            )
        };
        Self {
            window: window.ok(),
            form: None,
            point: (0, 0),
        }
    }

    /// Stand around this place, where the mouse is or comes next.
    pub fn go(&mut self, (x, y): (i32, i32)) {
        let Some(window) = self.window else { return };
        let mut mouse = CURSORINFO {
            cbSize: size_of::<CURSORINFO>() as u32,
            ..Default::default()
        };
        unsafe {
            if GetCursorInfo(&mut mouse).is_err() || mouse.flags != CURSOR_SHOWING {
                self.form = None;
                let _ = ShowWindow(window, SW_HIDE);
                return;
            }
            let form = (mouse.hCursor.0 as isize, size_at((x, y)));
            if self.form != Some(form) {
                // one that Windows doesn't let this program read gets the frame of the arrow
                let arrow = || LoadCursorW(None, IDC_ARROW).ok();
                let drawn = draw(window, mouse.hCursor, form.1, (x, y))
                    .or_else(|| draw(window, arrow()?, form.1, (x, y)));
                let Some(point) = drawn else { return };
                (self.form, self.point) = (Some(form), point);
                let _ = ShowWindow(window, SW_SHOWNOACTIVATE);
            } else {
                let (left, top) = (x - self.point.0, y - self.point.1);
                // above a menu, too, that the click has opened
                let (above, how) = (Some(HWND_TOPMOST), SWP_NOSIZE | SWP_NOACTIVATE);
                let _ = SetWindowPos(window, above, left, top, 0, 0, how);
            }
            // what Windows asks of a window, such as to draw it, waits for its thread
            let mut asked = MSG::default();
            while PeekMessageW(&mut asked, Some(window), 0, 0, PM_REMOVE).as_bool() {
                DispatchMessageW(&asked);
            }
            // it is seen there with the next picture of the screen, as the mouse is
            let _ = DwmFlush();
        }
    }

    /// Stay around the mouse for a while.
    pub fn stay(&mut self, time: Duration) {
        let begun = Instant::now();
        while let Some(left) = time.checked_sub(begun.elapsed()).filter(|t| !t.is_zero()) {
            let mut place = POINT::default();
            if unsafe { GetCursorPos(&mut place) }.is_ok() {
                self.go((place.x, place.y));
            }
            std::thread::sleep(left.min(LOOK));
        }
    }
}

impl Drop for Frame {
    fn drop(&mut self) {
        if let Some(window) = self.window {
            let _ = unsafe { DestroyWindow(window) };
        }
    }
}

/// How large the mouse is there: what the user chose, and how much the screen enlarges.
fn size_at((x, y): (i32, i32)) -> i32 {
    let (mut chosen, mut length) = (32u32, size_of::<u32>() as u32);
    let (mut dpi, mut same) = (96, 96);
    unsafe {
        let _ = RegGetValueW(
            HKEY_CURRENT_USER,
            w!("Control Panel\\Cursors"),
            w!("CursorBaseSize"),
            RRF_RT_REG_DWORD,
            None,
            Some((&raw mut chosen).cast()),
            Some(&mut length),
        );
        let screen = MonitorFromPoint(POINT { x, y }, MONITOR_DEFAULTTONEAREST);
        let _ = GetDpiForMonitor(screen, MDT_EFFECTIVE_DPI, &mut dpi, &mut same);
    }
    (chosen.clamp(16, 256) * dpi.clamp(96, 480) / 96) as i32
}

/// A picture in memory that Windows can draw in, four bytes for each point.
pub(crate) struct Canvas {
    pub(crate) memory: HDC,
    bitmap: HBITMAP,
    before: HGDIOBJ,
    bytes: *mut u8,
    length: usize,
}

impl Canvas {
    pub(crate) fn new(wide: i32, high: i32) -> Option<Self> {
        let about = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: wide,
                biHeight: -high, // the first line is the one at the top
                biPlanes: 1,
                biBitCount: 32,
                ..Default::default()
            },
            ..Default::default()
        };
        let mut bytes = std::ptr::null_mut();
        unsafe {
            let bitmap =
                CreateDIBSection(None, &about, DIB_RGB_COLORS, &mut bytes, None, 0).ok()?;
            let memory = CreateCompatibleDC(None);
            Some(Self {
                memory,
                bitmap,
                before: SelectObject(memory, bitmap.into()),
                bytes: bytes.cast(),
                length: (wide * high * 4) as usize,
            })
        }
    }

    pub(crate) fn points(&mut self) -> &mut [u8] {
        // Windows made it with this length, and it lives as long as the canvas
        unsafe { std::slice::from_raw_parts_mut(self.bytes, self.length) }
    }
}

impl Drop for Canvas {
    fn drop(&mut self) {
        unsafe {
            SelectObject(self.memory, self.before);
            let _ = DeleteDC(self.memory);
            let _ = DeleteObject(self.bitmap.into());
        }
    }
}

/// Draw the frame of this mouse in the window, with the mouse at `place`. The answer is where
/// in the window the mouse points.
fn draw(window: HWND, mouse: HCURSOR, size: i32, place: (i32, i32)) -> Option<(i32, i32)> {
    let wide = (size * 3 / 32).max(2);
    let edge = wide + 1;
    let side = size + 2 * edge;
    let (hot, natural) = points_at(mouse.into())?;
    let point = (edge + hot.0 * size / natural, edge + hot.1 * size / natural);
    let mut canvas = Canvas::new(side, side)?;
    // drawn on black and on white, the two tell what the mouse covers
    let mut on = |ground: u8| {
        canvas.points().fill(ground);
        unsafe {
            DrawIconEx(
                canvas.memory,
                edge,
                edge,
                mouse.into(),
                size,
                size,
                0,
                None,
                DI_NORMAL,
            )
        }
        .ok()?;
        Some(canvas.points().to_vec())
    };
    let (black, white) = (on(0)?, on(255)?);
    let (black, white) = (black.as_chunks::<4>().0, white.as_chunks::<4>().0);
    let both = black.iter().zip(white);
    let covers: Vec<u8> = both.map(|(b, w)| covered(b[1], w[1])).collect();
    let mut strong = frame(&covers, side as usize, wide as usize);
    // never in the way of the click itself
    strong[(point.1 * side + point.0) as usize] = 0;
    for (to, strength) in canvas
        .points()
        .as_chunks_mut::<4>()
        .0
        .iter_mut()
        .zip(strong)
    {
        let part = |color: u8| (u32::from(color) * u32::from(strength) / 255) as u8;
        *to = [part(BLUE[2]), part(BLUE[1]), part(BLUE[0]), strength];
    }
    let blend = BLENDFUNCTION {
        BlendOp: AC_SRC_OVER as u8,
        SourceConstantAlpha: 255,
        AlphaFormat: AC_SRC_ALPHA as u8,
        ..Default::default()
    };
    unsafe {
        UpdateLayeredWindow(
            window,
            None,
            Some(&POINT {
                x: place.0 - point.0,
                y: place.1 - point.1,
            }),
            Some(&SIZE { cx: side, cy: side }),
            Some(canvas.memory),
            Some(&POINT::default()),
            COLORREF(0),
            Some(&blend),
            ULW_ALPHA,
        )
    }
    .ok()?;
    Some(point)
}

/// Where in its picture this mouse points, and how wide that picture is.
fn points_at(mouse: HICON) -> Option<((i32, i32), i32)> {
    let mut about = ICONINFO::default();
    unsafe {
        GetIconInfo(mouse, &mut about).ok()?;
        let mut picture = BITMAP::default();
        let length = GetObjectW(
            about.hbmMask.into(),
            size_of::<BITMAP>() as i32,
            Some((&raw mut picture).cast()),
        );
        for one in [about.hbmMask, about.hbmColor] {
            if !one.is_invalid() {
                let _ = DeleteObject(one.into());
            }
        }
        let hot = (about.xHotspot as i32, about.yHotspot as i32);
        (length != 0 && picture.bmWidth > 0).then_some((hot, picture.bmWidth))
    }
}
