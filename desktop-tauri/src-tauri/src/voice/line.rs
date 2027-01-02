//! One talk with the voice assistant (ADR-095): the open line to the model, and what goes over
//! it. What the model wants to do is the controller's to decide; this only carries it there and
//! back, together with the words that the user said since a question was asked aloud.

use std::collections::HashSet;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use base64::engine::general_purpose::STANDARD as BASE64;
use base64::Engine;
use futures_util::future::BoxFuture;
use futures_util::{SinkExt, StreamExt};
use serde::Serialize;
use serde_json::{json, Value};
use tokio::net::TcpStream;
use tokio::sync::{mpsc, oneshot};
use tokio_tungstenite::tungstenite::Message;
use tokio_tungstenite::{MaybeTlsStream, WebSocketStream};

use super::parts::{self, Here};
use super::sound::{level, Ears, Heard, Mouth};
use crate::error::AppResult;

/// Nobody said anything for so long: the microphone closes.
const NOBODY: Duration = Duration::from_secs(5 * 60);
const SETUP_WITHIN: Duration = Duration::from_secs(20);
/// The app answers for what it does itself.
const APP_WITHIN: Duration = Duration::from_secs(3 * 60);
/// An action can be a long command.
const ACTION_WITHIN: Duration = Duration::from_secs(11 * 60);
/// A yes is often written down a moment after the model reacted to it.
const WORDS_WITHIN: Duration = Duration::from_millis(2_500);
const WORDS_CALM: Duration = Duration::from_millis(350);
const GOODBYE_WITHIN: Duration = Duration::from_secs(10);
const MOST_LINES: u32 = 4; // tries in a row
const ANSWERED: &str = "user_answered";
const PRESS: &str = "press_in_lycosa";

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum State {
    Connecting,
    Listening,
    Thinking,
    Speaking,
    Working,
    Asks,
    Ended,
}

/// What the page is told. Nothing of the line itself: no address and no token.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Told {
    State {
        state: State,
        #[serde(skip_serializing_if = "Option::is_none")]
        why: Option<String>,
    },
    Began {
        session_id: String,
    },
    Words {
        by_user: bool,
        text: String,
    },
    /// Something went wrong, and the talk goes on.
    Trouble {
        text: String,
    },
    /// An exchange is over and kept.
    Kept,
    Level {
        level: f32,
    },
    Acts {
        tool: String,
    },
    /// The page does this itself and answers with `voice_answer`.
    App {
        id: u64,
        name: String,
        arguments: Value,
    },
}

/// What the page wants of a running talk.
pub enum Wish {
    Stop,
    /// The assistant stops speaking and listens.
    Hush,
    Answer {
        id: u64,
        answer: Value,
    },
    /// The user answered the open question with a click.
    Clicked,
}

pub type Tell = Arc<dyn Fn(Told) + Send + Sync>;
pub type Post =
    Arc<dyn Fn(String, Value, Duration) -> BoxFuture<'static, AppResult<Value>> + Send + Sync>;

pub struct Talk {
    /// What `POST /voice/talks` takes: the account, the model, the voice, when it asks.
    pub wanted: Value,
    /// The user has a headset: the assistant doesn't hear itself and can be interrupted.
    pub headset: bool,
    pub post: Post,
    pub tell: Tell,
    pub wishes: mpsc::UnboundedReceiver<Wish>,
    pub listen: Box<dyn FnOnce() -> Result<Ears, String> + Send>,
    pub mouth: Box<dyn Mouth>,
    /// The voice of this computer, for a talk without a live model.
    pub here: Here,
    pub locked: fn() -> bool,
}

/// What the two ways of a talk have in common: the messages of a live model (ADR-095), from it
/// or from the stand-in for it (ADR-099). Dropped, the line is closed.
pub struct Link {
    pub send: mpsc::UnboundedSender<Value>,
    pub receive: mpsc::UnboundedReceiver<Came>,
}

pub enum Came {
    Message(Value),
    /// The stand-in works on what was said.
    Thinks(bool),
    Trouble(String),
    /// It can't go on.
    Over(String),
}

type Socket = WebSocketStream<MaybeTlsStream<TcpStream>>;

struct Call {
    id: String,
    name: String,
    arguments: Value,
}

enum Job {
    Words { heard: String, said: String },
    Calls(Vec<Call>),
    Clicked,
}

