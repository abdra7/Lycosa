//! A talk with a stand-in for the provider's line, the controller, the microphone and the
//! loudspeaker.

use super::*;
use crate::error::AppError;
use std::sync::atomic::{AtomicBool, Ordering};
use tokio::net::TcpListener;
use tokio_tungstenite::tungstenite::protocol::{frame::coding::CloseCode, CloseFrame};

const TOKEN: &str = "secret-of-one-talk";

type Server = WebSocketStream<TcpStream>;

#[derive(Default)]
struct Spoken {
    samples: Vec<i16>,
    on: bool,
}

#[derive(Clone, Default)]
struct FakeMouth(Arc<Mutex<Spoken>>);

impl Mouth for FakeMouth {
    fn say(&self, samples: &[i16]) {
        let mut spoken = lock(&self.0);
        spoken.samples.extend_from_slice(samples);
        spoken.on = true;
    }
    fn quiet(&self) {
        *lock(&self.0) = Spoken::default();
    }
    fn speaking(&self) -> bool {
        lock(&self.0).on
    }
}

struct Closed(Arc<AtomicBool>);
impl Drop for Closed {
    fn drop(&mut self) {
        self.0.store(true, Ordering::SeqCst);
    }
}

/// What the controller says to each part of an exchange (ADR-099), in order.
type Said = Vec<(&'static str, Result<Value, &'static str>)>;

struct Room {
    listener: TcpListener,
    said: Arc<Mutex<Said>>,
    wish: mpsc::UnboundedSender<Wish>,
    speak: mpsc::UnboundedSender<Heard>,
    closed: Arc<AtomicBool>,
    mouth: FakeMouth,
    told: Arc<Mutex<Vec<Told>>>,
    posts: Arc<Mutex<Vec<(String, Value)>>>,
    answers: Arc<Mutex<Vec<Value>>>,
    talk: tokio::task::JoinHandle<()>,
}

/// `answers`: what the controller says to each call, in order.
async fn room(headset: bool, answers: Vec<Value>, locked: fn() -> bool) -> Room {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let line = json!({
        "url": format!("ws://{}/ws/live", listener.local_addr().unwrap()),
        "token": TOKEN,
        "setup": { "setup": { "model": "m" } },
    });
    room_on(listener, line, headset, answers, vec![], locked)
}

/// A talk without a live model. `here`: this computer itself reads.
async fn three(headset: bool, here: bool, answers: Vec<Value>, said: Said) -> Room {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let line = json!({ "parts": true, "here": here });
    let room = room_on(listener, line, headset, answers, said, || false);
    room.until(|r| r.states().contains(&State::Listening)).await;
    room
}

fn room_on(
    listener: TcpListener,
    line: Value,
    headset: bool,
    answers: Vec<Value>,
    said: Said,
    locked: fn() -> bool,
) -> Room {
    let (wish, wishes) = mpsc::unbounded_channel();
    let (speak, frames) = mpsc::unbounded_channel();
    let closed = Arc::new(AtomicBool::new(false));
    let guard = Closed(closed.clone());
    let told = Arc::new(Mutex::new(Vec::new()));
    let posts = Arc::new(Mutex::new(Vec::new()));
    let answers = Arc::new(Mutex::new(answers));
    let mouth = FakeMouth::default();
    let said = Arc::new(Mutex::new(said));
    let (log, seen, given) = (told.clone(), posts.clone(), answers.clone());
    let to_say = said.clone();
    let post: Post = Arc::new(move |path, body, _| {
        lock(&seen).push((path.clone(), body));
        let answer = match path.rsplit('/').next().unwrap() {
            "talks" => Ok(json!({ "talk": "t1", "session_id": "s1", "line": line })),
            "line" => Ok(line.clone()),
            "calls" => {
                let next = lock(&given).drain(..1).next();
                next.ok_or_else(|| AppError::internal("no answer is left"))
            }
            what @ ("hear" | "think" | "aloud") => {
                let mut said = lock(&to_say);
                let at = said.iter().position(|(part, _)| *part == what);
                match at.map(|at| said.remove(at).1) {
                    Some(answer) => answer.map_err(AppError::internal),
                    None => Err(AppError::internal(format!("nothing is left for {what}"))),
                }
            }
            _ => Ok(Value::Null),
        };
        Box::pin(async move { answer })
    });
    let talk = tokio::spawn(run(Talk {
        wanted: json!({ "model": "m" }),
        headset,
        post,
        tell: Arc::new(move |t| lock(&log).push(t)),
        wishes,
        listen: Box::new(move || {
            Ok(Ears {
                frames,
                open: Box::new(guard),
            })
        }),
        mouth: Box::new(mouth.clone()),
        here: Arc::new(|_| Ok(vec![5, 6])),
        locked,
    }));
    Room {
        listener,
        said,
        wish,
        speak,
        closed,
        mouth,
        told,
        posts,
        answers,
        talk,
    }
}

