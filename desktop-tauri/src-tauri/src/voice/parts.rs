//! The second way to talk (ADR-099): instead of an open line, the controller is asked for each
//! part of an exchange. Here is the stand-in for the line: it finds out when the user speaks,
//! and then gives the talk the same messages that a live model gives.

use std::collections::VecDeque;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use base64::engine::general_purpose::STANDARD as BASE64;
use base64::Engine;
use futures_util::future::BoxFuture;
use serde_json::{json, Value};
use tokio::sync::mpsc::{unbounded_channel, UnboundedReceiver, UnboundedSender};

use super::line::{path, Came, Link, Post, QUICK};
use super::sound::{at_the_line, FRAME};

/// A voice of this computer: it gives the sound of a sentence. It takes its time.
pub type Here = Arc<dyn Fn(&str) -> Result<Vec<i16>, String> + Send + Sync>;

const THINKS_WITHIN: Duration = Duration::from_secs(4 * 60);
/// Faults in a row that end a talk.
const FAULTS: u32 = 3;

// --- when the user speaks ----------------------------------------------------------

// in frames of 40 ms
const BEFORE: usize = 8;
const LATELY: usize = 6;
const LOUD: usize = 4;
const PAUSE: usize = 18;
const WITHOUT_A_GAP: usize = 125;
const LONGEST: usize = 1_125;
/// Quieter than this nobody speaks, also in a silent room.
const LEAST: f32 = 150.0;

pub enum Notes {
    Nothing,
    Began,
    /// The words, and when they began; None: it was only noise.
    Over(Option<(Vec<i16>, Instant)>),
}

struct Speaking {
    samples: Vec<i16>,
    began: Instant,
    quiet: usize,
    /// Since the last gap between two words, and the quietest of it.
    on: usize,
    lowest: f32,
}

/// Tells speech from the noise of the room by how loud it is. It learns the noise.
pub struct Ear {
    noise: f32,
    before: VecDeque<Vec<i16>>,
    lately: VecDeque<bool>,
    speaking: Option<Speaking>,
}

fn strength(frame: &[i16]) -> f32 {
    let sum: f64 = frame.iter().map(|s| f64::from(*s).powi(2)).sum();
    (sum / frame.len().max(1) as f64).sqrt() as f32
}

impl Ear {
    pub fn new() -> Self {
        Self {
            noise: 80.0,
            before: VecDeque::new(),
            lately: VecDeque::new(),
            speaking: None,
        }
    }

    pub fn hear(&mut self, frame: Vec<i16>) -> Notes {
        let strong = strength(&frame);
        let edge = (self.noise * 3.0).max(LEAST);
        let Some(now) = &mut self.speaking else {
            let loud = strong > edge;
            // silence itself is a microphone that is held shut, and no room
            if strong > 0.0 && strong < self.noise {
                self.noise += (strong - self.noise) * 0.3;
            } else if strong > 0.0 && !loud {
                self.noise += (strong - self.noise) * 0.05;
            }
            self.before.push_back(frame);
            self.lately.push_back(loud);
            while self.before.len() > BEFORE {
                self.before.pop_front();
            }
            while self.lately.len() > LATELY {
                self.lately.pop_front();
            }
            if self.lately.iter().filter(|l| **l).count() < LOUD {
                return Notes::Nothing;
            }
            self.lately.clear();
            self.speaking = Some(Speaking {
                samples: self.before.drain(..).flatten().collect(),
                began: Instant::now(),
                quiet: 0,
                on: 0,
                lowest: f32::MAX,
            });
            return Notes::Began;
        };
        now.samples.extend_from_slice(&frame);
        if strong > edge * 0.7 {
            now.quiet = 0;
            now.on += 1;
            now.lowest = now.lowest.min(strong);
        } else {
            now.quiet += 1;
            (now.on, now.lowest) = (0, f32::MAX);
        }
        if now.on > WITHOUT_A_GAP {
            // nobody speaks for five seconds without the smallest gap: something began to hum
            self.noise = now.lowest;
            self.speaking = None;
            return Notes::Over(None);
        }
        if now.quiet < PAUSE && now.samples.len() < LONGEST * FRAME {
            return Notes::Nothing;
        }
        let words = self.speaking.take().map(|s| (s.samples, s.began));
        Notes::Over(words)
    }
}

// --- the stand-in ------------------------------------------------------------------

enum Turn {
    Words(Vec<i16>, Instant),
    Results(Vec<Value>),
    Note(String),
}

/// What one exchange needs, in a task of its own.
#[derive(Clone)]
struct With {
    id: String,
    post: Post,
    /// None: this computer itself reads.
    provider_reads: bool,
    here: Here,
    give: UnboundedSender<Came>,
    /// It reads aloud now, or did since the user last spoke.
    sounded: Arc<AtomicBool>,
    /// When it last began to say something: words from before are no answer to it.
    said_at: Arc<Mutex<Option<Instant>>>,
}

