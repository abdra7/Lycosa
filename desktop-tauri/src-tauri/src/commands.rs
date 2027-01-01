//! The typed IPC surface. Every command here is listed in build.rs and
//! granted in capabilities/main.json; nothing else is callable from the
//! webview. Tokens, admin passwords and file paths stay on this side.

use std::sync::Arc;
use std::time::Duration;

use serde::Serialize;
use serde_json::Value;
use tauri::{AppHandle, Emitter, Manager, State, WebviewWindow};
use tauri_plugin_dialog::DialogExt;
use tauri_plugin_opener::OpenerExt;
use tauri_plugin_updater::UpdaterExt;

use crate::controller::events::{EventsHub, Outgoing, Sink};
use crate::controller::http::{self, ApiCall};
use crate::controller::profiles::{
    normalize_base_url, Profile, ProfileKind, ProfileStore, ProfileView,
};
use crate::controller::renew::Renewals;
use crate::discovery::{self, DiscoveredAgent};
use crate::error::{AppError, AppResult};
use crate::firewall;
use crate::links;
use crate::oauth::{self, Receivers};
use crate::supervisor::config::{Browser, WebSearch};
use crate::supervisor::logs::LogLine;
use crate::supervisor::{Phase, ServiceName, Status, Supervisor};
use crate::updates::{UpdateStatus, Updates};

pub const EVENTS_CHANNEL: &str = "lycosa://events";
pub const STANDALONE_CHANNEL: &str = "lycosa://standalone";
/// Uploads above this are refused before reading the file into memory; the
/// controller's own limit (20 MB) still applies below it.
const MAX_UPLOAD_BYTES: u64 = 64 * 1024 * 1024;