impl Room {
    /// The next line that the app opens, after its setup was taken.
    async fn line(&self) -> Server {
        let (stream, _) = self.listener.accept().await.unwrap();
        let mut ws = tokio_tungstenite::accept_async(stream).await.unwrap();
        assert!(next(&mut ws).await.get("setup").is_some());
        say(&mut ws, json!({ "setupComplete": {} })).await;
        ws
    }

    fn posts(&self, what: &str) -> Vec<Value> {
        lock(&self.posts)
            .iter()
            .filter(|(p, _)| p.ends_with(what))
            .map(|(_, b)| b.clone())
            .collect()
    }

    fn states(&self) -> Vec<State> {
        lock(&self.told)
            .iter()
            .filter_map(|t| match t {
                Told::State { state, .. } => Some(*state),
                _ => None,
            })
            .collect()
    }

    async fn until(&self, what: impl Fn(&Self) -> bool) {
        for _ in 0..200 {
            if what(self) {
                return;
            }
            tokio::time::sleep(Duration::from_millis(25)).await;
        }
        let posts: Vec<String> = lock(&self.posts).iter().map(|(p, _)| p.clone()).collect();
        panic!("it never came: {:?} {posts:?}", self.states());
    }

    async fn over(self) -> Option<String> {
        tokio::time::timeout(Duration::from_secs(10), self.talk)
            .await
            .unwrap()
            .unwrap();
        let told = lock(&self.told);
        let text = format!("{told:?} {:?}", lock(&self.posts));
        assert!(
            !text.contains(TOKEN),
            "the page or the controller got the token"
        );
        assert!(
            self.closed.load(Ordering::SeqCst),
            "the microphone is still open"
        );
        match told.last().unwrap() {
            Told::State {
                state: State::Ended,
                why,
            } => why.clone(),
            other => panic!("the last word was {other:?}"),
        }
    }
}

async fn next(ws: &mut Server) -> Value {
    loop {
        match ws.next().await.unwrap().unwrap() {
            Message::Text(text) => return serde_json::from_str(text.as_str()).unwrap(),
            Message::Close(_) => return json!({ "closed": true }),
            _ => {}
        }
    }
}

/// The next message that isn't sound.
async fn next_but_sound(ws: &mut Server) -> Value {
    loop {
        let message = next(ws).await;
        if message["realtimeInput"].get("audio").is_none() {
            return message;
        }
    }
}

async fn say(ws: &mut Server, message: Value) {
    // Google sends its messages as binary ones
    ws.send(Message::binary(message.to_string().into_bytes()))
        .await
        .unwrap();
}

fn heard(text: &str) -> Value {
    json!({ "serverContent": { "inputTranscription": { "text": text } } })
}

fn spoken(text: &str) -> Value {
    json!({ "serverContent": { "outputTranscription": { "text": text },
        "modelTurn": { "parts": [{ "inlineData": { "data": BASE64.encode([1, 0, 2, 0]) } }] } } })
}

fn turn_over(tokens: u64) -> Value {
    json!({ "serverContent": { "turnComplete": true },
        "usageMetadata": { "promptTokenCount": tokens, "responseTokenCount": 1, "totalTokenCount": tokens + 1 } })
}