pub fn open(id: &str, post: Post, here: Here, line: &Value) -> Link {
    let (send, out) = unbounded_channel();
    let (give, receive) = unbounded_channel();
    let with = With {
        id: id.into(),
        post,
        provider_reads: line["here"].as_bool() != Some(true),
        here,
        give,
        sounded: Arc::default(),
        said_at: Arc::default(),
    };
    tokio::spawn(stand_in(with, out));
    Link { send, receive }
}

async fn stand_in(with: With, mut out: UnboundedReceiver<Value>) {
    let mut ear = Ear::new();
    let mut waits: VecDeque<Turn> = VecDeque::new();
    let mut pictures: Vec<Value> = Vec::new();
    let mut now: Option<BoxFuture<'static, Result<bool, String>>> = None;
    let mut faults = 0;
    // the model waits for what came of an action, and gets that before new words
    let mut acts = false;
    loop {
        if now.is_none() && !acts {
            if let Some(turn) = waits.pop_front() {
                with.sounded.store(false, Ordering::SeqCst);
                with.tell(Came::Thinks(true));
                now = Some(Box::pin(exchange(with.clone(), turn)));
            }
        }
        tokio::select! {
            message = out.recv() => {
                let Some(message) = message else { return };
                let given = &message["realtimeInput"];
                if let Some(sound) = given["audio"]["data"].as_str() {
                    match ear.hear(samples_of(sound)) {
                        Notes::Nothing | Notes::Over(None) => {}
                        Notes::Over(Some((words, began))) => waits.push_back(Turn::Words(words, began)),
                        Notes::Began => if with.sounded.swap(false, Ordering::SeqCst) {
                            // the user speaks into it: the rest of this answer is not read
                            now = None;
                            with.message(json!({ "serverContent": { "interrupted": true } }));
                            with.tell(Came::Thinks(false));
                        },
                    }
                } else if given["video"].is_object() {
                    pictures.push(json!({
                        "media_type": given["video"]["mimeType"], "data": given["video"]["data"],
                    }));
                } else if let Some(note) = given["text"].as_str() {
                    waits.push_back(Turn::Note(note.into()));
                } else if let Some(answers) = message["toolResponse"]["functionResponses"].as_array() {
                    acts = false;
                    waits.push_front(Turn::Results(results(answers, &mut pictures)));
                }
            }
            done = async { match now.as_mut() { Some(now) => now.await, None => std::future::pending().await } } => {
                now = None;
                with.tell(Came::Thinks(false));
                match done {
                    Ok(wants) => (faults, acts) = (0, wants),
                    Err(why) => {
                        faults += 1;
                        if faults >= FAULTS {
                            with.tell(Came::Over(why));
                            return;
                        }
                        with.tell(Came::Trouble(why));
                        with.message(json!({ "serverContent": { "turnComplete": true } }));
                    }
                }
            }
        }
    }
}

fn samples_of(sound: &str) -> Vec<i16> {
    let bytes = BASE64.decode(sound).unwrap_or_default();
    let (twos, _) = bytes.as_chunks::<2>();
    twos.iter().map(|two| i16::from_le_bytes(*two)).collect()
}

/// As the controller takes them; the pictures that came before belong to the last one.
fn results(answers: &[Value], pictures: &mut Vec<Value>) -> Vec<Value> {
    let mut all: Vec<Value> = answers
        .iter()
        .map(|a| json!({ "id": a["id"], "name": a["name"], "answer": a["response"] }))
        .collect();
    if let (Some(last), Some(picture)) = (all.last_mut(), pictures.pop()) {
        last["picture"] = picture;
    }
    pictures.clear();
    all
}

impl With {
    fn tell(&self, came: Came) {
        let _ = self.give.send(came);
    }

    fn message(&self, message: Value) {
        self.tell(Came::Message(message));
    }

    async fn ask(&self, what: &str, body: Value, within: Duration) -> Result<Value, String> {
        (self.post)(path(&self.id, what), body, within)
            .await
            .map_err(|error| error.to_string())
    }

    /// The sound of one sentence. When the provider's voice fails, a voice of this computer
    /// goes on; the second value says why.
    async fn aloud(&self, text: &str) -> (Option<Vec<i16>>, Option<String>) {
        let mut trouble = None;
        if self.provider_reads {
            match self.ask("aloud", json!({ "text": text }), QUICK).await {
                Ok(out) => {
                    let rate = out["rate"].as_u64().unwrap_or(0) as u32;
                    let samples = samples_of(out["sound"].as_str().unwrap_or_default());
                    return (Some(at_the_line(rate, samples)), None);
                }
                Err(why) => trouble = Some(why),
            }
        }
        let (here, sentence) = (self.here.clone(), text.to_string());
        match tokio::task::spawn_blocking(move || here(&sentence)).await {
            Ok(Ok(samples)) => (Some(samples), trouble),
            Ok(Err(why)) => (None, trouble.or(Some(why))),
            Err(_) => (None, trouble),
        }
    }
}

