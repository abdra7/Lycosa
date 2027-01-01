//! "Hey Prince" (ADR-100): the speech recognition of Windows listens for these two words on this
//! computer itself, while the user turned it on and no talk runs. It knows no other words, so
//! nothing that is said near it is written down, kept or sent anywhere.
#![cfg_attr(not(windows), allow(dead_code))]

use std::sync::mpsc::{channel, Sender};
use std::sync::{Mutex, MutexGuard};

use tauri::{AppHandle, Emitter};

/// The page hears this, and starts a talk.
pub const WAKE_CHANNEL: &str = "lycosa://voice-wake";
const NAME: &str = "hey prince";
/// What sounds like it. With these in its list it doesn't take every one of them for the name.
const OTHERS: [&str; 5] = [
    "hey princess",
    "hey friends",
    "hey Chris",
    "a prince",
    "the prints",
];

enum Word {
    Stop,
    /// Windows ended the listening by itself.
    Ended,
}

#[derive(Default)]
pub struct Wake {
    listening: Mutex<Option<Sender<Word>>>,
}

impl Wake {
    fn held(&self) -> MutexGuard<'_, Option<Sender<Word>>> {
        self.listening.lock().unwrap_or_else(|e| e.into_inner())
    }

    pub fn stop(&self) {
        if let Some(running) = self.held().take() {
            let _ = running.send(Word::Stop);
        }
    }

    /// Listen from now on. It says at once when this computer can't.
    pub fn start(&self, app: &AppHandle) -> Result<(), String> {
        let mut held = self.held();
        if held.is_some() {
            return Ok(());
        }
        let (words, come) = channel();
        let (ready, answer) = channel();
        let (app, own) = (app.clone(), words.clone());
        std::thread::spawn(move || {
            let heard = move || {
                let _ = app.emit(WAKE_CHANNEL, ());
            };
            system::listen(heard, own, come, ready);
        });
        answer
            .recv()
            .unwrap_or_else(|_| Err("The speech recognition of Windows doesn't start".into()))?;
        *held = Some(words);
        Ok(())
    }
}

fn is_the_name(text: &str) -> bool {
    text.trim().eq_ignore_ascii_case(NAME)
}

#[cfg(windows)]
mod system {
    use std::sync::mpsc::{Receiver, Sender};
    use std::time::{Duration, Instant};

    use windows::core::{Ref, Result, HSTRING};
    use windows::Foundation::{TimeSpan, TypedEventHandler};
    use windows::Globalization::Language;
    use windows::Media::SpeechRecognition::{
        SpeechContinuousRecognitionResultGeneratedEventArgs, SpeechContinuousRecognitionSession,
        SpeechRecognitionConfidence, SpeechRecognitionListConstraint,
        SpeechRecognitionResultStatus, SpeechRecognizer,
    };
    use windows_collections::IIterable;

    use super::{is_the_name, Word, NAME, OTHERS};

    const NO_ENGLISH: &str = "Windows needs its English speech for this. Add it in the settings \
        of Windows, under Time & language, Language & region: English, with Speech";
    /// It ended by itself so often in a row: then it doesn't work here.
    const ENDS: u32 = 5;

    fn english() -> Result<Option<Language>> {
        for language in SpeechRecognizer::SupportedGrammarLanguages()? {
            if language
                .LanguageTag()?
                .to_string()
                .to_lowercase()
                .starts_with("en")
            {
                return Ok(Some(language));
            }
        }
        Ok(None)
    }

    fn prepared(language: &Language) -> Result<Option<SpeechRecognizer>> {
        let recognizer = SpeechRecognizer::Create(language)?;
        let phrases: Vec<HSTRING> = [NAME]
            .iter()
            .chain(OTHERS.iter())
            .map(|p| HSTRING::from(*p))
            .collect();
        let list = SpeechRecognitionListConstraint::Create(&IIterable::<HSTRING>::from(phrases))?;
        recognizer.Constraints()?.Append(&list)?;
        let status = recognizer.CompileConstraintsAsync()?.join()?.Status()?;
        Ok((status == SpeechRecognitionResultStatus::Success).then_some(recognizer))
    }

    fn told(
        session: &SpeechContinuousRecognitionSession,
        heard: impl Fn() + Send + 'static,
        own: Sender<Word>,
    ) -> Result<()> {
        // without this it stops after 20 quiet seconds
        session.SetAutoStopSilenceTimeout(TimeSpan {
            Duration: 24 * 3_600 * 10_000_000,
        })?;
        let result = move |given: Ref<'_, SpeechContinuousRecognitionResultGeneratedEventArgs>| {
            let result = given.ok()?.Result()?;
            if result.Confidence()? == SpeechRecognitionConfidence::High
                && is_the_name(&result.Text()?.to_string())
            {
                heard();
            }
            Ok(())
        };
        session.ResultGenerated(&TypedEventHandler::new(move |_, given| result(given)))?;
        session.Completed(&TypedEventHandler::new(move |_, _| {
            let _ = own.send(Word::Ended);
            Ok(())
        }))?;
        Ok(())
    }

    /// In a thread of its own, until it is told to stop.
    pub fn listen(
        heard: impl Fn() + Send + 'static,
        own: Sender<Word>,
        come: Receiver<Word>,
        ready: Sender<std::result::Result<(), String>>,
    ) {
        let begin = || -> Result<std::result::Result<_, String>> {
            let Some(language) = english()? else {
                return Ok(Err(NO_ENGLISH.into()));
            };
            let Some(recognizer) = prepared(&language)? else {
                return Ok(Err("Windows can't listen for these words now".into()));
            };
            let session = recognizer.ContinuousRecognitionSession()?;
            told(&session, heard, own)?;
            session.StartAsync()?.join()?;
            Ok(Ok((recognizer, session)))
        };
        let (_recognizer, session) = match begin() {
            Ok(Ok(running)) => {
                let _ = ready.send(Ok(()));
                running
            }
            Ok(Err(why)) => {
                let _ = ready.send(Err(why));
                return;
            }
            Err(error) => {
                let _ = ready.send(Err(format!(
                    "The speech recognition of Windows doesn't start: {error}"
                )));
                return;
            }
        };
        let (mut began, mut ends) = (Instant::now(), 0);
        while let Ok(word) = come.recv() {
            match word {
                Word::Stop => break,
                Word::Ended => {
                    ends = if began.elapsed() < Duration::from_secs(5) {
                        ends + 1
                    } else {
                        0
                    };
                    let again = || session.StartAsync()?.join();
                    began = Instant::now();
                    if ends > ENDS || again().is_err() {
                        log::warn!("the listening for the name ended");
                        return;
                    }
                }
            }
        }
        let _ = session.StopAsync().and_then(|stop| stop.join());
    }
}

#[cfg(not(windows))]
mod system {
    use std::sync::mpsc::{Receiver, Sender};

    use super::Word;

    pub fn listen(
        _heard: impl Fn() + Send + 'static,
        _own: Sender<Word>,
        _come: Receiver<Word>,
        ready: Sender<Result<(), String>>,
    ) {
        let _ = ready.send(Err("Only Windows can listen for a name until now".into()));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_name_wakes_it() {
        assert!(is_the_name("Hey Prince"));
        assert!(OTHERS.iter().all(|other| !is_the_name(other)));
    }
}