fn call(id: &str, name: &str) -> Value {
    json!({ "toolCall": { "functionCalls": [{ "id": id, "name": name, "args": { "path": "x" } }] } })
}

#[tokio::test]
async fn a_talk_is_heard_answered_kept_and_ended() {
    let room = room(false, vec![], || false).await;
    let mut ws = room.line().await;
    room.speak.send(Heard::Frame(vec![256; 4])).unwrap();
    let sent = next(&mut ws).await;
    let sound = &sent["realtimeInput"]["audio"];
    assert_eq!(sound["mimeType"], "audio/pcm;rate=16000");
    assert_eq!(
        BASE64.decode(sound["data"].as_str().unwrap()).unwrap(),
        [0, 1].repeat(4)
    );

    say(&mut ws, heard("Good ")).await;
    say(&mut ws, heard("morning")).await;
    say(&mut ws, spoken("Hello")).await;
    room.until(|r| lock(&r.mouth.0).samples == [1, 2]).await;
    say(&mut ws, turn_over(10)).await;
    say(&mut ws, turn_over(20)).await;
    room.until(|r| !r.posts("words").is_empty()).await;
    assert_eq!(
        room.posts("words"),
        [json!({ "heard": "Good morning", "said": "Hello" })]
    );
    assert!(room.states().contains(&State::Speaking));

    room.wish.send(Wish::Stop).unwrap();
    let posts = room.posts.clone();
    assert_eq!(room.over().await, None);
    let (path, end) = lock(&posts).last().unwrap().clone();
    assert_eq!(path, "/api/v1/voice/talks/t1/end");
    assert_eq!(
        (
            &end["usage"]["prompt_tokens"],
            &end["usage"]["total_tokens"]
        ),
        (&json!(30), &json!(32))
    );
}

#[tokio::test]
async fn without_a_headset_it_never_hears_itself() {
    for (headset, first) in [(false, 0), (true, 7)] {
        let room = room(headset, vec![], || false).await;
        let mut ws = room.line().await;
        say(&mut ws, spoken("yes")).await;
        room.until(|r| r.mouth.speaking()).await;
        room.speak.send(Heard::Frame(vec![7; 4])).unwrap();
        let sent = next(&mut ws).await;
        let data = sent["realtimeInput"]["audio"]["data"]
            .as_str()
            .unwrap()
            .to_string();
        assert_eq!(BASE64.decode(data).unwrap()[0], first);
        room.wish.send(Wish::Stop).unwrap();
        room.over().await;
    }
}

#[tokio::test]
async fn only_words_after_the_question_was_asked_aloud_go_with_the_answer() {
    let yes = json!({ "answer": { "status": "needs_yes" } });
    let done = json!({ "answer": { "status": "succeeded" } });
    let room = room(true, vec![yes, done], || false).await;
    let mut ws = room.line().await;
    say(&mut ws, heard("yes yes delete it")).await;
    say(&mut ws, call("c1", "delete_file")).await;
    let answer = next_but_sound(&mut ws).await;
    assert_eq!(
        answer["toolResponse"]["functionResponses"][0]["response"]["status"],
        "needs_yes"
    );
    say(&mut ws, heard("yes")).await; // nobody asked aloud yet
    say(&mut ws, spoken("Shall I delete it?")).await;
    say(&mut ws, turn_over(1)).await;
    room.until(|r| !lock(&r.mouth.0).samples.is_empty()).await;
    lock(&room.mouth.0).on = false;
    room.until(|r| r.states().contains(&State::Asks)).await;
    // the model reacts before the word is written down
    say(&mut ws, call("c2", "user_answered")).await;
    tokio::time::sleep(Duration::from_millis(200)).await;
    say(&mut ws, heard("no")).await;
    let answer = next_but_sound(&mut ws).await;
    assert_eq!(answer["toolResponse"]["functionResponses"][0]["id"], "c2");
    let calls = room.posts("calls");
    assert_eq!(
        calls[0]["heard"], "",
        "what was said before the question is no answer to it"
    );
    assert_eq!(calls[1]["heard"], "no");
    // the words of the user stand before what was done
    let order: Vec<String> = lock(&room.posts)
        .iter()
        .map(|(p, _)| p.rsplit('/').next().unwrap().into())
        .collect();
    assert_eq!(order[1..3], ["words", "calls"]);
    room.wish.send(Wish::Stop).unwrap();
    room.over().await;
}