/// Whether the model wants something done.
async fn exchange(with: With, turn: Turn) -> Result<bool, String> {
    let body = match turn {
        Turn::Words(samples, began) => {
            let bytes: Vec<u8> = samples.iter().flat_map(|s| s.to_le_bytes()).collect();
            let sound = json!({ "sound": BASE64.encode(bytes) });
            let out = with.ask("hear", sound, QUICK).await?;
            let text = out["text"].as_str().unwrap_or_default().trim().to_string();
            if text.is_empty() {
                return Ok(false);
            }
            let said_at = *with.said_at.lock().unwrap_or_else(|e| e.into_inner());
            let early = said_at.is_some_and(|at| began < at);
            with.message(json!({ "serverContent": { "inputTranscription": {
                "text": text, "early": early,
            } } }));
            json!({ "heard": text })
        }
        Turn::Results(results) => json!({ "results": results }),
        Turn::Note(note) => json!({ "note": note }),
    };
    let out = with.ask("think", body, THINKS_WITHIN).await?;
    let said = out["said"].as_str().unwrap_or_default();
    if !said.is_empty() {
        *with.said_at.lock().unwrap_or_else(|e| e.into_inner()) = Some(Instant::now());
        with.message(json!({ "serverContent": { "outputTranscription": { "text": said } } }));
    }
    if out["calls"].as_array().is_some_and(|c| !c.is_empty()) {
        // what it says beside an action is only written: the answer comes after it
        with.message(json!({ "toolCall": { "functionCalls": out["calls"] } }));
        return Ok(true);
    }
    let mut told = false;
    for sentence in out["aloud"].as_array().into_iter().flatten() {
        with.sounded.store(true, Ordering::SeqCst);
        let (sound, trouble) = with.aloud(sentence.as_str().unwrap_or_default()).await;
        if let Some(why) = trouble.filter(|_| !told) {
            told = true;
            with.tell(Came::Trouble(why));
        }
        let Some(samples) = sound else { break }; // the words stand in the panel
        let bytes: Vec<u8> = samples.iter().flat_map(|s| s.to_le_bytes()).collect();
        with.message(json!({ "serverContent": { "modelTurn": { "parts": [
            { "inlineData": { "data": BASE64.encode(bytes) } },
        ] } } }));
    }
    with.message(json!({ "serverContent": { "turnComplete": true } }));
    Ok(false)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A frame as loud as `strong`.
    fn frame(strong: i16) -> Vec<i16> {
        (0..FRAME)
            .map(|n| if n % 2 == 0 { strong } else { -strong })
            .collect()
    }

    fn hear(ear: &mut Ear, strong: i16, frames: usize) -> Vec<Notes> {
        (0..frames)
            .map(|_| ear.hear(frame(strong)))
            .filter(|n| !matches!(n, Notes::Nothing))
            .collect()
    }

    #[test]
    fn words_begin_with_what_was_before_them_and_end_with_a_pause() {
        let mut ear = Ear::new();
        assert!(hear(&mut ear, 40, 50).is_empty());
        assert!(matches!(hear(&mut ear, 2_000, 20)[..], [Notes::Began]));
        assert!(hear(&mut ear, 40, PAUSE - 1).is_empty());
        assert!(
            hear(&mut ear, 2_000, 10).is_empty(),
            "a short pause ends nothing"
        );
        let over = hear(&mut ear, 40, PAUSE);
        let [Notes::Over(Some((words, _)))] = &over[..] else {
            panic!("no words")
        };
        assert_eq!(
            words.len(),
            (BEFORE - LOUD + 20 + PAUSE - 1 + 10 + PAUSE) * FRAME
        );
    }

    #[test]
    fn a_click_and_a_loud_room_are_no_words() {
        let mut ear = Ear::new();
        assert!(hear(&mut ear, 5_000, 2).is_empty());
        assert!(hear(&mut ear, 40, 50).is_empty());
        // a fan goes on: it is heard once, and then known
        let notes = hear(&mut ear, 900, 400);
        assert!(matches!(notes[..], [Notes::Began, Notes::Over(None)]));
        assert!(matches!(hear(&mut ear, 6_000, 10)[..], [Notes::Began]));
    }

    #[test]
    fn a_closed_microphone_teaches_nothing() {
        let mut ear = Ear::new();
        hear(&mut ear, 0, 500);
        assert!(ear.noise > 50.0);
    }
}