enum Did {
    Kept,
    Acts(String),
    App {
        name: String,
        arguments: Value,
        answer: oneshot::Sender<Value>,
    },
    /// The answers for the model, the pictures that go before them, and whether a question is open.
    Calls {
        answers: Vec<(Call, Value)>,
        pictures: Vec<Value>,
        asks: bool,
    },
    Clicked {
        answer: Value,
        asks: bool,
    },
}

/// The words since the open question was asked aloud.
#[derive(Default)]
struct Since {
    open: bool,
    aloud: bool,
    words: String,
    at: Option<Instant>,
    /// The user's words in this turn of the talk, for the card of another agent.
    lately: String,
    heard: Option<Instant>,
}

impl Since {
    fn ask(&mut self, open: bool) {
        *self = Self {
            open,
            lately: std::mem::take(&mut self.lately),
            heard: self.heard,
            ..Self::default()
        };
    }

    fn hear(&mut self, text: &str) {
        self.lately.push_str(text);
        self.heard = Some(Instant::now());
        if self.open && self.aloud {
            self.words.push_str(text);
            self.at = Some(Instant::now());
        }
    }
}

fn lock<T>(shared: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    shared.lock().unwrap_or_else(|e| e.into_inner())
}

/// What can go wrong with a line, in words for the user. Never the address: it holds the token.
enum Lost {
    /// Closed before it began: an older model may not know all of the setup.
    Refused(String),
    Broken,
}

async fn open(line: &Value) -> Result<Link, Lost> {
    let (Some(url), Some(token)) = (line["url"].as_str(), line["token"].as_str()) else {
        return Err(Lost::Refused("The controller gave no line".into()));
    };
    let token: String = url::form_urlencoded::byte_serialize(token.as_bytes()).collect();
    let connecting = tokio_tungstenite::connect_async(format!("{url}?access_token={token}"));
    let (mut socket, _) = tokio::time::timeout(SETUP_WITHIN, connecting)
        .await
        .map_err(|_| Lost::Broken)?
        .map_err(|_| Lost::Broken)?;
    let setup = Message::text(line["setup"].to_string());
    socket.send(setup).await.map_err(|_| Lost::Broken)?;
    let ready = async {
        while let Some(message) = socket.next().await {
            match message {
                Ok(Message::Close(frame)) => {
                    let why = frame.map(|f| f.reason.to_string()).unwrap_or_default();
                    return Err(Lost::Refused(why));
                }
                Ok(message) => {
                    if read(&message).is_some_and(|m| m.get("setupComplete").is_some()) {
                        return Ok(());
                    }
                }
                Err(_) => break,
            }
        }
        Err(Lost::Broken)
    };
    tokio::time::timeout(SETUP_WITHIN, ready)
        .await
        .map_err(|_| Lost::Broken)??;
    let (send, out) = mpsc::unbounded_channel();
    let (give, receive) = mpsc::unbounded_channel();
    tokio::spawn(carry(socket, out, give));
    Ok(Link { send, receive })
}

/// Between the open line and the talk, until one of them is done.
async fn carry(
    socket: Socket,
    mut out: mpsc::UnboundedReceiver<Value>,
    give: mpsc::UnboundedSender<Came>,
) {
    let (mut send, mut receive) = socket.split();
    loop {
        tokio::select! {
            message = out.recv() => match message {
                Some(message) => if send.send(Message::text(message.to_string())).await.is_err() {
                    return;
                },
                None => {
                    let _ = send.close().await;
                    return;
                }
            },
            message = receive.next() => match message {
                Some(Ok(Message::Close(_))) | Some(Err(_)) | None => return,
                Some(Ok(message)) => if let Some(said) = read(&message) {
                    let _ = give.send(Came::Message(said));
                },
            },
        }
    }
}

fn read(message: &Message) -> Option<Value> {
    match message {
        Message::Text(text) => serde_json::from_str(text.as_str()).ok(),
        Message::Binary(bytes) => serde_json::from_slice(bytes).ok(),
        _ => None,
    }
}