/// The user says yes to the card of another agent: no question of the assistant is open.
#[tokio::test]
async fn the_words_of_this_turn_go_with_an_answer_for_a_card() {
    let done = json!({ "answer": { "status": "succeeded" } });
    let room = room(false, vec![done.clone(), done.clone(), done], || false).await;
    let mut ws = room.line().await;
    let press = |id: &str| {
        json!({ "toolCall": { "functionCalls": [
            { "id": id, "name": "press_in_lycosa", "args": { "button": "Yes" } }] } })
    };
    say(&mut ws, heard("yes, open the bots")).await;
    say(&mut ws, spoken("They are open.")).await;
    say(&mut ws, turn_over(1)).await;
    // the model reacts before the words are written down
    say(&mut ws, press("c1")).await;
    tokio::time::sleep(Duration::from_millis(200)).await;
    say(&mut ws, heard("press yes")).await;
    next_but_sound(&mut ws).await;
    // one yes is for one card
    say(&mut ws, press("c2")).await;
    next_but_sound(&mut ws).await;
    let calls = room.posts("calls");
    assert_eq!(calls[0]["lately"], "press yes");
    assert_eq!(calls[0]["heard"], "");
    assert_eq!(calls[1]["lately"], "");
    room.wish.send(Wish::Stop).unwrap();
    room.over().await;
}

#[tokio::test]
async fn a_click_answers_the_question_on_the_line() {
    let yes = json!({ "answer": { "status": "needs_yes" } });
    let done = json!({ "answer": { "status": "succeeded" } });
    let room = room(false, vec![yes, done], || false).await;
    let mut ws = room.line().await;
    room.wish.send(Wish::Clicked).unwrap(); // nothing is asked: nothing happens
    say(&mut ws, call("c1", "delete_file")).await;
    next_but_sound(&mut ws).await;
    room.until(|r| r.states().contains(&State::Asks)).await;
    room.wish.send(Wish::Clicked).unwrap();
    let told = next_but_sound(&mut ws).await;
    let text = told["realtimeInput"]["text"].as_str().unwrap();
    assert!(text.contains("click") && text.contains("succeeded"));
    assert_eq!(room.posts("calls")[1]["name"], "user_answered");
    assert!(room.answers.lock().unwrap().is_empty());
    room.wish.send(Wish::Stop).unwrap();
    room.over().await;
}

#[tokio::test]
async fn the_screen_goes_before_the_answer_and_the_app_does_its_part() {
    let seen = json!({ "answer": { "status": "succeeded" },
        "picture": { "media_type": "image/jpeg", "data": "QUJD" } });
    let page = json!({ "app": { "name": "open_in_lycosa", "arguments": { "page": "bots" } } });
    let room = room(false, vec![seen, page], || false).await;
    let mut ws = room.line().await;
    say(&mut ws, call("c1", "look_at_screen")).await;
    let picture = next_but_sound(&mut ws).await;
    assert_eq!(
        picture["realtimeInput"]["video"],
        json!({ "data": "QUJD", "mimeType": "image/jpeg" })
    );
    assert!(next_but_sound(&mut ws).await.get("toolResponse").is_some());

    say(&mut ws, call("c2", "open_in_lycosa")).await;
    room.until(|r| lock(&r.told).iter().any(|t| matches!(t, Told::App { .. })))
        .await;
    room.wish
        .send(Wish::Answer {
            id: 99,
            answer: json!("not this one"),
        })
        .unwrap();
    room.wish
        .send(Wish::Answer {
            id: 1,
            answer: json!({ "status": "succeeded" }),
        })
        .unwrap();
    let answer = next_but_sound(&mut ws).await;
    assert_eq!(
        answer["toolResponse"]["functionResponses"][0]["response"]["status"],
        "succeeded"
    );
    room.wish.send(Wish::Stop).unwrap();
    room.over().await;
}

