//! Browser sign-ins that redirect to this machine (ADR-031, ADR-045): a
//! one-shot listener on 127.0.0.1 receives the redirect and hands its query
//! parameters to the frontend, which relays them to the controller. Only
//! this machine can deliver a code; the listener closes after the first
//! callback, a cancel or a timeout. PKCE verifiers, state and nonces never leave the
//! controller.
//!
//! - OpenRouter: `/callback?code=…`
//! - Sign in with ChatGPT: `/auth/callback?code=…&state=…&client_id=…`

use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde::Serialize;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpListener;
use tokio::sync::Notify;

use crate::error::{AppError, AppResult};
use crate::supervisor::config::random_hex;

const PAGE: &str = "<html><body style=\"font-family:sans-serif\"><p>Lycosa received the \
                    sign-in. You can close this window.</p></body></html>";

/// The callback paths a provider's documented flow redirects to.
pub const CALLBACK_PATHS: &[&str] = &["/callback", "/auth/callback"];

/// What the provider sent back to the loopback listener.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Callback {
    pub code: Option<String>,
    pub state: Option<String>,
    pub client_id: Option<String>,
    pub error: Option<String>,
}

#[derive(Default)]
pub struct Receivers {
    ready: Mutex<HashMap<String, (TcpListener, &'static str)>>,
    /// The waits that are running, to end them on cancel.
    waiting: Mutex<HashMap<String, Arc<Notify>>>,
}

impl Receivers {
    /// Bind a fresh listener for `path`; returns its id and the callback URL
    /// to give the controller.
    pub async fn start(&self, path: &str) -> AppResult<(String, String)> {
        let path = *CALLBACK_PATHS
            .iter()
            .find(|p| **p == path)
            .ok_or_else(|| AppError::invalid("unsupported sign-in callback path"))?;
        let listener = TcpListener::bind("127.0.0.1:0").await?;
        let port = listener.local_addr()?.port();
        let id = random_hex(8);
        self.ready
            .lock()
            .unwrap()
            .insert(id.clone(), (listener, path));
        Ok((id, format!("http://127.0.0.1:{port}{path}")))
    }

    pub fn cancel(&self, id: &str) {
        self.ready.lock().unwrap().remove(id);
        if let Some(wait) = self.waiting.lock().unwrap().remove(id) {
            wait.notify_one();
        }
    }