pub struct AppState {
    pub profiles: ProfileStore,
    pub http: reqwest::Client,
    pub events: EventsHub,
    pub oauth: Receivers,
    pub supervisor: Supervisor,
    pub renewals: Renewals,
    pub updates: Updates,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AppInfo {
    version: &'static str,
    os: &'static str,
    standalone_available: bool,
}

#[tauri::command]
pub fn app_info(state: State<'_, AppState>) -> AppInfo {
    AppInfo {
        version: env!("CARGO_PKG_VERSION"),
        os: std::env::consts::OS,
        standalone_available: state.supervisor.available(),
    }
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SessionState {
    profiles: Vec<ProfileView>,
    active_id: Option<String>,
    /// False when tokens are only remembered until the app closes.
    keychain_persistent: bool,
}

fn session_snapshot(profiles: &ProfileStore) -> SessionState {
    let (views, active_id) = profiles.views();
    SessionState {
        profiles: views,
        active_id,
        keychain_persistent: profiles.keychain_persistent(),
    }
}

#[tauri::command]
pub fn session_state(state: State<'_, AppState>) -> SessionState {
    session_snapshot(&state.profiles)
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Restored {
    session: SessionState,
    principal: Option<Value>,
    /// The controller did not answer; the token was kept for a retry.
    unreachable: bool,
}

/// Validate the active profile's token against `/me`: a revoked or expired
/// token is dropped (back to sign-in) unless `renewed` gets another; an
/// unreachable controller keeps it.
#[tauri::command]
pub async fn session_restore(state: State<'_, AppState>) -> AppResult<Restored> {
    let mut principal = None;
    let mut unreachable = false;
    if let Some(profile) = state.profiles.active() {
        if let Some(token) = state.profiles.token(&profile.id) {
            match send(&state, &profile, &token, &get("/api/v1/me")).await {
                Ok(me) => principal = Some(me),
                Err(AppError::Api { status: 401, .. }) => state.profiles.clear_token(&profile.id),
                Err(AppError::Unreachable { .. }) => unreachable = true,
                Err(e) => return Err(e),
            }
        }
    }
    Ok(Restored {
        session: session_snapshot(&state.profiles),
        principal,
        unreachable,
    })
}

fn get(path: &str) -> ApiCall {
    ApiCall {
        method: "GET".into(),
        path: path.into(),
        query: vec![],
        body: None,
        timeout_ms: None,
        secret: false,
    }
}

async fn login(
    client: &reqwest::Client,
    base_url: &str,
    email: &str,
    password: &str,
) -> AppResult<(String, Value)> {
    let call = ApiCall {
        method: "POST".into(),
        path: "/api/v1/auth/login".into(),
        query: vec![],
        body: Some(serde_json::json!({"email": email, "password": password})),
        timeout_ms: None,
        secret: false,
    };
    let response = http::send(client, base_url, None, &call).await?;
    let token = response
        .get("access_token")
        .and_then(Value::as_str)
        .ok_or_else(|| AppError::internal("the controller returned no access token"))?
        .to_string();
    let me = http::send(client, base_url, Some(&token), &get("/api/v1/me")).await?;
    Ok((token, me))
}

/// Connection setup: probe the controller, sign in, then save the profile.
#[tauri::command]
pub async fn session_add_profile(
    state: State<'_, AppState>,
    name: String,
    base_url: String,
    email: String,
    password: String,
) -> AppResult<Value> {
    let base_url = normalize_base_url(&base_url)?;
    http::send(&state.http, &base_url, None, &get("/healthz")).await?;
    let (token, me) = login(&state.http, &base_url, email.trim(), &password).await?;
    let name = if name.trim().is_empty() {
        url::Url::parse(&base_url)
            .ok()
            .and_then(|u| u.host_str().map(str::to_string))
            .unwrap_or_else(|| base_url.clone())
    } else {
        name.trim().chars().take(80).collect()
    };
    let profile = state.profiles.add(&name, &base_url, ProfileKind::Remote)?;
    state.profiles.set_token(&profile.id, &token)?;
    Ok(me)
}

#[tauri::command]
pub async fn session_login(
    state: State<'_, AppState>,
    email: String,
    password: String,
) -> AppResult<Value> {
    let profile = state.profiles.active().ok_or(AppError::NotSignedIn)?;
    let (token, me) = login(&state.http, &profile.base_url, email.trim(), &password).await?;
    state.profiles.set_renews(&profile.id, false)?;
    state.profiles.set_token(&profile.id, &token)?;
    Ok(me)
}

/// Revoke the session on the controller, then forget the token locally
/// whatever the controller said.
#[tauri::command]
pub async fn session_logout(app: AppHandle, state: State<'_, AppState>) -> AppResult<()> {
    if let Some(profile) = state.profiles.active() {
        if let Some(token) = state.profiles.token(&profile.id) {
            let call = ApiCall {
                method: "POST".into(),
                path: "/api/v1/auth/logout".into(),
                query: vec![],
                body: None,
                timeout_ms: None,
                secret: false,
            };
            let _ = http::send(&state.http, &profile.base_url, Some(&token), &call).await;
            state.profiles.clear_token(&profile.id);
        }
        let _ = state.profiles.set_renews(&profile.id, false);
    }
    state.events.stop(&events_sink(&app));
    Ok(())
}

#[tauri::command]
pub fn session_switch(app: AppHandle, state: State<'_, AppState>, id: String) -> AppResult<()> {
    state.events.stop(&events_sink(&app));
    state.profiles.set_active(&id)
}

#[tauri::command]
pub fn session_remove_profile(
    app: AppHandle,
    state: State<'_, AppState>,
    id: String,
) -> AppResult<SessionState> {
    if state.profiles.active().is_some_and(|p| p.id == id) {
        state.events.stop(&events_sink(&app));
    }
    state.profiles.remove(&id)?;
    Ok(session_snapshot(&state.profiles))
}

fn active_session(state: &AppState) -> AppResult<(Profile, String)> {
    let profile = state.profiles.active().ok_or(AppError::NotSignedIn)?;
    let token = state
        .profiles
        .token(&profile.id)
        .ok_or(AppError::NotSignedIn)?;
    Ok((profile, token))
}

/// The token to repeat a call with whose token had run out; None for every other
/// result, and where the user has to sign in himself. The controller refuses a
/// token before it does anything, so nothing is done twice.
async fn renewed<T>(
    state: &AppState,
    profile: &Profile,
    token: &str,
    result: &AppResult<T>,
) -> Option<String> {
    if !matches!(result, Err(AppError::Api { status: 401, .. })) {
        return None;
    }
    let sign_in = async {
        let (email, password) = state.supervisor.admin_credentials().await?;
        let signed_in = login(&state.http, &profile.base_url, &email, &password).await;
        signed_in.ok().map(|(token, _)| token)
    };
    let own_url = state.supervisor.status().api_url;
    state
        .renewals
        .after(&state.profiles, profile, token, own_url.as_deref(), sign_in)
        .await
}

async fn send(
    state: &AppState,
    profile: &Profile,
    token: &str,
    call: &ApiCall,
) -> AppResult<Value> {
    let result = http::send(&state.http, &profile.base_url, Some(token), call).await;
    match renewed(state, profile, token, &result).await {
        Some(fresh) => http::send(&state.http, &profile.base_url, Some(&fresh), call).await,
        None => result,
    }
}

#[tauri::command]
pub async fn api_request(state: State<'_, AppState>, call: ApiCall) -> AppResult<Value> {
    let (profile, token) = active_session(&state)?;
    send(&state, &profile, &token, &call).await
}

/// A call of the voice assistant (voice/mod.rs). Its answers hold a token for one talk, so it
/// goes only over HTTPS or inside this computer.
pub(crate) async fn post_secret(
    app: &AppHandle,
    path: String,
    body: Value,
    timeout: Duration,
) -> AppResult<Value> {
    let state = app.state::<AppState>();
    let (profile, token) = active_session(&state)?;
    let call = ApiCall {
        method: "POST".into(),
        path,
        body: Some(body),
        timeout_ms: Some(timeout.as_millis() as u64),
        secret: true,
        ..ApiCall::default()
    };
    send(&state, &profile, &token, &call).await
}

/// The document types the knowledge base reads (the picker's filter; "All
/// files" stays available and the controller explains anything it refuses).
pub const KNOWLEDGE_EXTENSIONS: &[&str] = &[
    "pdf", "docx", "xlsx", "xlsm", "pptx", "odt", "ods", "odp", "epub", "html", "htm", "xhtml",
    "rtf", "csv", "tsv", "json", "txt", "md", "markdown", "xml", "yaml", "yml", "log", "rst",
    "tex", "ini", "toml",
];

/// One picked file's result: the stored document, or why it failed.
#[derive(Debug, serde::Serialize)]
pub struct UploadOutcome {
    pub filename: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub document: Option<Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<String>,
}

/// Pick files with the OS dialog and upload each. The webview never learns
/// the paths and cannot name one: it can only start the picker. The picker
/// belongs to the window: on its own it slipped behind the app, whose button
/// then just kept spinning.
#[tauri::command]
pub async fn knowledge_upload(
    window: WebviewWindow,
    state: State<'_, AppState>,
    collection_id: String,
) -> AppResult<Option<Vec<UploadOutcome>>> {
    let (profile, _) = active_session(&state)?;
    let picked = tauri::async_runtime::spawn_blocking(move || {
        window
            .dialog()
            .file()
            .set_parent(&window)
            .add_filter("Documents", KNOWLEDGE_EXTENSIONS)
            .add_filter("All files", &["*"])
            .blocking_pick_files()
    })
    .await
    .map_err(|e| AppError::internal(e.to_string()))?;
    let Some(picked) = picked else {
        return Ok(None);
    };
    let mut outcomes = Vec::with_capacity(picked.len());
    for file in picked {
        let Ok(path) = file.into_path() else {
            outcomes.push(UploadOutcome {
                filename: "document".into(),
                document: None,
                error: Some("that location cannot be read as a file".into()),
            });
            continue;
        };
        let filename = path
            .file_name()
            .map(|n| n.to_string_lossy().into_owned())
            .unwrap_or_else(|| "document".into());
        let result = upload_one(&state, &profile, &collection_id, &path, &filename).await;
        outcomes.push(match result {
            Ok(document) => UploadOutcome {
                filename,
                document: Some(document),
                error: None,
            },
            Err(e) => UploadOutcome {
                filename,
                document: None,
                error: Some(e.to_string()),
            },
        });
    }
    Ok(Some(outcomes))
}

async fn upload_one(
    state: &AppState,
    profile: &Profile,
    collection_id: &str,
    path: &std::path::Path,
    filename: &str,
) -> AppResult<Value> {
    let size = std::fs::metadata(path)?.len();
    if size > MAX_UPLOAD_BYTES {
        return Err(AppError::invalid(format!(
            "the file is {} MB; uploads are limited to {} MB",
            size / (1024 * 1024),
            MAX_UPLOAD_BYTES / (1024 * 1024)
        )));
    }
    let bytes = tokio::fs::read(path).await?;
    let token = state.profiles.token(&profile.id);
    let token = token.ok_or(AppError::NotSignedIn)?;
    let (http, url) = (&state.http, &profile.base_url);
    let result = http::upload(http, url, &token, collection_id, filename, bytes.clone()).await;
    match renewed(state, profile, &token, &result).await {
        Some(fresh) => http::upload(http, url, &fresh, collection_id, filename, bytes).await,
        None => result,
    }
}

pub fn events_sink(app: &AppHandle) -> Sink {
    let app = app.clone();
    Arc::new(move |out: Outgoing| {
        let _ = app.emit(EVENTS_CHANNEL, out);
    })
}

#[tauri::command]
pub fn events_start(app: AppHandle, state: State<'_, AppState>) -> AppResult<()> {
    let (profile, _) = active_session(&state)?;
    let (id, handle) = (profile.id.clone(), app.clone());
    // asked at each connection: the token is another one after an hour
    let token = move || handle.state::<AppState>().profiles.token(&id);
    state.events.start(
        &profile.id,
        &profile.base_url,
        Box::new(token),
        events_sink(&app),
    );
    Ok(())
}

#[tauri::command]
pub fn events_stop(app: AppHandle, state: State<'_, AppState>) {
    state.events.stop(&events_sink(&app));
}

#[tauri::command]
pub async fn lan_scan() -> AppResult<Vec<DiscoveredAgent>> {
    discovery::scan(Duration::from_secs(3))
        .await
        .map_err(|e| AppError::internal(format!("LAN scan failed: {e}")))
}

#[tauri::command]
pub fn lan_ipv4() -> Option<String> {
    crate::netinfo::detect_lan_ipv4()
}

/// Whether Windows Firewall has Lycosa's rule for the controller's port; null
/// where there is nothing to allow.
#[tauri::command]
pub async fn firewall_allowed(state: State<'_, AppState>) -> AppResult<Option<bool>> {
    let config = state.supervisor.config();
    if !config.expose_on_lan {
        return Ok(None);
    }
    Ok(firewall::allowed(config.lan_port).await)
}

#[tauri::command]
pub async fn firewall_allow(state: State<'_, AppState>) -> AppResult<()> {
    let port = state.supervisor.config().lan_port;
    firewall::allow(&state.supervisor.python(), port)
        .await
        .map_err(AppError::supervisor)
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct OAuthStart {
    id: String,
    callback_url: String,
}

#[tauri::command]
pub async fn oauth_loopback_start(
    state: State<'_, AppState>,
    path: Option<String>,
) -> AppResult<OAuthStart> {
    let (id, callback_url) = state
        .oauth
        .start(path.as_deref().unwrap_or("/callback"))
        .await?;
    Ok(OAuthStart { id, callback_url })
}

#[tauri::command]
pub async fn oauth_loopback_wait(
    state: State<'_, AppState>,
    id: String,
) -> AppResult<Option<oauth::Callback>> {
    // as long as the controller keeps a sign-in open: a first sign-in can
    // include a code by e-mail and a second factor
    state.oauth.wait(&id, Duration::from_secs(600)).await
}

#[tauri::command]
pub fn oauth_loopback_cancel(state: State<'_, AppState>, id: String) {
    state.oauth.cancel(&id);
}

#[tauri::command]
pub fn open_sign_in_page(app: AppHandle, url: String) -> AppResult<bool> {
    if !oauth::is_sign_in_page(&url) {
        return Err(AppError::invalid(
            "only a provider's documented sign-in page can be opened",
        ));
    }
    Ok(app.opener().open_url(url, None::<&str>).is_ok())
}

/// Open a model's or runtime's official download page (ADR-044). Lycosa
/// itself never downloads or installs models.
#[tauri::command]
pub fn open_official_link(app: AppHandle, url: String) -> AppResult<bool> {
    if !links::is_official_download(&url) {
        return Err(AppError::invalid(
            "only official model and runtime download pages can be opened",
        ));
    }
    Ok(app.opener().open_url(url, None::<&str>).is_ok())
}

/// Open a provider's own docs, "get a key" or data-policy page (Sprint 17
/// Phase D). Only hosts on `links::PROVIDER_PAGES` are ever opened.
#[tauri::command]
pub fn open_provider_page(app: AppHandle, url: String) -> AppResult<bool> {
    if !links::is_provider_page(&url) {
        return Err(AppError::invalid(
            "only a provider's own pages can be opened",
        ));
    }
    Ok(app.opener().open_url(url, None::<&str>).is_ok())
}

/// Open a page of Lycosa itself: its code, guide, changes and license.
#[tauri::command]
pub fn open_lycosa_page(app: AppHandle, url: String) -> AppResult<bool> {
    if !links::is_lycosa_page(&url) {
        return Err(AppError::invalid("only Lycosa's own pages can be opened"));
    }
    Ok(app.opener().open_url(url, None::<&str>).is_ok())
}

#[tauri::command]
pub fn standalone_status(state: State<'_, AppState>) -> Status {
    state.supervisor.status()
}

#[tauri::command]
pub async fn standalone_enable(state: State<'_, AppState>) -> AppResult<Status> {
    state
        .supervisor
        .set_enabled(true)
        .map_err(AppError::supervisor)?;
    state.supervisor.start().await.map_err(AppError::supervisor)
}

/// Stop the local controller and stop starting it with the app. Its data
/// stays where it is.
#[tauri::command]
pub async fn standalone_disable(state: State<'_, AppState>) -> AppResult<Status> {
    state.supervisor.stop().await;
    state
        .supervisor
        .set_enabled(false)
        .map_err(AppError::supervisor)?;
    Ok(state.supervisor.status())
}

#[tauri::command]
pub async fn standalone_start(state: State<'_, AppState>) -> AppResult<Status> {
    state.supervisor.start().await.map_err(AppError::supervisor)
}

#[tauri::command]
pub async fn standalone_stop(state: State<'_, AppState>) -> AppResult<Status> {
    state.supervisor.stop().await;
    Ok(state.supervisor.status())
}

#[tauri::command]
pub async fn standalone_restart(state: State<'_, AppState>) -> AppResult<Status> {
    state
        .supervisor
        .restart()
        .await
        .map_err(AppError::supervisor)
}

#[tauri::command]
pub fn standalone_logs(
    state: State<'_, AppState>,
    service: String,
    limit: Option<usize>,
) -> AppResult<Vec<LogLine>> {
    let known = ServiceName::ALL.iter().any(|s| s.key() == service)
        || matches!(service.as_str(), "supervisor" | "postgres-setup");
    if !known {
        return Err(AppError::invalid("unknown service"));
    }
    Ok(state.supervisor.logs(&service, limit.unwrap_or(400)))
}

/// Folders the local node's agent may work in (ADR-046).
#[tauri::command]
pub async fn standalone_set_workspace_folders(
    state: State<'_, AppState>,
    folders: Vec<String>,
) -> AppResult<Status> {
    state
        .supervisor
        .set_workspace_folders(folders)
        .await
        .map_err(AppError::supervisor)
}

/// Let the local node's agent run terminal commands (ADR-049).
#[tauri::command]
pub async fn standalone_set_agent_commands(
    state: State<'_, AppState>,
    enabled: bool,
) -> AppResult<Status> {
    state
        .supervisor
        .set_agent_commands(enabled)
        .await
        .map_err(AppError::supervisor)
}

/// Let the local node run this computer's own Claude Code for the Lycosa
/// user `owner`, and only for them (ADR-032, ADR-068); None turns it off.
#[tauri::command]
pub async fn standalone_set_claude_owner(
    state: State<'_, AppState>,
    owner: Option<String>,
) -> AppResult<Status> {
    state
        .supervisor
        .set_claude_owner(owner)
        .await
        .map_err(AppError::supervisor)
}

/// Let agents and bots search the web from this computer (ADR-071); None turns
/// it off.
#[tauri::command]
pub async fn standalone_set_web_search(
    state: State<'_, AppState>,
    web: Option<WebSearch>,
) -> AppResult<Status> {
    state
        .supervisor
        .set_web_search(web)
        .await
        .map_err(AppError::supervisor)
}

/// Give agents on this computer a browser (ADR-075); None turns it off.
#[tauri::command]
pub async fn standalone_set_browser(
    state: State<'_, AppState>,
    browser: Option<Browser>,
) -> AppResult<Status> {
    state
        .supervisor
        .set_browser(browser)
        .await
        .map_err(AppError::supervisor)
}

/// Let the voice assistant use this computer (ADR-096), or not.
#[tauri::command]
pub async fn standalone_set_computer_control(
    state: State<'_, AppState>,
    on: bool,
) -> AppResult<Status> {
    state
        .supervisor
        .set_computer_control(on)
        .await
        .map_err(AppError::supervisor)
}

/// The OS folder picker; returns the chosen absolute path, or None.
#[tauri::command]
pub async fn pick_folder(window: WebviewWindow) -> AppResult<Option<String>> {
    let picked = tauri::async_runtime::spawn_blocking(move || {
        window
            .dialog()
            .file()
            .set_parent(&window)
            .blocking_pick_folder()
    })
    .await
    .map_err(|e| AppError::internal(e.to_string()))?;
    Ok(picked
        .and_then(|p| p.into_path().ok())
        .map(|p| p.to_string_lossy().into_owned()))
}

/// Save a picture of the chat (ADR-084) where the user chooses. The webview gives only a
/// PNG and its line; the OS dialog gives the path. False when the user closed the dialog.
#[tauri::command]
pub async fn save_picture(window: WebviewWindow, line: String, base64: String) -> AppResult<bool> {
    save_where_chosen(window, picture_data(&base64)?, picture_name(&line), "png").await
}

/// The same for a diagram that a model wrote and the page drew (ADR-088).
#[tauri::command]
pub async fn save_diagram(window: WebviewWindow, kind: String, base64: String) -> AppResult<bool> {
    let (data, ending) = match kind.as_str() {
        "png" => (picture_data(&base64)?, "png"),
        "svg" => (drawing_data(&base64)?, "svg"),
        _ => return Err(AppError::invalid("a diagram is saved as PNG or SVG")),
    };
    save_where_chosen(window, data, dated("Diagram", ending), ending).await
}

async fn save_where_chosen(
    window: WebviewWindow,
    data: Vec<u8>,
    name: String,
    ending: &'static str,
) -> AppResult<bool> {
    let picked = tauri::async_runtime::spawn_blocking(move || {
        window
            .dialog()
            .file()
            .set_parent(&window)
            .set_file_name(name)
            .add_filter("Picture", &[ending])
            .blocking_save_file()
    })
    .await
    .map_err(|e| AppError::internal(e.to_string()))?;
    let Some(path) = picked.and_then(|p| p.into_path().ok()) else {
        return Ok(false);
    };
    tokio::fs::write(&path, data)
        .await
        .map_err(|e| AppError::invalid(e.to_string()))?;
    Ok(true)
}

const MAX_PICTURE_BYTES: usize = 8 * 1024 * 1024;

fn decoded(base64: &str) -> AppResult<Vec<u8>> {
    use base64::Engine;
    if base64.len() > MAX_PICTURE_BYTES * 4 / 3 + 4 {
        return Err(AppError::invalid("this picture is too large"));
    }
    base64::engine::general_purpose::STANDARD
        .decode(base64)
        .map_err(|_| AppError::invalid("this isn't a picture"))
}

fn picture_data(base64: &str) -> AppResult<Vec<u8>> {
    let data = decoded(base64)?;
    if !data.starts_with(b"\x89PNG\r\n\x1a\n") {
        return Err(AppError::invalid("this isn't a picture"));
    }
    Ok(data)
}

/// An SVG can hold scripts, and a browser that opens the file would run them.
fn drawing_data(base64: &str) -> AppResult<Vec<u8>> {
    let data = decoded(base64)?;
    let text = std::str::from_utf8(&data).map_err(|_| AppError::invalid("this isn't a drawing"))?;
    if !text.starts_with("<svg") || text.to_ascii_lowercase().contains("<script") {
        return Err(AppError::invalid("this isn't a drawing"));
    }
    Ok(data)
}

/// "Picture of github.com, 1280 × 720, 03:12" becomes a name that every system takes.
fn picture_name(line: &str) -> String {
    let site = line
        .strip_prefix("Picture of ")
        .and_then(|rest| rest.split(',').next())
        .unwrap_or("page");
    let site: String = site
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '-'))
        .take(80)
        .collect();
    dated(if site.is_empty() { "page" } else { &site }, "png")
}

fn dated(name: &str, ending: &str) -> String {
    let now = chrono::Local::now().format("%Y-%m-%d %H.%M.%S");
    format!("{name} {now}.{ending}")
}

#[cfg(test)]
mod picture_tests {
    use super::*;

    #[test]
    fn a_diagram_is_saved_only_as_a_drawing_without_scripts() {
        use base64::Engine;
        let as_sent = |t: &str| base64::engine::general_purpose::STANDARD.encode(t);
        assert!(drawing_data(&as_sent("<svg viewBox=\"0 0 1 1\"><path/></svg>")).is_ok());
        for wrong in [
            "",
            "<html></html>",
            "<svg><SCRIPT>1</SCRIPT></svg>",
            "MZ\u{90}",
        ] {
            assert!(drawing_data(&as_sent(wrong)).is_err(), "{wrong}");
        }
    }

    #[test]
    fn only_a_png_is_saved_and_its_name_holds_no_path() {
        assert!(picture_data("iVBORw0KGgo=").is_ok());
        for wrong in ["", "TVqQAAMAAAA=", "not base64!"] {
            assert!(picture_data(wrong).is_err(), "{wrong}");
        }
        assert!(
            picture_name("Picture of github.com, 1280 × 720, 03:12").starts_with("github.com 20")
        );
        let odd = picture_name("Picture of ..\\..\\a/b:c.exe, 1");
        assert!(
            !odd.contains(['\\', '/', ':']) && odd.ends_with(".png"),
            "{odd}"
        );
    }
}

#[tauri::command]
pub async fn standalone_set_network(
    state: State<'_, AppState>,
    expose_on_lan: bool,
    lan_port: u16,
) -> AppResult<Status> {
    state
        .supervisor
        .set_network(expose_on_lan, lan_port)
        .await
        .map_err(AppError::supervisor)
}

#[tauri::command]
pub async fn standalone_set_local_node(
    state: State<'_, AppState>,
    enabled: bool,
) -> AppResult<Status> {
    state
        .supervisor
        .set_local_node(enabled)
        .await
        .map_err(AppError::supervisor)
}

/// One-click sign-in to this computer's controller with its generated admin
/// account. The password goes from the supervisor straight to the login
/// request; the webview gets only the resulting principal.
#[tauri::command]
pub async fn standalone_sign_in(state: State<'_, AppState>) -> AppResult<Value> {
    let api_url = state
        .supervisor
        .status()
        .api_url
        .ok_or_else(|| AppError::supervisor("the local controller is not running"))?;
    let (email, password) = state
        .supervisor
        .admin_credentials()
        .await
        .ok_or_else(|| AppError::supervisor("the local controller has no admin account yet"))?;
    let profile = state.profiles.upsert_local(&api_url)?;
    let (token, me) = login(&state.http, &api_url, &email, &password).await?;
    state.profiles.set_token(&profile.id, &token)?;
    state.profiles.set_renews(&profile.id, true)?;
    state.profiles.set_active(&profile.id)?;
    Ok(me)
}

#[tauri::command]
pub fn standalone_open_data_dir(app: AppHandle, state: State<'_, AppState>) -> AppResult<()> {
    let dir = state.supervisor.data_dir();
    std::fs::create_dir_all(&dir)?;
    app.opener()
        .open_path(dir.to_string_lossy(), None::<&str>)
        .map_err(|e| AppError::internal(e.to_string()))
}

#[tauri::command]
pub async fn standalone_backup_now(state: State<'_, AppState>) -> AppResult<String> {
    state
        .supervisor
        .backup_now()
        .await
        .map(|p| p.to_string_lossy().into_owned())
        .map_err(AppError::supervisor)
}

#[tauri::command]
pub fn update_status(state: State<'_, AppState>) -> UpdateStatus {
    state.updates.status()
}

#[tauri::command]
pub async fn update_look(app: AppHandle, state: State<'_, AppState>) -> AppResult<UpdateStatus> {
    state.updates.look(app.updater_builder()).await
}

#[tauri::command]
pub async fn update_get(state: State<'_, AppState>) -> AppResult<UpdateStatus> {
    state.updates.get().await
}

#[tauri::command]
pub fn update_stop(state: State<'_, AppState>) {
    state.updates.stop();
}

/// How much works on this computer now, which an update would stop: the numbers of its own
/// controller, whichever one the page shows. None: it can't be known.
#[tauri::command]
pub async fn update_work(state: State<'_, AppState>) -> AppResult<Option<Value>> {
    if matches!(
        state.supervisor.status().phase,
        Phase::Off | Phase::Unavailable
    ) {
        return Ok(Some(Value::Object(Default::default())));
    }
    let (views, _) = state.profiles.views();
    let local = views.iter().find(|p| p.kind == ProfileKind::Local);
    let signed_in = local.and_then(|p| state.profiles.get(&p.id).zip(state.profiles.token(&p.id)));
    let Some((profile, token)) = signed_in else {
        return Ok(None);
    };
    let call = ApiCall {
        method: "GET".into(),
        path: "/api/v1/work".into(),
        timeout_ms: Some(5_000),
        ..Default::default()
    };
    Ok(send(&state, &profile, &token, &call).await.ok())
}

/// The services end first, as when the app is closed: the installer replaces their files.
#[tauri::command]
pub async fn update_install(app: AppHandle, state: State<'_, AppState>) -> AppResult<()> {
    let supervisor = state.supervisor.clone();
    let ran = !matches!(supervisor.status().phase, Phase::Off | Phase::Unavailable);
    if let Err(error) = state.updates.install(supervisor.stop()).await {
        if ran {
            tauri::async_runtime::spawn(async move {
                let _ = supervisor.start().await;
            });
        }
        return Err(error);
    }
    app.request_restart();
    Ok(())
}

#[cfg(test)]
mod tests {
    use std::sync::Mutex;

    use tokio::io::{AsyncReadExt, AsyncWriteExt};

    use super::*;
    use crate::controller::profiles::MemoryTokens;
    use crate::supervisor::config::Secrets;

    /// A controller that takes the token "fresh" only, and gives it to whoever
    /// signs in. Returns its address and what it was asked.
    async fn controller() -> (String, Arc<Mutex<Vec<String>>>) {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}", listener.local_addr().unwrap());
        let asked = Arc::new(Mutex::new(Vec::new()));
        let seen = asked.clone();
        tokio::spawn(async move {
            while let Ok((mut socket, _)) = listener.accept().await {
                let mut raw = vec![0; 8192];
                let read = socket.read(&mut raw).await.unwrap();
                let text = String::from_utf8_lossy(&raw[..read]).to_lowercase();
                let line = text.split(" http/1.1").next().unwrap().to_string();
                let (status, body) = if line == "post /api/v1/auth/login" {
                    ("200 OK", r#"{"access_token": "fresh"}"#)
                } else if text.contains("authorization: bearer fresh") {
                    ("200 OK", r#"{"role": "admin"}"#)
                } else {
                    ("401 Unauthorized", r#"{"error": {"code": "unauthorized"}}"#)
                };
                seen.lock()
                    .unwrap()
                    .push(format!("{line} {}", &status[..3]));
                let head = format!("HTTP/1.1 {status}\r\nConnection: close\r\n");
                let answer = format!("{head}Content-Length: {}\r\n\r\n{body}", body.len());
                socket.write_all(answer.as_bytes()).await.unwrap();
            }
        });
        (url, asked)
    }

    /// The app an hour after a sign-in at `url`.
    fn app(dir: &tempfile::TempDir, url: &str, one_click: bool) -> AppState {
        let supervisor = Supervisor::new(dir.path().join("rt"), dir.path().join("data"), "0.9.0");
        std::fs::create_dir_all(dir.path().join("data")).unwrap();
        Secrets::load_or_create(&dir.path().join("data").join("secrets.json")).unwrap();
        supervisor.answers_at(url);
        let file = dir.path().join("profiles.json");
        let profiles = ProfileStore::load(file, Box::<MemoryTokens>::default());
        let profile = profiles.upsert_local(url).unwrap();
        profiles.set_token(&profile.id, "expired").unwrap();
        profiles.set_renews(&profile.id, one_click).unwrap();
        AppState {
            profiles,
            http: http::http_client(),
            events: EventsHub::default(),
            oauth: Receivers::default(),
            supervisor,
            renewals: Renewals::default(),
            updates: Updates::new(Default::default(), true),
        }
    }

    #[tokio::test]
    async fn a_call_after_an_hour_signs_in_again_and_is_repeated() {
        let dir = tempfile::tempdir().unwrap();
        let (url, asked) = controller().await;
        let state = app(&dir, &url, true);
        let (profile, token) = active_session(&state).unwrap();
        let answer = send(&state, &profile, &token, &get("/api/v1/nodes")).await;
        assert_eq!(answer.unwrap()["role"], "admin");
        let expected = [
            "get /api/v1/nodes 401",
            "post /api/v1/auth/login 200",
            "get /api/v1/me 200",
            "get /api/v1/nodes 200",
        ];
        assert_eq!(*asked.lock().unwrap(), expected);
        assert_eq!(state.profiles.token(&profile.id).as_deref(), Some("fresh"));
    }

    #[tokio::test]
    async fn an_account_whose_password_was_typed_is_asked_again() {
        let dir = tempfile::tempdir().unwrap();
        let (url, asked) = controller().await;
        let state = app(&dir, &url, false);
        let (profile, token) = active_session(&state).unwrap();
        let answer = send(&state, &profile, &token, &get("/api/v1/nodes")).await;
        assert!(matches!(answer, Err(AppError::Api { status: 401, .. })));
        assert_eq!(*asked.lock().unwrap(), ["get /api/v1/nodes 401"]);
    }
}
