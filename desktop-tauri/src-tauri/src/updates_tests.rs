//! A release on a server of this test, signed by a key that is made here and thrown away.

use std::collections::HashMap;
use std::io::Cursor;

use base64::prelude::{Engine, BASE64_STANDARD};
use minisign::{KeyAlgorithm, KeyPair};
use serde_json::{json, Value};
use tauri::test::{mock_builder, mock_context, noop_assets, MockRuntime};
use tauri_plugin_updater::UpdaterExt;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpListener;

use super::*;

const CONFIG: &str = include_str!("../tauri.conf.json");
const CAPS: &str = include_str!("../capabilities/main.json");

fn sign(pair: &KeyPair, bytes: &[u8], comment: &str) -> String {
    let signature =
        minisign::sign(None, &pair.sk, Cursor::new(bytes), Some(comment), None).unwrap();
    BASE64_STANDARD.encode(signature.into_string())
}

struct Lab {
    app: tauri::App<MockRuntime>,
    updates: Arc<Updates>,
    pages: Arc<Mutex<HashMap<String, Vec<u8>>>>,
    url: String,
    pair: KeyPair,
    dir: tempfile::TempDir,
}

/// What the server holds back until the test ends.
const SLOW: &str = "/slow";

impl Lab {
    async fn new() -> Self {
        let _ = rustls::crypto::ring::default_provider().install_default();
        let server = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}", server.local_addr().unwrap());
        let pages: Arc<Mutex<HashMap<String, Vec<u8>>>> = Arc::default();
        let shelf = pages.clone();
        tokio::spawn(async move {
            while let Ok((mut peer, _)) = server.accept().await {
                let shelf = shelf.clone();
                tokio::spawn(async move {
                    let mut asked = vec![0; 4096];
                    let n = peer.read(&mut asked).await.unwrap_or(0);
                    let asked = String::from_utf8_lossy(&asked[..n]).into_owned();
                    let path = asked.split(' ').nth(1).unwrap_or_default().to_owned();
                    let page = shelf.lock().unwrap().get(&path).cloned();
                    let (code, body) = page.map_or(("404 Not Found", vec![]), |b| ("200 OK", b));
                    let length = body.len() + usize::from(path == SLOW) * 1000;
                    let head = format!(
                        "HTTP/1.1 {code}\r\ncontent-length: {length}\r\nconnection: close\r\n\r\n"
                    );
                    let _ = peer.write_all(head.as_bytes()).await;
                    let _ = peer.write_all(&body).await;
                    if path == SLOW {
                        std::future::pending::<()>().await;
                    }
                });
            }
        });
        let pair = KeyPair::generate_unencrypted_keypair(KeyAlgorithm::Ed25519).unwrap();
        let key = BASE64_STANDARD.encode(pair.pk.to_box().unwrap().into_string());
        let mut context = mock_context(noop_assets());
        let mut settings: Value = serde_json::from_str::<Value>(CONFIG).unwrap()["plugins"].take();
        settings["updater"]["pubkey"] = key.into();
        settings["updater"]["endpoints"] = json!([format!("{url}/latest.json")]);
        context
            .config_mut()
            .plugins
            .0
            .insert("updater".into(), settings["updater"].take());
        let app = mock_builder()
            .plugin(tauri_plugin_updater::Builder::new().build())
            .build(context)
            .unwrap();
        let dir = tempfile::tempdir().unwrap();
        let updates = Arc::new(Updates::new(dir.path().join("update"), false));
        Self {
            app,
            updates,
            pages,
            url,
            pair,
            dir,
        }
    }

    fn put(&self, path: &str, bytes: &[u8]) {
        self.pages
            .lock()
            .unwrap()
            .insert(path.into(), bytes.to_vec());
    }

    /// The list of a release whose file is at `path` with this signature.
    fn release(&self, version: &str, path: &str, signature: &str) {
        let list = json!({"version": version, "notes": "- **Faster**", "platforms": {
            target(): {"url": format!("{}{path}", self.url), "signature": signature},
        }});
        self.put("/latest.json", list.to_string().as_bytes());
    }

    fn good(&self, version: &str, path: &str, bytes: &[u8]) {
        self.put(path, bytes);
        let signature = sign(&self.pair, bytes, &format!("version:{version}"));
        self.release(version, path, &signature);
    }

    async fn look(&self) -> AppResult<UpdateStatus> {
        self.updates.look(self.app.updater_builder()).await
    }
}

#[test]
fn the_app_asks_only_the_releases_of_its_own_repository() {
    let config: Value = serde_json::from_str(CONFIG).unwrap();
    let updater = &config["plugins"]["updater"];
    let places = updater["endpoints"].as_array().unwrap();
    let home = "https://github.com/abdra7/Lycosa/releases/latest/download/";
    assert!(places.len() == 1 && places[0].as_str().unwrap().starts_with(home));
    // an old file under a new number is no update, and nothing goes back
    assert_eq!(updater["requireSignedVersion"], true);
    assert!(updater.get("allowDowngrades").is_none());
    // the page has Lycosa's commands, and none of the plugin's own
    assert!(CAPS.contains("allow-update-install") && !CAPS.contains("updater:"));
}

