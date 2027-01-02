//! The edge that a maximized window leaves free (F-71).
//!
//! Where the taskbar hides by itself, a window without the system's title bar ends one point
//! before the edge of the screen: if it covered all of it, the taskbar would never come. Nothing
//! draws that line, so it shows as a white strip. Here it gets the color of Lycosa from a thin
//! window of its own, which the mouse goes through: the taskbar still comes.

use tauri::WindowEvent;

/// Wider than this it is no such edge: the taskbar stands there.
const WIDEST: i32 = 4;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Area {
    pub left: i32,
    pub top: i32,
    pub right: i32,
    pub bottom: i32,
}

/// The line between what the page fills and the edge of the screen. The taskbar is at one side.
pub fn left_free(screen: Area, page: Area) -> Option<Area> {
    let thin = |points: i32| (1..=WIDEST).contains(&points);
    if thin(screen.bottom - page.bottom) {
        Some(Area {
            top: page.bottom,
            ..screen
        })
    } else if thin(page.top - screen.top) {
        Some(Area {
            bottom: page.top,
            ..screen
        })
    } else if thin(page.left - screen.left) {
        Some(Area {
            right: page.left,
            ..screen
        })
    } else if thin(screen.right - page.right) {
        Some(Area {
            left: page.right,
            ..screen
        })
    } else {
        None
    }
}

pub fn may_change(event: &WindowEvent) -> bool {
    matches!(
        event,
        WindowEvent::Resized(_)
            | WindowEvent::Moved(_)
            | WindowEvent::Focused(_)
            | WindowEvent::ScaleFactorChanged { .. }
    )
}

#[cfg(not(windows))]
pub fn paint<R: tauri::Runtime>(_: &tauri::AppHandle<R>, _: [u8; 3]) {}
#[cfg(not(windows))]
pub fn cover<R: tauri::Runtime>(_: &tauri::AppHandle<R>) {}

#[cfg(windows)]
pub use on_windows::{cover, paint};

#[cfg(windows)]
mod on_windows {
    use std::sync::atomic::{AtomicIsize, AtomicU32, Ordering};

    use tauri::{AppHandle, Manager, Runtime};
    use windows::core::w;
    use windows::Win32::Foundation::{COLORREF, HWND, POINT, RECT, SIZE};
    use windows::Win32::Graphics::Gdi::{
        ClientToScreen, GetMonitorInfoW, MonitorFromWindow, BLENDFUNCTION, MONITORINFO,
        MONITOR_DEFAULTTONEAREST,
    };
    use windows::Win32::UI::WindowsAndMessaging::{
        CreateWindowExW, GetClientRect, IsIconic, IsZoomed, ShowWindow, UpdateLayeredWindow,
        SW_HIDE, SW_SHOWNOACTIVATE, ULW_ALPHA, WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW,
        WS_EX_TRANSPARENT, WS_POPUP,
    };

    use super::{left_free, Area};
    use crate::pc::frame::Canvas;

    static STRIP: AtomicIsize = AtomicIsize::new(0);
    static COLOR: AtomicU32 = AtomicU32::new(0);

    pub fn paint<R: Runtime>(app: &AppHandle<R>, [red, green, blue]: [u8; 3]) {
        COLOR.store(
            u32::from_be_bytes([255, red, green, blue]),
            Ordering::Relaxed,
        );
        let here = app.clone();
        let _ = app.run_on_main_thread(move || cover(&here));
    }

    /// Only on the main thread: the strip belongs to the window of Lycosa.
    pub fn cover<R: Runtime>(app: &AppHandle<R>) {
        if let Some(window) = app.get_webview_window("main").and_then(|w| w.hwnd().ok()) {
            cover_edge_of(window);
        }
    }

    fn cover_edge_of(window: HWND) {
        let color = COLOR.load(Ordering::Relaxed);
        let free = unsafe { free_at(window) }.filter(|_| color != 0);
        let strip = HWND(STRIP.load(Ordering::Relaxed) as *mut _);
        match free {
            Some(area) => {
                let strip = if strip.is_invalid() {
                    let Some(made) = make(window) else { return };
                    STRIP.store(made.0 as isize, Ordering::Relaxed);
                    made
                } else {
                    strip
                };
                if draw(strip, area, color).is_some() {
                    let _ = unsafe { ShowWindow(strip, SW_SHOWNOACTIVATE) };
                }
            }
            None if !strip.is_invalid() => {
                let _ = unsafe { ShowWindow(strip, SW_HIDE) };
            }
            None => {}
        }
    }

    unsafe fn free_at(window: HWND) -> Option<Area> {
        if !IsZoomed(window).as_bool() || IsIconic(window).as_bool() {
            return None;
        }
        let (mut inner, mut corner) = (RECT::default(), POINT::default());
        GetClientRect(window, &mut inner).ok()?;
        ClientToScreen(window, &mut corner).ok().ok()?;
        let mut about = MONITORINFO {
            cbSize: size_of::<MONITORINFO>() as u32,
            ..Default::default()
        };
        let monitor = MonitorFromWindow(window, MONITOR_DEFAULTTONEAREST);
        GetMonitorInfoW(monitor, &mut about).ok().ok()?;
        let screen = about.rcMonitor;
        left_free(
            Area {
                left: screen.left,
                top: screen.top,
                right: screen.right,
                bottom: screen.bottom,
            },
            Area {
                left: corner.x,
                top: corner.y,
                right: corner.x + inner.right,
                bottom: corner.y + inner.bottom,
            },
        )
    }

    /// Owned by the window: it goes with it when that is minimized, hidden or behind another.
    fn make(owner: HWND) -> Option<HWND> {
        unsafe {
            CreateWindowExW(
                WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW,
                w!("STATIC"),
                None,
                WS_POPUP,
                0,
                0,
                0,
                0,
                Some(owner),
                None,
                None,
                None,
            )
        }
        .ok()
    }

    fn draw(strip: HWND, area: Area, color: u32) -> Option<()> {
        let size = SIZE {
            cx: area.right - area.left,
            cy: area.bottom - area.top,
        };
        let mut canvas = Canvas::new(size.cx, size.cy)?;
        for point in canvas.points().as_chunks_mut::<4>().0 {
            *point = color.to_le_bytes(); // blue, green, red, and fully there
        }
        let blend = BLENDFUNCTION {
            SourceConstantAlpha: 255,
            AlphaFormat: 1, // AC_SRC_ALPHA
            ..Default::default()
        };
        unsafe {
            UpdateLayeredWindow(
                strip,
                None,
                Some(&POINT {
                    x: area.left,
                    y: area.top,
                }),
                Some(&size),
                Some(canvas.memory),
                Some(&POINT::default()),
                COLORREF(0),
                Some(&blend),
                ULW_ALPHA,
            )
        }
        .ok()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const SCREEN: Area = Area {
        left: 0,
        top: 0,
        right: 1920,
        bottom: 1200,
    };

    /// A white strip stood at the lower edge of the maximized window (F-71).
    #[test]
    fn only_the_line_for_a_hidden_taskbar_is_covered() {
        let page = |bottom| Area { bottom, ..SCREEN };
        let line = left_free(SCREEN, page(1199)).unwrap();
        assert_eq!((line.top, line.bottom, line.right), (1199, 1200, 1920));
        assert_eq!(left_free(SCREEN, SCREEN), None);
        assert_eq!(left_free(SCREEN, page(1152)), None, "the taskbar is there");
        let beside = left_free(SCREEN, Area { left: 1, ..SCREEN }).unwrap();
        assert_eq!((beside.left, beside.right), (0, 1));
    }
}
