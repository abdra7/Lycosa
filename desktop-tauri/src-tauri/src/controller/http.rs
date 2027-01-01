//! Requests to a controller, made in Rust on the webview's behalf. The
//! webview names a method and an `/api/v1/...` path; Rust adds the active
//! profile's base URL and token, applies the per-call timeout, and refuses
//! anything outside the API. Redirects are never followed (ADR-031's rule for
//! credential-bearing requests, applied to all of them).

use std::time::Duration;

use reqwest::{Client, Method};
use serde::Deserialize;
use serde_json::Value;

use crate::error::{AppError, AppResult};

use super::profiles::is_loopback;

pub const DEFAULT_TIMEOUT: Duration = Duration::from_secs(15);
/// Model pulls (16 min) are the longest call the app makes.
pub const MAX_TIMEOUT: Duration = Duration::from_secs(20 * 60);
// a message can have 20 MB of pictures, a third more in base64
const MAX_BODY: usize = 32 * 1024 * 1024;

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ApiCall {
    pub method: String,
    pub path: String,
    #[serde(default)]
    pub query: Vec<(String, String)>,
    #[serde(default)]
    pub body: Option<Value>,
    #[serde(default)]
    pub timeout_ms: Option<u64>,
    /// The body carries a credential: HTTPS or a loopback controller only.
    #[serde(default)]
    pub secret: bool,
}

pub fn http_client() -> Client {
    Client::builder()
        .redirect(reqwest::redirect::Policy::none())
        .no_proxy()
        .connect_timeout(Duration::from_secs(10))
        .user_agent(concat!("Lycosa-Desktop/", env!("CARGO_PKG_VERSION")))
        .build()
        .expect("the HTTP client must build")
}

/// Only the controller API and its liveness probe are reachable; no `..`,
/// no doubled slashes, no characters outside a URL path.
pub fn validate_path(path: &str) -> AppResult<()> {
    let ok_chars = path
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || matches!(c, '/' | '-' | '_' | '.' | '~' | '%'));
    let under_api = path.starts_with("/api/v1/") || path == "/healthz";
    if !ok_chars
        || !under_api
        || path.contains("//")
        || path.split('/').any(|s| s == "." || s == "..")
    {
        return Err(AppError::invalid(format!("refusing a request to {path:?}")));
    }
    Ok(())
}

pub fn parse_method(method: &str) -> AppResult<Method> {
    match method {
        "GET" => Ok(Method::GET),
        "POST" => Ok(Method::POST),
        "PUT" => Ok(Method::PUT),
        "PATCH" => Ok(Method::PATCH),
        "DELETE" => Ok(Method::DELETE),
        other => Err(AppError::invalid(format!("unsupported method {other}"))),
    }
}

/// Routes whose request bodies carry credentials (or, for Phantom, content
/// that must not cross the network unencrypted), whatever the webview says.
pub fn always_secret(method: &Method, path: &str, body: Option<&Value>) -> bool {
    let carries = |key: &str| body.and_then(|b| b.get(key)).is_some_and(|v| !v.is_null());
    (method == Method::PUT
        && path.starts_with("/api/v1/admin/providers/")
        && path.ends_with("/credential"))
        || path == "/api/v1/llm/oauth/openrouter/complete"
        || path.starts_with("/api/v1/phantom/tasks")
        || (path.starts_with("/api/v1/llm/accounts") && carries("api_key"))
}

pub fn check_transport(base_url: &str, secret: bool) -> AppResult<()> {
    if secret && !base_url.starts_with("https://") && !is_loopback(base_url) {
        return Err(AppError::Insecure {
            message: "API keys and private inputs need an HTTPS controller URL, or a controller on this computer (localhost).".into(),
        });
    }
    Ok(())
}

pub fn unreachable(base_url: &str, error: &reqwest::Error) -> AppError {
    let message = if error.is_timeout() {
        "the request timed out".to_string()
    } else if error.is_connect() {
        "the connection failed".to_string()
    } else {
        "the request failed".to_string()
    };
    AppError::Unreachable {
        base_url: base_url.to_string(),
        message,
    }
}

/// Decode a controller response: JSON (or null when empty) on success, the
/// error envelope otherwise.
pub fn decode(status: u16, bytes: &[u8]) -> AppResult<Value> {
    let body: Value = if bytes.is_empty() {
        Value::Null
    } else {
        serde_json::from_slice(bytes)
            .unwrap_or_else(|_| Value::String(String::from_utf8_lossy(bytes).into_owned()))
    };
    if status >= 400 {
        return Err(AppError::from_envelope(status, &body));
    }
    if (300..400).contains(&status) {
        return Err(AppError::Insecure {
            message: "the controller tried to redirect the request; redirects are not followed"
                .into(),
        });
    }
    Ok(body)
}