#[test]
fn the_app_has_the_public_half_of_the_key_and_nothing_else() {
    let config: Value = serde_json::from_str(CONFIG).unwrap();
    let key = config["plugins"]["updater"]["pubkey"].as_str().unwrap();
    let text = String::from_utf8(BASE64_STANDARD.decode(key).unwrap()).unwrap();
    assert!(text.starts_with("untrusted comment: minisign public key"));
    assert!(minisign::PublicKeyBox::from_string(&text)
        .unwrap()
        .into_public_key()
        .is_ok());
    assert_eq!(text.lines().count(), 2);
}

#[test]
fn only_an_app_that_can_replace_itself_says_so() {
    for bundle in [BundleType::Nsis, BundleType::AppImage, BundleType::App] {
        assert!(changes_itself(Some(bundle.clone()), "key"));
        assert!(!changes_itself(Some(bundle), " "));
    }
    assert!(!changes_itself(Some(BundleType::Deb), "key"));
    assert!(!changes_itself(None, "key"));
}

#[tokio::test]
async fn a_new_version_comes_with_its_signature_and_stays_for_the_next_start() {
    let lab = Lab::new().await;
    lab.good("99.0.0", "/new", b"the new version");
    let found = lab.look().await.unwrap();
    assert_eq!(found.phase, UpdatePhase::Found);
    assert_eq!(found.version.as_deref(), Some("99.0.0"));
    assert!(found.notes.unwrap().contains("Faster") && found.looked_at.is_some());
    assert_eq!(lab.updates.get().await.unwrap().phase, UpdatePhase::Ready);

    // the app starts again: it is here already
    let again = Updates::new(lab.dir.path().join("update"), false);
    lab.pages.lock().unwrap().remove("/new");
    let status = again.look(lab.app.updater_builder()).await.unwrap();
    assert_eq!(status.phase, UpdatePhase::Ready);
    // and a file that somebody changed in between is none
    std::fs::write(lab.dir.path().join("update/99.0.0"), b"other").unwrap();
    let stopped = Mutex::new(false);
    let before = async { *stopped.lock().unwrap() = true };
    assert!(again.install(before).await.is_err());
    assert!(!*stopped.lock().unwrap()); // nothing was stopped for it
    assert_eq!(again.status().phase, UpdatePhase::Found);
}

#[tokio::test]
async fn a_file_without_the_right_signature_is_thrown_away() {
    let lab = Lab::new().await;
    let other = KeyPair::generate_unencrypted_keypair(KeyAlgorithm::Ed25519).unwrap();
    let file = b"something else";
    lab.put("/new", file);
    for signature in [
        sign(&other, file, "version:99.0.0"), // somebody else's key
        sign(&lab.pair, b"the new version", "version:99.0.0"), // another file
        sign(&lab.pair, file, "version:0.1.0"), // an old version under a new number
        sign(&lab.pair, file, "file:Lycosa"), // no version at all
    ] {
        lab.release("99.0.0", "/new", &signature);
        lab.look().await.unwrap();
        let error = lab.updates.get().await.unwrap_err().to_string();
        assert!(error.contains("signature"), "{error}");
        assert_eq!(lab.updates.status().phase, UpdatePhase::Found);
        assert!(!lab.dir.path().join("update/99.0.0").exists());
        assert!(lab.updates.install(async {}).await.is_err());
    }
}

#[tokio::test]
async fn an_older_version_is_none_and_no_list_is_said() {
    let lab = Lab::new().await;
    let error = lab.look().await.unwrap_err().to_string();
    assert!(error.contains("no list"), "{error}");
    lab.good("0.0.1", "/old", b"the old version");
    let none = lab.look().await.unwrap();
    assert_eq!((none.phase, none.version), (UpdatePhase::None, None));
    assert!(lab.updates.get().await.is_err());
}

#[tokio::test]
async fn a_download_can_be_stopped_and_started_again() {
    let lab = Lab::new().await;
    lab.good("99.0.0", SLOW, b"the first part");
    lab.look().await.unwrap();
    let updates = lab.updates.clone();
    let coming = tokio::spawn(async move { updates.get().await });
    let mut status = lab.updates.subscribe();
    status.wait_for(|s| s.got > 0).await.unwrap();
    assert_eq!(lab.updates.status().phase, UpdatePhase::Getting);
    // one is enough, and looking again doesn't disturb it
    assert_eq!(lab.updates.get().await.unwrap().phase, UpdatePhase::Getting);
    assert_eq!(lab.look().await.unwrap().phase, UpdatePhase::Getting);
    lab.updates.stop();
    assert_eq!(coming.await.unwrap().unwrap().phase, UpdatePhase::Found);
    lab.updates.stop(); // nothing to stop: it doesn't wait for the next one
    lab.good("99.0.0", "/new", b"the new version");
    lab.look().await.unwrap();
    assert_eq!(lab.updates.get().await.unwrap().phase, UpdatePhase::Ready);
}

#[tokio::test]
async fn an_app_from_a_package_only_hears_of_it() {
    let lab = Lab::new().await;
    lab.good("99.0.0", "/new", b"the new version");
    let updates = Updates::new(lab.dir.path().join("update"), true);
    let found = updates.look(lab.app.updater_builder()).await.unwrap();
    assert!(found.by_hand && found.phase == UpdatePhase::Found);
    assert!(updates.get().await.is_err());
}
