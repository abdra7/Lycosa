//! The voice assistant on this computer (ADR-095). Microphone, loudspeaker and the line to the
//! model are here and not in the page, which gets no new rights and no network for it
//! (ADR-037). The page says when a talk begins and ends, shows it, and opens its own pages.

mod line;
mod locked;
mod parts;
mod reader;
mod shortcut;
mod sound;
mod wake;

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::Duration;

use serde::Deserialize;
use serde_json::Value;
use tauri::{AppHandle, Emitter, Manager, State, WebviewWindow};
use tauri_plugin_notification::NotificationExt;
use tokio::sync::mpsc::{unbounded_channel, UnboundedSender};

use crate::commands::post_secret;
use crate::error::{AppError, AppResult};
use line::{Talk, Told, Wish};
use sound::{Devices, Heard};

pub const CHANNEL: &str = "lycosa://voice";
/// How long the settings listen to show that a microphone works.
const TRY: Duration = Duration::from_secs(8);

struct Current {
    wishes: UnboundedSender<Wish>,
    /// The microphone is closed, and only the last words are still being written down.
    over: Arc<AtomicBool>,
}

#[derive(Default)]
pub struct Voice {
    talk: Mutex<Option<Current>>,
    wake: wake::Wake,
}

impl Voice {
    fn held(&self) -> MutexGuard<'_, Option<Current>> {
        self.talk.lock().unwrap_or_else(|e| e.into_inner())
    }

    fn wish(&self, wish: Wish) {
        if let Some(talk) = self.held().as_ref() {
            let _ = talk.wishes.send(wish);
        }
    }

    fn running(&self) -> bool {
        self.held()
            .as_ref()
            .is_some_and(|talk| !talk.over.load(Ordering::SeqCst))
    }

    /// The controller knows one talk at a time: the one before has to be written down.
    async fn until_the_last_is_done(&self) {
        for _ in 0..160 {
            if self.held().as_ref().is_none_or(|t| t.wishes.is_closed()) {
                return;
            }
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
    }

    /// The window goes, or Lycosa ends: the microphone closes.
    pub fn stop(&self) {
        self.wish(Wish::Stop);
        self.wake.stop();
    }
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct VoiceStart {
    /// As `POST /api/v1/voice/talks` takes it.
    wanted: Value,
    microphone: Option<String>,
    loudspeaker: Option<String>,
    headset: bool,
    /// The voice of this computer that reads the answers; None: the one that fits them.
    reader: Option<String>,
}

#[tauri::command]
pub async fn voice_start(
    app: AppHandle,
    voice: State<'_, Voice>,
    start: VoiceStart,
) -> AppResult<()> {
    if voice.running() {
        return Err(AppError::invalid("A talk is running already"));
    }
    voice.until_the_last_is_done().await;
    let mouth = sound::speak(start.loudspeaker.as_deref()).map_err(AppError::internal)?;
    let (wish, wishes) = unbounded_channel();
    let over = Arc::new(AtomicBool::new(false));
    *voice.held() = Some(Current {
        wishes: wish,
        over: over.clone(),
    });
    let looked = AtomicBool::new(false);
    let (to_page, for_posts, microphone) = (app.clone(), app, start.microphone);
    let languages: Vec<String> =
        serde_json::from_value(start.wanted["languages"].clone()).unwrap_or_default();
    let reader = start.reader;
    let talk = Talk {
        wanted: start.wanted,
        headset: start.headset,
        post: Arc::new(move |path, body, timeout| {
            let app = for_posts.clone();
            Box::pin(async move { post_secret(&app, path, body, timeout).await })
        }),
        tell: Arc::new(move |told: Told| {
            if matches!(&told, Told::Acts { tool } if tool == "look_at_screen")
                && !looked.swap(true, Ordering::Relaxed)
            {
                say_that_it_looks(&to_page);
            }
            if matches!(
                told,
                Told::State {
                    state: line::State::Ended,
                    ..
                }
            ) {
                over.store(true, Ordering::SeqCst);
            }
            let _ = to_page.emit(CHANNEL, told);
        }),
        wishes,
        listen: Box::new(move || sound::listen(microphone.as_deref())),
        mouth: Box::new(mouth),
        here: Arc::new(move |text| reader::read(text, reader.as_deref(), &languages)),
        locked: locked::locked,
    };
    tauri::async_runtime::spawn(line::run(talk));
    Ok(())
}

/// Behind another program nobody sees the spider: once in each talk the system says that the
/// assistant looks at the screen.
fn say_that_it_looks(app: &AppHandle) {
    let window = app.get_webview_window("main");
    if window.is_some_and(|w| w.is_focused().unwrap_or(false)) {
        return;
    }
    let shown = app
        .notification()
        .builder()
        .title("Prince looks at your screen")
        .body("It does so for what you asked. End the talk to stop it.")
        .show();
    if let Err(error) = shown {
        log::warn!("no notification about a look at the screen: {error}");
    }
}

#[tauri::command]
pub fn voice_stop(voice: State<'_, Voice>) {
    voice.wish(Wish::Stop);
}

/// Stop speaking, and listen.
#[tauri::command]
pub fn voice_hush(voice: State<'_, Voice>) {
    voice.wish(Wish::Hush);
}

/// What the page did for the assistant.
#[tauri::command]
pub fn voice_answer(voice: State<'_, Voice>, id: u64, answer: Value) {
    voice.wish(Wish::Answer { id, answer });
}

/// The user answered the open question with a click.
#[tauri::command]
pub fn voice_clicked(voice: State<'_, Voice>) {
    voice.wish(Wish::Clicked);
}

#[tauri::command]
pub async fn voice_devices() -> AppResult<Devices> {
    tauri::async_runtime::spawn_blocking(sound::devices)
        .await
        .map_err(|e| AppError::internal(e.to_string()))
}

/// Listen for a moment, so that the settings can show whether the microphone hears anything.
/// Returns how loud it was at most; nothing of it is kept or sent.
#[tauri::command]
pub async fn voice_try(
    app: AppHandle,
    voice: State<'_, Voice>,
    microphone: Option<String>,
) -> AppResult<f32> {
    if voice.running() {
        return Err(AppError::invalid("End the talk first"));
    }
    let mut ears = sound::listen(microphone.as_deref()).map_err(AppError::internal)?;
    let (mut most, mut now, mut frames) = (0.0f32, 0.0f32, 0u32);
    let _ = tokio::time::timeout(TRY, async {
        while let Some(heard) = ears.frames.recv().await {
            let Heard::Frame(frame) = heard else { break };
            now = now.max(sound::level(&frame));
            most = most.max(now);
            frames += 1;
            if frames.is_multiple_of(3) {
                let _ = app.emit(
                    CHANNEL,
                    Told::Level {
                        level: std::mem::take(&mut now),
                    },
                );
            }
        }
    })
    .await;
    drop(ears.open);
    Ok(most)
}

/// The keys that start and end a talk while another program is in front; None turns them off.
#[tauri::command]
pub fn voice_shortcut(app: AppHandle, keys: Option<String>) -> AppResult<()> {
    shortcut::set(&app, keys.as_deref()).map_err(AppError::invalid)
}

/// Lycosa to the front, and the mouse to a place of its page, in points of the screen from the
/// corner of the page: what the assistant opens there is seen (F-68). Nothing is clicked.
#[tauri::command]
pub async fn voice_lead(window: WebviewWindow, place: Option<(f64, f64)>) -> AppResult<()> {
    let failed = |e: tauri::Error| AppError::internal(e.to_string());
    window.show().map_err(failed)?;
    if window.is_minimized().map_err(failed)? {
        window.unminimize().map_err(failed)?;
    }
    #[cfg(windows)]
    {
        let (corner, size) = (window.inner_position(), window.inner_size());
        let (corner, size) = (corner.map_err(failed)?, size.map_err(failed)?);
        let inside = |v: f64, room: u32| (0.0..f64::from(room)).contains(&v);
        let place = place
            .filter(|&(x, y)| inside(x, size.width) && inside(y, size.height))
            .map(|(x, y)| (corner.x + x as i32, corner.y + y as i32));
        let handle = window.hwnd().map_err(failed)?.0 as isize;
        tauri::async_runtime::spawn_blocking(move || crate::pc::lead(handle, place))
            .await
            .map_err(failed)
    }
    #[cfg(not(windows))]
    {
        let _ = place; // only Windows lets the assistant use the mouse (ADR-096)
        window.set_focus().map_err(failed)
    }
}

/// Listen for "Hey Prince", or no longer.
#[tauri::command]
pub async fn voice_wake(app: AppHandle, on: bool) -> AppResult<()> {
    tauri::async_runtime::spawn_blocking(move || {
        let voice = app.state::<Voice>();
        if on {
            voice.wake.start(&app).map_err(AppError::invalid)
        } else {
            voice.wake.stop();
            Ok(())
        }
    })
    .await
    .map_err(|e| AppError::internal(e.to_string()))?
}