#[tokio::test]
async fn it_says_goodbye_and_then_closes_the_microphone() {
    let room = room(
        false,
        vec![json!({ "app": { "name": "end_talk", "arguments": {} } })],
        || false,
    )
    .await;
    let mut ws = room.line().await;
    say(&mut ws, call("c1", "end_talk")).await;
    next_but_sound(&mut ws).await;
    say(&mut ws, spoken("Bye")).await;
    say(&mut ws, turn_over(1)).await;
    room.until(|r| r.mouth.speaking()).await;
    tokio::time::sleep(Duration::from_millis(900)).await;
    assert!(!room.talk.is_finished(), "it was cut off");
    lock(&room.mouth.0).on = false;
    assert_eq!(room.over().await, None);
}

#[tokio::test]
async fn an_older_model_gets_a_plain_setup() {
    let room = room(false, vec![], || false).await;
    let (stream, _) = room.listener.accept().await.unwrap();
    let mut ws = tokio_tungstenite::accept_async(stream).await.unwrap();
    next(&mut ws).await;
    let why = CloseFrame {
        code: CloseCode::Invalid,
        reason: "Unknown name languageCodes".into(),
    };
    ws.close(Some(why)).await.unwrap();
    let _ws = room.line().await;
    assert_eq!(room.posts("line")[0]["plain"], true);
    room.until(|r| r.states().contains(&State::Listening)).await;
    room.wish.send(Wish::Stop).unwrap();
    assert_eq!(room.over().await, None);
}

#[tokio::test]
async fn a_used_up_quota_is_said_in_simple_words() {
    let room = room(false, vec![], || false).await;
    for _ in 0..2 {
        let (stream, _) = room.listener.accept().await.unwrap();
        let mut ws = tokio_tungstenite::accept_async(stream).await.unwrap();
        next(&mut ws).await;
        let why = CloseFrame {
            code: CloseCode::Error,
            reason: "You exceeded your current quota".into(),
        };
        ws.close(Some(why)).await.unwrap();
    }
    let told = room.told.clone();
    room.closed.store(true, Ordering::SeqCst); // it never opened
    let why = room.over().await.unwrap();
    assert!(
        why.contains("quota of this account is used up"),
        "{why} {told:?}"
    );
}

#[tokio::test]
async fn a_long_talk_moves_to_another_line_with_the_same_microphone() {
    let room = room(false, vec![], || false).await;
    let mut ws = room.line().await;
    say(
        &mut ws,
        json!({ "sessionResumptionUpdate": { "resumable": true, "newHandle": "h1" } }),
    )
    .await;
    say(&mut ws, json!({ "goAway": { "timeLeft": "50s" } })).await;
    let mut ws = room.line().await;
    assert_eq!(room.posts("line")[0]["handle"], "h1");
    assert!(!room.closed.load(Ordering::SeqCst));
    room.speak.send(Heard::Frame(vec![1; 4])).unwrap();
    assert!(next(&mut ws).await["realtimeInput"]["audio"].is_object());
    room.wish.send(Wish::Stop).unwrap();
    assert_eq!(room.over().await, None);
}

#[tokio::test]
async fn a_lock_and_a_fault_close_the_microphone() {
    let locked = room(false, vec![], || true).await;
    let _ws = locked.line().await;
    assert!(locked.over().await.unwrap().contains("locked"));

    let broken = room(false, vec![], || false).await;
    let _ws = broken.line().await;
    broken
        .speak
        .send(Heard::Fault(
            "The microphone is not connected any more".into(),
        ))
        .unwrap();
    assert!(broken.over().await.unwrap().contains("not connected"));
}