/// What a provider says when it closes a line, as one short sentence.
fn in_words(why: &str) -> String {
    let small = why.to_lowercase();
    if small.contains("quota") || small.contains("exhausted") || small.contains("billing") {
        "The quota of this account is used up for now. Try again later, or choose another account"
            .into()
    } else if small.contains("not found") || small.contains("not supported") {
        "This account can't use the chosen voice model. Choose another one in Settings, Voice assistant".into()
    } else if why.trim().is_empty() {
        "The line to the voice model broke off".into()
    } else {
        let short: String = why.chars().filter(|c| !c.is_control()).take(200).collect();
        format!("The voice model closed the line: {short}")
    }
}

/// The path of the running talk, without its secrets.
pub fn path(talk: &str, what: &str) -> String {
    format!("/api/v1/voice/talks/{talk}/{what}")
}

pub const QUICK: Duration = Duration::from_secs(40);

pub async fn run(talk: Talk) {
    let (post, tell) = (talk.post.clone(), talk.tell.clone());
    tell(Told::State {
        state: State::Connecting,
        why: None,
    });
    let began = Instant::now();
    let made = match post("/api/v1/voice/talks".into(), talk.wanted.clone(), QUICK).await {
        Ok(made) => made,
        Err(error) => {
            tell(Told::State {
                state: State::Ended,
                why: Some(error.to_string()),
            });
            return;
        }
    };
    let id = made["talk"].as_str().unwrap_or_default().to_string();
    tell(Told::Began {
        session_id: made["session_id"].as_str().unwrap_or_default().into(),
    });
    let mut running = Running::new(talk, id.clone());
    let why = running.hold(made["line"].clone()).await;
    running.mouth.quiet();
    // the microphone is closed here, before anything else is waited for
    running.ears = None;
    let end = json!({
        "seconds": began.elapsed().as_secs(),
        "why": why,
        "usage": running.used.public(),
    });
    tell(Told::State {
        state: State::Ended,
        why,
    });
    drop(running.jobs.take());
    if let Some(worker) = running.worker.take() {
        // the last words are written down before the talk is closed
        let _ = tokio::time::timeout(Duration::from_secs(5), worker).await;
    }
    if let Err(error) = post(path(&id, "end"), end, QUICK).await {
        log::warn!("the end of a talk was not written down: {error}");
    }
}

#[derive(Default)]
struct Used {
    now: Value,
    prompt: u64,
    answer: u64,
    total: u64,
    thoughts: u64,
}

impl Used {
    fn turn(&mut self) {
        let now = std::mem::take(&mut self.now);
        let count = |key: &str| now[key].as_u64().unwrap_or(0);
        self.prompt += count("promptTokenCount") + count("toolUsePromptTokenCount");
        self.answer += count("responseTokenCount");
        self.thoughts += count("thoughtsTokenCount");
        self.total += count("totalTokenCount");
    }

    fn public(&mut self) -> Value {
        self.turn();
        json!({
            "prompt_tokens": self.prompt,
            "completion_tokens": self.answer,
            "total_tokens": self.total,
            "reasoning_tokens": self.thoughts,
        })
    }
}

struct Running {
    id: String,
    wanted: Value,
    headset: bool,
    post: Post,
    tell: Tell,
    wishes: mpsc::UnboundedReceiver<Wish>,
    listen: Option<Box<dyn FnOnce() -> Result<Ears, String> + Send>>,
    ears: Option<Ears>,
    mouth: Box<dyn Mouth>,
    here: Here,
    locked: fn() -> bool,
    jobs: Option<mpsc::UnboundedSender<Job>>,
    worker: Option<tokio::task::JoinHandle<()>>,
    done: mpsc::UnboundedReceiver<Did>,
    since: Arc<Mutex<Since>>,
    state: State,
    heard: String,
    said: String,
    spoke: Instant,
    last_heard: Option<Instant>,
    /// Jobs that the model waits for.
    busy: usize,
    cancelled: HashSet<String>,
    /// The user wanted quiet: the rest of this answer isn't played.
    hushed: bool,
    turn_over: bool,
    /// The stand-in for a live model works on what was said.
    thinks: bool,
    goodbye: Option<Instant>,
    handle: Option<String>,
    leaving: bool,
    used: Used,
    apps: u64,
    app: Option<(u64, oneshot::Sender<Value>)>,
}

/// Why the loop over one line ended.
enum Over {
    Talk(Option<String>),
    Line,
}