    /// Wait for the redirect; None on timeout or cancel.
    pub async fn wait(&self, id: &str, timeout: Duration) -> AppResult<Option<Callback>> {
        let (listener, path) = self
            .ready
            .lock()
            .unwrap()
            .remove(id)
            .ok_or_else(|| AppError::invalid("unknown sign-in listener"))?;
        let cancelled = Arc::new(Notify::new());
        self.waiting
            .lock()
            .unwrap()
            .insert(id.to_string(), cancelled.clone());
        let received = tokio::select! {
            received = receive(listener, path, timeout) => received,
            () = cancelled.notified() => None,
        };
        self.waiting.lock().unwrap().remove(id);
        Ok(received)
    }
}

/// The first callback on `path`; None on timeout.
async fn receive(listener: TcpListener, path: &str, timeout: Duration) -> Option<Callback> {
    let deadline = tokio::time::Instant::now() + timeout;
    loop {
        let accepted = tokio::time::timeout_at(deadline, listener.accept()).await;
        let Ok(Ok((mut stream, _))) = accepted else {
            return None;
        };
        let mut buf = vec![0u8; 8192];
        let mut len = 0;
        while len < buf.len() {
            match tokio::time::timeout(Duration::from_secs(5), stream.read(&mut buf[len..])).await {
                Ok(Ok(0)) | Err(_) | Ok(Err(_)) => break,
                Ok(Ok(n)) => {
                    len += n;
                    if buf[..len].windows(4).any(|w| w == b"\r\n\r\n") {
                        break;
                    }
                }
            }
        }
        let request = String::from_utf8_lossy(&buf[..len]);
        let callback = callback_from_request(&request, path);
        let (status, body) = match callback {
            Some(_) => ("200 OK", PAGE),
            None => ("404 Not Found", "Not found"),
        };
        let response = format!(
                "HTTP/1.1 {status}\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                body.len()
            );
        let _ = stream.write_all(response.as_bytes()).await;
        let _ = stream.shutdown().await;
        if callback.is_some() {
            return callback;
        }
    }
}

/// The sign-in parameters of a `GET <path>?...` request line: a callback
/// needs a non-empty `code` or an `error` (e.g. the user declined).
pub fn callback_from_request(request: &str, path: &str) -> Option<Callback> {
    let line = request.lines().next()?;
    let mut parts = line.split_whitespace();
    if parts.next()? != "GET" {
        return None;
    }
    let target = parts.next()?;
    let url = url::Url::parse(&format!("http://127.0.0.1{target}")).ok()?;
    if url.path() != path {
        return None;
    }
    let get = |name: &str| {
        url.query_pairs()
            .find(|(k, _)| k == name)
            .map(|(_, v)| v.into_owned())
            .filter(|v| !v.is_empty() && v.len() <= 4096)
    };
    let callback = Callback {
        code: get("code"),
        state: get("state"),
        client_id: get("client_id"),
        error: get("error"),
    };
    (callback.code.is_some() || callback.error.is_some()).then_some(callback)
}

/// Only the providers' documented sign-in pages are ever handed to the OS
/// browser, as a single argument to the platform URL handler.
pub fn is_sign_in_page(url: &str) -> bool {
    url::Url::parse(url).is_ok_and(|u| {
        u.scheme() == "https"
            && u.port().is_none()
            && u.username().is_empty()
            && match u.host_str() {
                Some("openrouter.ai") => true,
                Some("auth.openai.com") => u.path() == "/api/accounts/authorize",
                _ => false,
            }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn extracts_the_callback() {
        let cb = callback_from_request(
            "GET /callback?code=abc%2F1&state=x HTTP/1.1\r\nHost: x\r\n\r\n",
            "/callback",
        )
        .unwrap();
        assert_eq!(cb.code.as_deref(), Some("abc/1"));
        assert_eq!(cb.state.as_deref(), Some("x"));
        let chatgpt = callback_from_request(
            "GET /auth/callback?code=c1&state=s1&client_id=oaiapp_1&scope=openid HTTP/1.1\r\n\r\n",
            "/auth/callback",
        )
        .unwrap();
        assert_eq!(chatgpt.client_id.as_deref(), Some("oaiapp_1"));
        let declined = callback_from_request(
            "GET /auth/callback?error=access_denied&state=s1 HTTP/1.1\r\n\r\n",
            "/auth/callback",
        )
        .unwrap();
        assert_eq!(declined.error.as_deref(), Some("access_denied"));
        assert_eq!(declined.code, None);
        assert_eq!(
            callback_from_request("GET /favicon.ico HTTP/1.1\r\n\r\n", "/callback"),
            None
        );
        assert_eq!(
            callback_from_request("POST /callback?code=x HTTP/1.1\r\n\r\n", "/callback"),
            None
        );
        assert_eq!(
            callback_from_request("GET /callback?code= HTTP/1.1\r\n\r\n", "/callback"),
            None
        );
        // a code on the other provider's path is ignored
        assert_eq!(
            callback_from_request("GET /callback?code=x HTTP/1.1\r\n\r\n", "/auth/callback"),
            None
        );
    }

    #[test]
    fn only_documented_sign_in_pages_open() {
        assert!(is_sign_in_page("https://openrouter.ai/auth?callback_url=x"));
        assert!(is_sign_in_page(
            "https://auth.openai.com/api/accounts/authorize?client_id=dynamic_agent_client"
        ));
        assert!(!is_sign_in_page("https://auth.openai.com/other"));
        assert!(!is_sign_in_page("http://openrouter.ai/auth"));
        assert!(!is_sign_in_page("https://openrouter.ai.evil.com/auth"));
        assert!(!is_sign_in_page(
            "https://u:p@auth.openai.com/api/accounts/authorize"
        ));
        assert!(!is_sign_in_page("file:///etc/passwd"));
    }

    #[tokio::test]
    async fn unsupported_paths_are_refused() {
        assert!(Receivers::default().start("/evil").await.is_err());
    }

    #[tokio::test]
    async fn cancel_ends_a_wait_and_closes_the_port() {
        let receivers = std::sync::Arc::new(Receivers::default());
        let (id, callback) = receivers.start("/auth/callback").await.unwrap();
        let address = url::Url::parse(&callback)
            .unwrap()
            .socket_addrs(|| None)
            .unwrap()[0];
        let waiting = receivers.clone();
        let wait_id = id.clone();
        let waiter =
            tokio::spawn(async move { waiting.wait(&wait_id, Duration::from_secs(30)).await });
        tokio::time::sleep(Duration::from_millis(100)).await;
        receivers.cancel(&id);
        let ended = tokio::time::timeout(Duration::from_secs(2), waiter)
            .await
            .expect("the wait went on after cancel")
            .unwrap()
            .unwrap();
        assert_eq!(ended, None);
        // a program that another test starts right now holds a copy of the port
        // until it runs, so give it a moment
        let closed = async {
            while tokio::net::TcpStream::connect(address).await.is_ok() {
                tokio::time::sleep(Duration::from_millis(20)).await;
            }
        };
        tokio::time::timeout(Duration::from_secs(2), closed)
            .await
            .expect("the port stayed open after cancel");
    }

    #[tokio::test]
    async fn receives_one_callback() {
        let receivers = Receivers::default();
        let (id, callback) = receivers.start("/auth/callback").await.unwrap();
        assert!(callback.ends_with("/auth/callback"));
        let port: u16 = callback
            .split(':')
            .nth(2)
            .unwrap()
            .split('/')
            .next()
            .unwrap()
            .parse()
            .unwrap();
        let waiter =
            tokio::spawn(async move { receivers.wait(&id, Duration::from_secs(10)).await });
        tokio::time::sleep(Duration::from_millis(100)).await;
        let mut probe = tokio::net::TcpStream::connect(("127.0.0.1", port))
            .await
            .unwrap();
        probe
            .write_all(b"GET /other HTTP/1.1\r\n\r\n")
            .await
            .unwrap();
        let mut sink = Vec::new();
        let _ = probe.read_to_end(&mut sink).await;
        assert!(String::from_utf8_lossy(&sink).starts_with("HTTP/1.1 404"));
        let mut real = tokio::net::TcpStream::connect(("127.0.0.1", port))
            .await
            .unwrap();
        real.write_all(
            b"GET /auth/callback?code=the-code&state=s&client_id=oaiapp_9 HTTP/1.1\r\n\r\n",
        )
        .await
        .unwrap();
        let got = waiter.await.unwrap().unwrap().unwrap();
        assert_eq!(got.code.as_deref(), Some("the-code"));
        assert_eq!(got.client_id.as_deref(), Some("oaiapp_9"));
    }
}