#[tokio::test]
async fn hush_stops_the_sound_of_this_answer_only() {
    let room = room(false, vec![], || false).await;
    let mut ws = room.line().await;
    say(&mut ws, spoken("A long story")).await;
    room.until(|r| r.mouth.speaking()).await;
    room.wish.send(Wish::Hush).unwrap();
    room.until(|r| !r.mouth.speaking()).await;
    say(&mut ws, spoken(" that goes on")).await;
    say(&mut ws, turn_over(1)).await;
    room.until(|r| !r.posts("words").is_empty()).await;
    assert!(lock(&room.mouth.0).samples.is_empty());
    say(&mut ws, spoken("Yes?")).await;
    room.until(|r| r.mouth.speaking()).await;
    room.wish.send(Wish::Stop).unwrap();
    room.over().await;
}

#[tokio::test]
async fn a_cancelled_call_gets_no_answer() {
    let done = json!({ "answer": { "status": "succeeded" } });
    let room = room(false, vec![done.clone(), done], || false).await;
    let mut ws = room.line().await;
    say(
        &mut ws,
        json!({ "toolCallCancellation": { "ids": ["c1"] } }),
    )
    .await;
    say(&mut ws, call("c1", "read_file")).await;
    say(&mut ws, call("c2", "read_file")).await;
    let answer = next_but_sound(&mut ws).await;
    assert_eq!(answer["toolResponse"]["functionResponses"][0]["id"], "c2");
    room.wish.send(Wish::Stop).unwrap();
    room.over().await;
}

// --- without a live model (ADR-099) ------------------------------------------------

fn words(text: &str) -> (&'static str, Result<Value, &'static str>) {
    ("hear", Ok(json!({ "text": text })))
}

fn thought(said: &str) -> (&'static str, Result<Value, &'static str>) {
    let aloud: Vec<&str> = if said.is_empty() { vec![] } else { vec![said] };
    (
        "think",
        Ok(json!({ "said": said, "aloud": aloud, "calls": [] })),
    )
}

fn wants(id: &str, name: &str) -> (&'static str, Result<Value, &'static str>) {
    let call = json!({ "id": id, "name": name, "args": { "path": "x" } });
    (
        "think",
        Ok(json!({ "said": "", "aloud": [], "calls": [call] })),
    )
}

impl Room {
    /// The user says something, and stops.
    fn speaks(&self) {
        let loud: Vec<i16> = (0..super::super::sound::FRAME)
            .map(|n| if n % 2 == 0 { 3_000 } else { -3_000 })
            .collect();
        for _ in 0..12 {
            self.speak.send(Heard::Frame(loud.clone())).unwrap();
        }
        for _ in 0..20 {
            let quiet = loud.iter().map(|s| s / 100).collect();
            self.speak.send(Heard::Frame(quiet)).unwrap();
        }
    }

    async fn ends(self) {
        self.wish.send(Wish::Stop).unwrap();
        assert_eq!(self.over().await, None);
    }
}

#[tokio::test]
async fn three_parts_make_the_same_talk() {
    let sound = json!({ "sound": BASE64.encode([1, 0, 2, 0]), "rate": 24_000 });
    let said = vec![
        words("Good morning"),
        thought("Hello"),
        ("aloud", Ok(sound)),
    ];
    let room = three(false, false, vec![], said).await;
    room.speaks();
    room.until(|r| !r.posts("words").is_empty()).await;
    assert_eq!(
        room.posts("words"),
        [json!({ "heard": "Good morning", "said": "Hello" })]
    );
    assert_eq!(lock(&room.mouth.0).samples, [1, 2]);
    assert_eq!(room.posts("think"), [json!({ "heard": "Good morning" })]);
    let sent = room.posts("hear")[0]["sound"].as_str().unwrap().len();
    assert!(sent > 30_000, "{sent}");
    let states = room.states();
    let at = |s| states.iter().position(|x| *x == s).unwrap();
    assert!(at(State::Thinking) < at(State::Speaking));
    room.ends().await;
}