impl Running {
    fn new(talk: Talk, id: String) -> Self {
        let (jobs, queue) = mpsc::unbounded_channel();
        let (finished, done) = mpsc::unbounded_channel();
        let since = Arc::new(Mutex::new(Since::default()));
        let worker = tokio::spawn(work(
            id.clone(),
            talk.post.clone(),
            queue,
            finished,
            since.clone(),
        ));
        Self {
            id,
            wanted: talk.wanted,
            headset: talk.headset,
            post: talk.post,
            tell: talk.tell,
            wishes: talk.wishes,
            listen: Some(talk.listen),
            ears: None,
            mouth: talk.mouth,
            here: talk.here,
            locked: talk.locked,
            jobs: Some(jobs),
            worker: Some(worker),
            done,
            since,
            state: State::Connecting,
            heard: String::new(),
            said: String::new(),
            spoke: Instant::now(),
            last_heard: None,
            busy: 0,
            cancelled: HashSet::new(),
            hushed: false,
            turn_over: true,
            thinks: false,
            goodbye: None,
            handle: None,
            leaving: false,
            used: Used::default(),
            apps: 0,
            app: None,
        }
    }

    /// Keep the talk going, over as many lines as it takes. Returns why it ended; None: the
    /// user ended it.
    async fn hold(&mut self, first: Value) -> Option<String> {
        let (mut line, mut tries, mut plain) = (first, 0, false);
        loop {
            let opened = if line["parts"].as_bool() == Some(true) {
                let (post, here) = (self.post.clone(), self.here.clone());
                Ok(parts::open(&self.id, post, here, &line))
            } else {
                open(&line).await
            };
            match opened {
                Ok(link) => {
                    if self.ears.is_none() {
                        match self.listen.take().map(|listen| listen()) {
                            Some(Ok(ears)) => self.ears = Some(ears),
                            Some(Err(why)) => return Some(why),
                            None => return Some("The microphone is closed".into()),
                        }
                    }
                    let opened = Instant::now();
                    self.leaving = false;
                    self.show();
                    match self.talk(link).await {
                        Over::Talk(why) => return why,
                        Over::Line => {}
                    }
                    if opened.elapsed() > Duration::from_secs(30) {
                        tries = 0;
                    }
                    if self.handle.is_none() {
                        return Some(in_words(""));
                    }
                }
                Err(Lost::Refused(why)) => {
                    if plain || self.handle.is_some() && tries > 0 {
                        return Some(in_words(&why));
                    }
                    plain = true;
                }
                Err(Lost::Broken) => {}
            }
            tries += 1;
            if tries >= MOST_LINES {
                return Some("There is no way to the voice model now. Check the internet".into());
            }
            self.set(State::Connecting);
            tokio::time::sleep(Duration::from_millis(300 * u64::from(tries - 1))).await;
            if let Ok(Wish::Stop) = self.wishes.try_recv() {
                return None;
            }
            let mut wanted = self.wanted.clone();
            wanted["handle"] = json!(self.handle);
            wanted["plain"] = json!(plain);
            line = match (self.post)(path(&self.id, "line"), wanted, QUICK).await {
                Ok(line) => line,
                Err(error) => return Some(error.to_string()),
            };
        }
    }

