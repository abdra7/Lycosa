//! Updates of the app (ADR-094): look at the list that every release carries, get the installer
//! of this system, check its signature, install it. The page can only ask for these steps. Where
//! the updates come from and whose signature counts stand in `tauri.conf.json`, never in a call.

use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde::Serialize;
use tauri::utils::config::BundleType;
use tauri_plugin_updater::{Error, Update, UpdaterBuilder};
use tokio::sync::{watch, Notify};

use crate::error::{AppError, AppResult};

pub const CHANNEL: &str = "lycosa://update";

const LOOK: Duration = Duration::from_secs(20);
/// A download that brings nothing for so long has lost its connection.
const SILENT: Duration = Duration::from_secs(60);
const TELL_EVERY: Duration = Duration::from_millis(250);

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum UpdatePhase {
    #[default]
    None,
    Found,
    Getting,
    /// Here, and signed by the key of this app.
    Ready,
    Installing,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct UpdateStatus {
    pub phase: UpdatePhase,
    pub version: Option<String>,
    pub notes: Option<String>,
    /// Bytes that are here, of `total`.
    pub got: u64,
    pub total: Option<u64>,
    /// This app can't change itself: a `.deb`, or a build without the key.
    pub by_hand: bool,
    /// Milliseconds since 1970.
    pub looked_at: Option<i64>,
}

/// The public key whose signature counts, as it stands in the app.
pub fn key(config: &tauri::Config) -> String {
    let updater = config.plugins.0.get("updater");
    let key = updater.and_then(|u| u["pubkey"].as_str());
    key.unwrap_or_default().to_owned()
}

/// Whether the app can put a new version in its own place. A `.deb` belongs to the system's
/// package manager, and a build without a key could trust no download.
pub fn changes_itself(bundle: Option<BundleType>, key: &str) -> bool {
    !key.trim().is_empty()
        && matches!(
            bundle,
            Some(BundleType::Nsis | BundleType::AppImage | BundleType::App)
        )
}

/// This system in the list of a release. Always the same, so a `.deb` hears of a new version too.
pub fn target() -> String {
    let os = match std::env::consts::OS {
        "macos" => "darwin",
        os => os,
    };
    format!("{os}-{}", std::env::consts::ARCH)
}

/// Why it didn't work, as the user reads it.
fn said(error: Error) -> AppError {
    let message = match error {
        Error::ReleaseNotFound => "The newest release has no list for updates.".into(),
        Error::TargetNotFound(_) | Error::TargetsNotFound(_) => {
            "The newest release has no file for this system.".into()
        }
        Error::Minisign(_)
        | Error::Base64(_)
        | Error::SignatureUtf8(_)
        | Error::SignedVersionMismatch { .. }
        | Error::MissingSignedVersion => {
            "The file doesn't have the signature of Lycosa's releases, so it was thrown away. Nothing was installed.".into()
        }
        Error::Reqwest(_) | Error::Network(_) => {
            "GitHub can't be reached. Look at your internet connection.".into()
        }
        other => format!("The update didn't work: {other}"),
    };
    AppError::Internal { message }
}

#[derive(Default)]
struct Held {
    update: Option<Update>,
    stop: Option<Arc<Notify>>,
}

pub struct Updates {
    status: watch::Sender<UpdateStatus>,
    held: Mutex<Held>,
    /// A file that is here already, for the next start of the app.
    dir: PathBuf,
    by_hand: bool,
}

impl Updates {
    pub fn new(dir: PathBuf, by_hand: bool) -> Self {
        Self {
            status: watch::channel(UpdateStatus {
                by_hand,
                ..Default::default()
            })
            .0,
            held: Mutex::default(),
            dir,
            by_hand,
        }
    }

    pub fn status(&self) -> UpdateStatus {
        self.status.borrow().clone()
    }

    pub fn subscribe(&self) -> watch::Receiver<UpdateStatus> {
        self.status.subscribe()
    }

    fn update(&self) -> AppResult<Update> {
        let held = self.held.lock().unwrap();
        held.update
            .clone()
            .ok_or_else(|| AppError::invalid("There is no newer version."))
    }

    fn file(&self, update: &Update) -> PathBuf {
        // a version is digits, dots and a few letters: the updater parsed it
        self.dir.join(&update.version)
    }

    /// Ask the newest release. One at work is not disturbed.
    pub async fn look(&self, builder: UpdaterBuilder) -> AppResult<UpdateStatus> {
        if matches!(
            self.status().phase,
            UpdatePhase::Getting | UpdatePhase::Installing
        ) {
            return Ok(self.status());
        }
        let updater = builder
            .target(target())
            .timeout(LOOK)
            .build()
            .map_err(said)?;
        let found = updater.check().await.map_err(said)?;
        let mut phase = UpdatePhase::None;
        match &found {
            None => {
                // what was here is installed now, or taken back
                let _ = tokio::fs::remove_dir_all(&self.dir).await;
            }
            Some(update) => {
                phase = UpdatePhase::Found;
                if let Ok(bytes) = tokio::fs::read(self.file(update)).await {
                    if !self.by_hand && update.verify(&bytes).is_ok() {
                        phase = UpdatePhase::Ready;
                    }
                }
            }
        }
        self.status.send_modify(|s| {
            s.phase = phase;
            s.version = found.as_ref().map(|u| u.version.clone());
            s.notes = found.as_ref().and_then(|u| u.body.clone());
            (s.got, s.total) = (0, None);
            s.looked_at = Some(chrono::Utc::now().timestamp_millis());
        });
        self.held.lock().unwrap().update = found;
        Ok(self.status())
    }

    /// Get the file and check its signature. `stop` ends it, and keeps nothing of it.
    pub async fn get(&self) -> AppResult<UpdateStatus> {
        let update = self.update()?;
        if self.by_hand {
            return Err(AppError::invalid("This Lycosa can't change itself."));
        }
        let stop = Arc::new(Notify::new());
        {
            let mut held = self.held.lock().unwrap();
            if self.status().phase != UpdatePhase::Found {
                return Ok(self.status()); // it comes already, or is here
            }
            held.stop = Some(stop.clone());
            self.status.send_modify(|s| {
                s.phase = UpdatePhase::Getting;
                (s.got, s.total) = (0, None);
            });
        }
        let heard = Mutex::new(Instant::now());
        let (mut got, mut told) = (0, None::<Instant>);
        let bytes = tokio::select! {
            bytes = update.download(
                |more, total| {
                    got += more as u64;
                    *heard.lock().unwrap() = Instant::now();
                    if told.is_none_or(|t| t.elapsed() >= TELL_EVERY) {
                        told = Some(Instant::now());
                        self.status.send_modify(|s| (s.got, s.total) = (got, total));
                    }
                },
                || {},
            ) => bytes.map(Some).map_err(said),
            () = stop.notified() => Ok(None),
            () = silence(&heard) => Err(said(Error::Network("silent".into()))),
        };
        let kept = match bytes {
            Ok(Some(bytes)) => self.keep(&update, &bytes).await.map(|()| true),
            Ok(None) => Ok(false),
            Err(error) => Err(error),
        };
        self.held.lock().unwrap().stop = None;
        self.status.send_modify(|s| {
            s.phase = if matches!(kept, Ok(true)) {
                UpdatePhase::Ready
            } else {
                UpdatePhase::Found
            };
        });
        kept.map(|_| self.status())
    }

    async fn keep(&self, update: &Update, bytes: &[u8]) -> AppResult<()> {
        let write = async {
            // an older one, that was never installed
            let _ = tokio::fs::remove_dir_all(&self.dir).await;
            tokio::fs::create_dir_all(&self.dir).await?;
            tokio::fs::write(self.file(update), bytes).await
        };
        write.await.map_err(|e| said(Error::Io(e)))
    }

    pub fn stop(&self) {
        if let Some(stop) = &self.held.lock().unwrap().stop {
            stop.notify_one();
        }
    }

    /// Install what is here. `before` ends all that holds the files of the old version. On
    /// Windows this never comes back: the installer runs, and starts the app again.
    pub async fn install(&self, before: impl std::future::Future<Output = ()>) -> AppResult<()> {
        let update = self.update()?;
        if self.status().phase != UpdatePhase::Ready {
            return Err(AppError::invalid("The new version isn't here yet."));
        }
        let bytes = match tokio::fs::read(self.file(&update)).await {
            // looked at before anything is stopped; the updater looks once more
            Ok(bytes) => update.verify(&bytes).map(|()| bytes),
            Err(e) => Err(Error::Io(e)),
        };
        let bytes = match bytes {
            Ok(bytes) => bytes,
            Err(error) => {
                let _ = tokio::fs::remove_dir_all(&self.dir).await;
                self.status.send_modify(|s| s.phase = UpdatePhase::Found);
                return Err(said(error));
            }
        };
        self.status
            .send_modify(|s| s.phase = UpdatePhase::Installing);
        before.await;
        let done = tokio::task::spawn_blocking(move || update.install(bytes)).await;
        let result = match done {
            Ok(result) => result.map_err(said),
            Err(e) => Err(said(Error::Io(std::io::Error::other(e)))),
        };
        if result.is_err() {
            self.status.send_modify(|s| s.phase = UpdatePhase::Ready);
        }
        result
    }
}

async fn silence(heard: &Mutex<Instant>) {
    loop {
        let quiet = heard.lock().unwrap().elapsed();
        if quiet >= SILENT {
            return;
        }
        tokio::time::sleep(SILENT - quiet).await;
    }
}

#[cfg(test)]
#[path = "updates_tests.rs"]
mod tests;