#[tokio::test]
async fn a_yes_counts_only_when_it_began_after_the_question() {
    let yes = json!({ "answer": { "status": "needs_yes" } });
    let done = json!({ "answer": { "status": "succeeded" } });
    let said = vec![
        words("delete it"),
        wants("c1", "delete_file"),
        words("yes yes"), // said while the action was still looked at
        thought("Shall I delete it?"),
        wants("c2", "user_answered"),
        thought("Shall I delete it, yes or no?"),
        words("yes"),
        wants("c3", "user_answered"),
        thought("Done"),
    ];
    let room = three(true, true, vec![yes.clone(), yes, done], said).await;
    room.speaks();
    room.speaks();
    room.until(|r| r.posts("calls").len() == 2).await;
    assert_eq!(
        room.posts("calls")[1]["heard"],
        "",
        "words from before the question answered it"
    );
    room.until(|r| r.posts("think").len() == 4).await;
    lock(&room.mouth.0).on = false;
    room.until(|r| *r.states().last().unwrap() == State::Asks)
        .await;
    room.speaks();
    room.until(|r| r.posts("calls").len() == 3).await;
    assert_eq!(room.posts("calls")[2]["heard"], "yes");
    let results = &room.posts("think")[1]["results"];
    assert_eq!(results[0]["id"], "c1");
    assert_eq!(results[0]["answer"]["status"], "needs_yes");
    room.ends().await;
}

#[tokio::test]
async fn what_came_of_an_action_goes_before_new_words() {
    let seen = json!({ "answer": { "status": "succeeded" },
        "picture": { "media_type": "image/jpeg", "data": "QUJD" } });
    let said = vec![
        words("look"),
        wants("c1", "look_at_screen"),
        thought("I see it"),
        words("and now"),
        thought("Yes"),
    ];
    let room = three(true, true, vec![seen], said).await;
    room.speaks();
    room.until(|r| r.posts("think").len() == 2).await;
    let result = &room.posts("think")[1]["results"][0];
    assert_eq!(result["picture"]["data"], "QUJD");
    assert_eq!(result["picture"]["media_type"], "image/jpeg");
    room.speaks();
    room.until(|r| r.posts("think").len() == 3).await;
    assert_eq!(room.posts("think")[2], json!({ "heard": "and now" }));
    room.ends().await;
}

#[tokio::test]
async fn speaking_into_an_answer_stops_it() {
    let room = three(true, true, vec![], vec![words("tell me"), thought("Long")]).await;
    room.speaks();
    room.until(|r| r.mouth.speaking()).await;
    lock(&room.said).extend([words("stop"), thought("")]);
    room.speaks();
    room.until(|r| r.posts("think").len() == 2).await;
    assert!(!room.mouth.speaking());
    room.ends().await;
}

#[tokio::test]
async fn a_provider_without_a_voice_leaves_it_to_this_computer() {
    let said = vec![
        words("hi"),
        thought("Hello"),
        ("aloud", Err("no quota is left")),
    ];
    let room = three(false, false, vec![], said).await;
    room.speaks();
    room.until(|r| !r.posts("words").is_empty()).await;
    assert_eq!(lock(&room.mouth.0).samples, [5, 6]);
    assert!(format!("{:?}", lock(&room.told)).contains("no quota is left"));
    room.ends().await;
}

#[tokio::test]
async fn one_fault_is_said_and_three_end_the_talk() {
    let room = three(
        false,
        true,
        vec![],
        vec![("hear", Err("too many requests"))],
    )
    .await;
    room.speaks();
    room.until(|r| {
        let trouble = |t: &Told| matches!(t, Told::Trouble { text } if text.contains("too many"));
        lock(&r.told).iter().any(trouble)
    })
    .await;
    lock(&room.said).extend([words("hi"), ("think", Err("busy"))]);
    room.speaks();
    room.until(|r| r.posts("think").len() == 1).await;
    lock(&room.said).push(("hear", Err("still busy")));
    room.speaks();
    assert!(room.over().await.unwrap().contains("still busy"));
}

#[tokio::test]
async fn noise_is_not_sent_to_the_model() {
    let room = three(false, true, vec![], vec![words("")]).await;
    room.speaks();
    room.until(|r| r.posts("hear").len() == 1).await;
    room.until(|r| *r.states().last().unwrap() == State::Listening)
        .await;
    assert!(room.posts("think").is_empty());
    room.ends().await;
}