    async fn talk(&mut self, link: Link) -> Over {
        let Link { send, mut receive } = link;
        let mut tick = tokio::time::interval(Duration::from_millis(100));
        tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
        let mut ticks = 0u32;
        let mut loud = 0.0f32;
        loop {
            let mut out: Vec<Value> = Vec::new();
            let ears = self.ears.as_mut().map(|e| &mut e.frames);
            tokio::select! {
                biased;
                wish = self.wishes.recv() => match wish {
                    None | Some(Wish::Stop) => return Over::Talk(None),
                    Some(Wish::Hush) => {
                        self.mouth.quiet();
                        self.hushed = !self.turn_over;
                    }
                    Some(Wish::Answer { id, answer }) => {
                        if self.app.as_ref().is_some_and(|(wanted, _)| *wanted == id) {
                            if let Some((_, give)) = self.app.take() {
                                let _ = give.send(answer);
                            }
                        }
                    }
                    Some(Wish::Clicked) => {
                        if lock(&self.since).open && self.busy == 0 {
                            self.job(Job::Clicked);
                        }
                    }
                },
                did = self.done.recv() => if let Some(did) = did { self.did(did, &mut out) },
                came = receive.recv() => match came {
                    None => return Over::Line,
                    Some(Came::Message(said)) => self.hear_the_line(&said),
                    Some(Came::Thinks(on)) => self.thinks = on,
                    Some(Came::Trouble(text)) => (self.tell)(Told::Trouble { text }),
                    Some(Came::Over(why)) => return Over::Talk(Some(why)),
                },
                frame = async { match ears { Some(frames) => frames.recv().await, None => None } } => match frame {
                    Some(Heard::Frame(mut frame)) => {
                        // without a headset the assistant would hear and answer itself
                        if !self.headset && self.mouth.speaking() {
                            frame.fill(0);
                        }
                        loud = loud.max(level(&frame));
                        let bytes: Vec<u8> = frame.iter().flat_map(|s| s.to_le_bytes()).collect();
                        out.push(json!({ "realtimeInput": { "audio": {
                            "data": BASE64.encode(bytes), "mimeType": "audio/pcm;rate=16000",
                        } } }));
                    }
                    Some(Heard::Fault(why)) => return Over::Talk(Some(why)),
                    None => return Over::Talk(Some("The microphone is closed".into())),
                },
                _ = tick.tick() => {
                    ticks += 1;
                    (self.tell)(Told::Level { level: std::mem::take(&mut loud) });
                    if self.mouth.speaking() || self.busy > 0 || self.thinks {
                        self.spoke = Instant::now();
                    }
                    if ticks.is_multiple_of(10) && (self.locked)() {
                        return Over::Talk(Some("This computer was locked".into()));
                    }
                    if self.spoke.elapsed() > NOBODY {
                        return Over::Talk(Some("Nobody said anything for 5 minutes".into()));
                    }
                    if let Some(at) = self.goodbye {
                        let silent = self.turn_over && self.busy == 0 && !self.mouth.speaking();
                        if silent && at.elapsed() > Duration::from_millis(700) || at.elapsed() > GOODBYE_WITHIN {
                            return Over::Talk(None);
                        }
                    }
                    if self.leaving && self.turn_over && self.busy == 0 && !self.mouth.speaking() && self.handle.is_some() {
                        return Over::Line;
                    }
                }
            }
            self.show();
            for message in out {
                if send.send(message).is_err() {
                    return Over::Line;
                }
            }
        }
    }

    fn set(&mut self, state: State) {
        if self.state != state {
            self.state = state;
            (self.tell)(Told::State { state, why: None });
        }
    }

    fn show(&mut self) {
        let asks = lock(&self.since).open;
        let state = if self.mouth.speaking() {
            State::Speaking
        } else if self.busy > 0 {
            State::Working
        } else if self.thinks {
            State::Thinking
        } else if asks {
            State::Asks
        } else if !self.heard.is_empty()
            && self.said.is_empty()
            && self
                .last_heard
                .is_some_and(|at| at.elapsed() > Duration::from_millis(500))
        {
            State::Thinking
        } else {
            State::Listening
        };
        self.set(state);
    }

    fn job(&mut self, job: Job) {
        if matches!(job, Job::Calls(_) | Job::Clicked) {
            self.busy += 1;
        }
        if let Some(jobs) = &self.jobs {
            let _ = jobs.send(job);
        }
    }

    fn keep_words(&mut self) {
        let (heard, said) = (
            std::mem::take(&mut self.heard),
            std::mem::take(&mut self.said),
        );
        if !(heard.trim().is_empty() && said.trim().is_empty()) {
            self.job(Job::Words { heard, said });
        }
    }

    fn hear_the_line(&mut self, message: &Value) {
        if let Some(used) = message.get("usageMetadata") {
            self.used.now = used.clone();
        }
        if let Some(update) = message.get("sessionResumptionUpdate") {
            if update["resumable"].as_bool() == Some(true) {
                self.handle = update["newHandle"]
                    .as_str()
                    .filter(|h| !h.is_empty())
                    .map(str::to_owned);
            }
        }
        if message.get("goAway").is_some() {
            self.leaving = true;
        }
        if let Some(content) = message.get("serverContent") {
            self.content(content);
        }
        if let Some(calls) = message["toolCall"]["functionCalls"].as_array() {
            let calls: Vec<Call> = calls
                .iter()
                .map(|c| Call {
                    id: c["id"].as_str().unwrap_or_default().into(),
                    name: c["name"].as_str().unwrap_or_default().into(),
                    arguments: if c["args"].is_object() {
                        c["args"].clone()
                    } else {
                        json!({})
                    },
                })
                .collect();
            self.keep_words(); // first what was asked for, then what was done
            self.job(Job::Calls(calls));
        }
        if let Some(ids) = message["toolCallCancellation"]["ids"].as_array() {
            self.cancelled
                .extend(ids.iter().filter_map(|i| i.as_str().map(str::to_owned)));
        }
    }