pub async fn send(
    client: &Client,
    base_url: &str,
    token: Option<&str>,
    call: &ApiCall,
) -> AppResult<Value> {
    validate_path(&call.path)?;
    let method = parse_method(&call.method)?;
    let secret = call.secret || always_secret(&method, &call.path, call.body.as_ref());
    check_transport(base_url, secret)?;
    let timeout = call
        .timeout_ms
        .map(Duration::from_millis)
        .unwrap_or(DEFAULT_TIMEOUT)
        .min(MAX_TIMEOUT);
    let mut request = client
        .request(method, format!("{base_url}{}", call.path))
        .timeout(timeout);
    if !call.query.is_empty() {
        request = request.query(&call.query);
    }
    if let Some(token) = token {
        request = request.bearer_auth(token);
    }
    if call.path.starts_with("/api/v1/phantom/") {
        request = request.header("Cache-Control", "no-store");
    }
    if let Some(body) = &call.body {
        let bytes = serde_json::to_vec(body).map_err(|e| AppError::invalid(e.to_string()))?;
        if bytes.len() > MAX_BODY {
            return Err(AppError::invalid("request body too large"));
        }
        request = request
            .header("Content-Type", "application/json")
            .body(bytes);
    }
    let response = request
        .send()
        .await
        .map_err(|e| unreachable(base_url, &e))?;
    let status = response.status().as_u16();
    let bytes = response
        .bytes()
        .await
        .map_err(|e| unreachable(base_url, &e))?;
    decode(status, &bytes)
}

/// Multipart upload of one file to a knowledge collection. Ingestion is
/// synchronous on the controller, so this waits up to five minutes.
pub async fn upload(
    client: &Client,
    base_url: &str,
    token: &str,
    collection_id: &str,
    filename: &str,
    bytes: Vec<u8>,
) -> AppResult<Value> {
    if collection_id.is_empty()
        || collection_id.len() > 64
        || !collection_id
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '-')
    {
        return Err(AppError::invalid("invalid collection id"));
    }
    let part = reqwest::multipart::Part::bytes(bytes).file_name(filename.to_string());
    let form = reqwest::multipart::Form::new().part("file", part);
    let response = client
        .post(format!(
            "{base_url}/api/v1/knowledge/collections/{collection_id}/documents"
        ))
        .bearer_auth(token)
        .timeout(Duration::from_secs(300))
        .multipart(form)
        .send()
        .await
        .map_err(|e| unreachable(base_url, &e))?;
    let status = response.status().as_u16();
    let bytes = response
        .bytes()
        .await
        .map_err(|e| unreachable(base_url, &e))?;
    decode(status, &bytes)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn only_api_paths_are_allowed() {
        for ok in [
            "/api/v1/me",
            "/healthz",
            "/api/v1/nodes/abc-123/models",
            "/api/v1/llm/routing/default",
        ] {
            assert!(validate_path(ok).is_ok(), "{ok}");
        }
        for bad in [
            "/metrics",
            "/api/v1/../metrics",
            "/api/v1//me",
            "http://evil/api/v1/me",
            "/api/v1/me?x=1",
            "/api/v1/me#f",
            "api/v1/me",
            "/api/v1/a b",
            "/api/v10/me",
        ] {
            assert!(validate_path(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn credential_routes_are_always_secret() {
        assert!(always_secret(
            &Method::PUT,
            "/api/v1/admin/providers/openai/credential",
            None
        ));
        assert!(always_secret(
            &Method::POST,
            "/api/v1/llm/oauth/openrouter/complete",
            None
        ));
        assert!(always_secret(&Method::POST, "/api/v1/phantom/tasks", None));
        assert!(always_secret(
            &Method::POST,
            "/api/v1/llm/accounts",
            Some(&json!({"api_key": "k"}))
        ));
        assert!(!always_secret(
            &Method::POST,
            "/api/v1/llm/accounts",
            Some(&json!({"label": "x"}))
        ));
        assert!(!always_secret(&Method::GET, "/api/v1/nodes", None));
    }

    #[test]
    fn secrets_need_https_or_loopback() {
        assert!(check_transport("http://192.168.1.5:8000", true).is_err());
        assert!(check_transport("http://127.0.0.1:8000", true).is_ok());
        assert!(check_transport("https://ctl.example", true).is_ok());
        assert!(check_transport("http://192.168.1.5:8000", false).is_ok());
    }

    #[test]
    fn responses_decode_like_the_dart_client() {
        assert_eq!(decode(204, b"").unwrap(), Value::Null);
        assert_eq!(decode(200, br#"{"a":1}"#).unwrap(), json!({"a": 1}));
        let err = decode(
            401,
            br#"{"error":{"code":"unauthorized","message":"Not authenticated"}}"#,
        )
        .unwrap_err();
        assert!(matches!(err, AppError::Api { status: 401, .. }));
        assert!(matches!(
            decode(307, b"").unwrap_err(),
            AppError::Insecure { .. }
        ));
    }
}