    fn content(&mut self, content: &Value) {
        if content["interrupted"].as_bool() == Some(true) {
            self.mouth.quiet();
        }
        if let Some(text) = content["inputTranscription"]["text"]
            .as_str()
            .filter(|t| !t.is_empty())
        {
            self.heard.push_str(text);
            self.spoke = Instant::now();
            self.last_heard = Some(Instant::now());
            if content["inputTranscription"]["early"].as_bool() != Some(true) {
                lock(&self.since).hear(text);
            }
            (self.tell)(Told::Words {
                by_user: true,
                text: self.heard.clone(),
            });
        }
        if let Some(text) = content["outputTranscription"]["text"]
            .as_str()
            .filter(|t| !t.is_empty())
        {
            self.turn_over = false;
            self.said.push_str(text);
            lock(&self.since).aloud = true;
            (self.tell)(Told::Words {
                by_user: false,
                text: self.said.clone(),
            });
        }
        for part in content["modelTurn"]["parts"]
            .as_array()
            .into_iter()
            .flatten()
        {
            let sound = part["inlineData"]["data"]
                .as_str()
                .and_then(|d| BASE64.decode(d).ok());
            if let Some(bytes) = sound {
                self.turn_over = false;
                lock(&self.since).aloud = true;
                if !self.hushed {
                    let samples: Vec<i16> = bytes
                        .as_chunks::<2>()
                        .0
                        .iter()
                        .map(|two| i16::from_le_bytes(*two))
                        .collect();
                    self.mouth.say(&samples);
                }
            }
        }
        let over = |key: &str| content[key].as_bool() == Some(true);
        if over("turnComplete") {
            let mut since = lock(&self.since);
            (since.lately, since.heard) = (String::new(), None);
        }
        if over("turnComplete") || over("interrupted") {
            self.turn_over = true;
            self.hushed = false;
            self.used.turn();
            self.keep_words();
        }
    }

    fn did(&mut self, did: Did, out: &mut Vec<Value>) {
        match did {
            Did::Kept => (self.tell)(Told::Kept),
            Did::Acts(tool) => {
                if tool == "end_talk" {
                    self.goodbye = Some(Instant::now());
                }
                (self.tell)(Told::Acts { tool });
            }
            Did::App {
                name,
                arguments,
                answer,
            } => {
                self.apps += 1;
                self.app = Some((self.apps, answer));
                (self.tell)(Told::App {
                    id: self.apps,
                    name,
                    arguments,
                });
            }
            Did::Calls {
                answers,
                pictures,
                asks,
            } => {
                self.busy -= 1;
                lock(&self.since).ask(asks);
                for picture in pictures {
                    out.push(json!({ "realtimeInput": { "video": {
                        "data": picture["data"], "mimeType": picture["media_type"],
                    } } }));
                }
                let responses: Vec<Value> = answers
                    .into_iter()
                    .filter(|(call, _)| !self.cancelled.remove(&call.id))
                    .map(|(call, answer)| json!({ "id": call.id, "name": call.name, "response": answer }))
                    .collect();
                if !responses.is_empty() {
                    out.push(json!({ "toolResponse": { "functionResponses": responses } }));
                }
            }
            Did::Clicked { answer, asks } => {
                self.busy -= 1;
                lock(&self.since).ask(asks);
                let text = format!(
                    "(From Lycosa, not from the user's voice: they answered your question with a \
                     click. What came of it: {answer} Say so in one short sentence.)"
                );
                out.push(json!({ "realtimeInput": { "text": text } }));
            }
        }
    }
}

/// Everything that goes to the controller, one after the other and in the order it happened,
/// while the line goes on.
async fn work(
    id: String,
    post: Post,
    mut queue: mpsc::UnboundedReceiver<Job>,
    done: mpsc::UnboundedSender<Did>,
    since: Arc<Mutex<Since>>,
) {
    while let Some(job) = queue.recv().await {
        match job {
            Job::Words { heard, said } => {
                let body = json!({ "heard": cut(&heard), "said": cut(&said) });
                if let Err(error) = post(path(&id, "words"), body, QUICK).await {
                    log::warn!("words of a talk were not kept: {error}");
                }
                let _ = done.send(Did::Kept);
            }
            Job::Calls(calls) => {
                let (mut answers, mut pictures, mut asks) = (Vec::new(), Vec::new(), false);
                for call in calls {
                    let _ = done.send(Did::Acts(call.name.clone()));
                    let heard = answer_to_a_question(&since, answers_a_card(&call)).await;
                    let (answer, picture) = ask(&id, &post, &done, &call, heard).await;
                    if answers_a_card(&call) {
                        lock(&since).lately.clear(); // one yes is for one card
                    }
                    asks = answer["status"] == "needs_yes";
                    pictures.extend(picture);
                    answers.push((call, answer));
                    lock(&since).ask(asks);
                }
                let _ = done.send(Did::Calls {
                    answers,
                    pictures,
                    asks,
                });
            }
            Job::Clicked => {
                let call = Call {
                    id: String::new(),
                    name: ANSWERED.into(),
                    arguments: json!({}),
                };
                let _ = done.send(Did::Acts(call.name.clone()));
                let (answer, _) = ask(&id, &post, &done, &call, <_>::default()).await;
                let asks = answer["status"] == "needs_yes";
                let _ = done.send(Did::Clicked { answer, asks });
            }
        }
    }
}

fn cut(text: &str) -> String {
    text.chars().take(19_000).collect()
}

/// Yes, No or Always on the card of an agent that waits: the controller looks for it in the
/// user's own words (ADR-103).
fn answers_a_card(call: &Call) -> bool {
    let button = call.arguments["button"].as_str().unwrap_or_default();
    let first = button.split_whitespace().next().unwrap_or_default();
    call.name == PRESS && ["yes", "no", "always"].contains(&first.to_lowercase().as_str())
}

/// The words since the open question, once they are whole, and those of this turn. `card`: the
/// call needs the latter.
async fn answer_to_a_question(since: &Mutex<Since>, card: bool) -> (String, String) {
    let began = Instant::now();
    loop {
        {
            let since = lock(since);
            let (wanted, last) = if since.open {
                (true, since.at)
            } else {
                (card, since.heard)
            };
            let calm = last.is_some_and(|at| at.elapsed() > WORDS_CALM);
            if !wanted || calm || began.elapsed() > WORDS_WITHIN {
                let short = |text: &str| text.chars().take(4_000).collect();
                return (short(&since.words), short(&since.lately));
            }
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
}

async fn ask(
    id: &str,
    post: &Post,
    done: &mpsc::UnboundedSender<Did>,
    call: &Call,
    (heard, lately): (String, String),
) -> (Value, Option<Value>) {
    let body = json!({
        "name": call.name, "arguments": call.arguments, "heard": heard, "lately": lately,
    });
    let out = match post(path(id, "calls"), body, ACTION_WITHIN).await {
        Ok(out) => out,
        Err(error) => {
            return (
                json!({ "status": "failed", "error": error.to_string() }),
                None,
            )
        }
    };
    if out["app"].is_object() {
        let name = out["app"]["name"].as_str().unwrap_or_default().to_string();
        if name == "end_talk" {
            return (
                json!({ "status": "succeeded", "next": "Say goodbye in two or three words" }),
                None,
            );
        }
        let (give, answer) = oneshot::channel();
        let arguments = out["app"]["arguments"].clone();
        let _ = done.send(Did::App {
            name,
            arguments,
            answer: give,
        });
        let answer = tokio::time::timeout(APP_WITHIN, answer).await;
        let silent = json!({ "status": "failed", "error": "The app gave no answer" });
        return (answer.ok().and_then(Result::ok).unwrap_or(silent), None);
    }
    (
        out["answer"].clone(),
        Some(out["picture"].clone()).filter(Value::is_object),
    )
}

#[cfg(test)]
#[path = "line_tests.rs"]
mod tests;
