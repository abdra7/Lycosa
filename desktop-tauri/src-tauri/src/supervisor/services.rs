//! Launch recipes for the long-running services: Qdrant, the Lycosa API and
//! the optional local agent. Each returns a ready-to-spawn command; the
//! supervisor owns spawning, readiness and restarts.

use std::path::Path;

use super::config::{Browser, Secrets, WebSearch};
use super::paths::{DataLayout, RuntimeLayout};
use super::postgres::{DB_NAME, DB_USER};
use super::process::{self, Env};

pub fn qdrant_command(
    runtime: &RuntimeLayout,
    data: &DataLayout,
    secrets: &Secrets,
    http_port: u16,
    grpc_port: u16,
) -> tokio::process::Command {
    let env = process::with(
        &process::base_env(),
        &[
            ("QDRANT__SERVICE__HOST", "127.0.0.1".into()),
            ("QDRANT__SERVICE__HTTP_PORT", http_port.to_string()),
            ("QDRANT__SERVICE__GRPC_PORT", grpc_port.to_string()),
            ("QDRANT__SERVICE__API_KEY", secrets.qdrant_api_key.clone()),
            (
                "QDRANT__STORAGE__STORAGE_PATH",
                data.qdrant_storage().to_string_lossy().into(),
            ),
            (
                "QDRANT__STORAGE__SNAPSHOTS_PATH",
                data.qdrant_snapshots().to_string_lossy().into(),
            ),
            ("QDRANT__TELEMETRY_DISABLED", "true".into()),
            ("QDRANT__LOG_LEVEL", "INFO".into()),
        ],
    );
    // qdrant writes a marker file into its working directory
    process::command(&runtime.qdrant(), &[], &data.root, &env)
}

/// Where the API listens: loopback by default; every interface in
/// network-controller mode.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Bind {
    Loopback,
    AllInterfaces,
}

impl Bind {
    pub fn host(self) -> &'static str {
        match self {
            Bind::Loopback => "127.0.0.1",
            Bind::AllInterfaces => "0.0.0.0",
        }
    }
}

pub struct BackendEnv {
    pub postgres_port: u16,
    pub qdrant_http_port: u16,
}

/// The backend's environment: everything explicit, production checks on
/// (ADR-022 fails fast on weak secrets; ours are generated), one worker so
/// no Redis is needed (ADR-028), and the source tree on PYTHONPATH because
/// the backend resolves its config files relative to its source (Docker
/// does the same through uvicorn's app dir).
pub fn backend_env(
    runtime: &RuntimeLayout,
    data: &DataLayout,
    secrets: &Secrets,
    ports: &BackendEnv,
) -> Env {
    process::with(
        &process::base_env(),
        &[
            (
                "DATABASE_URL",
                format!(
                    "postgresql+asyncpg://{DB_USER}:{}@127.0.0.1:{}/{DB_NAME}",
                    secrets.postgres_password, ports.postgres_port
                ),
            ),
            (
                "QDRANT_URL",
                format!("http://127.0.0.1:{}", ports.qdrant_http_port),
            ),
            ("QDRANT_API_KEY", secrets.qdrant_api_key.clone()),
            ("DATA_DIR", data.backend_data().to_string_lossy().into()),
            ("JWT_SECRET", secrets.jwt_secret.clone()),
            ("DEFAULT_ADMIN_EMAIL", secrets.admin_email.clone()),
            ("DEFAULT_ADMIN_PASSWORD", secrets.admin_password.clone()),
            ("ENVIRONMENT", "production".into()),
            ("WORKERS", "1".into()),
            ("LOG_LEVEL", "info".into()),
            ("PYTHONPATH", runtime.backend_dir().to_string_lossy().into()),
            ("PYTHONNOUSERSITE", "1".into()),
            ("PYTHONDONTWRITEBYTECODE", "1".into()),
            ("PYTHONUTF8", "1".into()),
            ("PYTHONIOENCODING", "utf-8".into()),
            ("PYTHONUNBUFFERED", "1".into()),
        ],
    )
}

pub fn python(runtime: &RuntimeLayout, args: &[&str], env: &Env) -> tokio::process::Command {
    process::command(&runtime.python(), args, &runtime.backend_dir(), env)
}

pub fn migrate_command(runtime: &RuntimeLayout, env: &Env) -> tokio::process::Command {
    python(runtime, &["-m", "alembic", "upgrade", "head"], env)
}

pub fn seed_command(runtime: &RuntimeLayout, env: &Env) -> tokio::process::Command {
    python(runtime, &["scripts/seed_admin.py"], env)
}

/// The backend's logging setup re-attaches uvicorn's access logger, so
/// request lines (including the event stream's `?token=`, Backlog O1) still
/// arrive; the log book redacts them before anything is stored or shown.
pub fn serve_command(
    runtime: &RuntimeLayout,
    env: &Env,
    bind: Bind,
    port: u16,
) -> tokio::process::Command {
    let port = port.to_string();
    python(
        runtime,
        &[
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            bind.host(),
            "--port",
            &port,
            "--workers",
            "1",
            "--no-access-log",
            "--no-server-header",
        ],
        env,
    )
}

/// What the local agent may use on this computer: the workspace folders
/// (ADR-046), terminal commands in them (ADR-049), and the owner's own
/// Claude Code, for the one Lycosa user named here (ADR-032).
pub struct AgentWorkspace<'a> {
    pub folders: &'a [String],
    pub commands: bool,
    pub claude_owner: Option<&'a str>,
}

/// The local agent: a Lycosa node on this computer (ADR-009/011). It talks
/// to the local API over loopback; in network-controller mode it also
/// listens on the LAN so the controller can be reached the same way remote
/// nodes are.
pub fn agent_command(
    runtime: &RuntimeLayout,
    data: &DataLayout,
    controller_port: u16,
    agent_port: u16,
    api_key: &str,
    node_name: &str,
    workspace: AgentWorkspace<'_>,
) -> tokio::process::Command {
    let mut extra: Vec<(&str, String)> = Vec::new();
    if !workspace.folders.is_empty() {
        // a JSON list, as the agent's settings parse it (ADR-046)
        extra.push((
            "LYCOSA_WORKSPACE_ROOTS",
            serde_json::to_string(workspace.folders).unwrap_or_default(),
        ));
        if workspace.commands {
            // terminal commands (ADR-049): only with workspace folders
            extra.push(("LYCOSA_AGENT_COMMANDS", "true".into()));
        }
    }
    if let Some(owner) = workspace.claude_owner {
        extra.push(("LYCOSA_CLAUDE_SUBSCRIPTION", "true".into()));
        extra.push(("LYCOSA_CLAUDE_SUBSCRIPTION_OWNER", owner.to_string()));
    }
    let env = process::with(
        &process::with(
            &process::base_env(),
            &[
                (
                    "LYCOSA_CONTROLLER_URL",
                    format!("http://127.0.0.1:{controller_port}"),
                ),
                ("LYCOSA_API_KEY", api_key.to_string()),
                ("LYCOSA_NODE_NAME", node_name.to_string()),
                ("LYCOSA_EXEC_HOST", "127.0.0.1".into()),
                ("LYCOSA_EXEC_PORT", agent_port.to_string()),
                (
                    "LYCOSA_ADVERTISE_URL",
                    format!("http://127.0.0.1:{agent_port}"),
                ),
                ("LYCOSA_DISCOVERY_ENABLED", "false".into()),
                ("LYCOSA_AUTO_PULL_MODEL", "false".into()),
                // never the settings a person saved for their own `lycosa-agent`
                ("LYCOSA_SETTINGS_FILE", "none".into()),
                ("PYTHONPATH", runtime.agent_dir().to_string_lossy().into()),
                ("PYTHONNOUSERSITE", "1".into()),
                ("PYTHONDONTWRITEBYTECODE", "1".into()),
                ("PYTHONUTF8", "1".into()),
                ("PYTHONUNBUFFERED", "1".into()),
            ],
        ),
        &extra,
    );
    let dir = data.root.join("agent");
    let _ = std::fs::create_dir_all(&dir);
    process::command(
        &runtime.python(),
        &["-m", "lycosa_agent.main", "run"],
        &dir,
        &env,
    )
}

/// Turn web search on for the local agent (ADR-071): the agent starts its own
/// small server for it.
pub fn with_web_search(cmd: &mut tokio::process::Command, web: Option<&WebSearch>) {
    if let Some(web) = web {
        cmd.env("LYCOSA_WEB_SEARCH", &web.engines);
        if let Some(url) = &web.searxng_url {
            cmd.env("LYCOSA_SEARXNG_URL", url);
        }
    }
}

/// Give the local agent a browser (ADR-075).
pub fn with_browser(cmd: &mut tokio::process::Command, browser: Option<&Browser>) {
    if let Some(browser) = browser {
        cmd.env("LYCOSA_BROWSER", "true");
        cmd.env("LYCOSA_BROWSER_SITES", &browser.sites);
        cmd.env("LYCOSA_BROWSER_APP", &browser.app);
        cmd.env(
            "LYCOSA_BROWSER_VISIBLE",
            if browser.visible { "true" } else { "false" },
        );
        with_this_program(cmd); // it brings the window of that browser to the front in a talk
    }
}

/// Where this program is, which the agent starts as a helper (pc/mod.rs).
fn with_this_program(cmd: &mut tokio::process::Command) -> bool {
    std::env::current_exe().is_ok_and(|own| {
        cmd.env("LYCOSA_COMPUTER_PROGRAM", own);
        true
    })
}

/// Let the local agent use this computer for the voice assistant (ADR-096).
pub fn with_computer_control(cmd: &mut tokio::process::Command, on: bool) {
    if on && with_this_program(cmd) {
        cmd.env("LYCOSA_COMPUTER_CONTROL", "true");
    }
}

pub fn node_name() -> String {
    let host = std::env::var("COMPUTERNAME")
        .or_else(|_| std::env::var("HOSTNAME"))
        .ok()
        .filter(|h| !h.trim().is_empty())
        .unwrap_or_else(|| "this-computer".into());
    host.trim().to_lowercase()
}

pub fn exists(path: &Path) -> bool {
    path.is_file()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn env_of(cmd: &tokio::process::Command) -> Vec<(String, String)> {
        cmd.as_std()
            .get_envs()
            .filter_map(|(k, v)| {
                Some((
                    k.to_string_lossy().into_owned(),
                    v?.to_string_lossy().into_owned(),
                ))
            })
            .collect()
    }

    #[test]
    fn terminal_commands_reach_the_agent_only_when_enabled_with_folders() {
        let dir = tempfile::tempdir().unwrap();
        let runtime = RuntimeLayout::new(dir.path().join("runtime"));
        let data = DataLayout::new(dir.path().join("data"));
        let folders = vec!["C:/Users/me/lab".to_string()];
        let has = |cmd: &tokio::process::Command| {
            env_of(cmd)
                .iter()
                .any(|(k, v)| k == "LYCOSA_AGENT_COMMANDS" && v == "true")
        };
        let on = agent_command(
            &runtime,
            &data,
            1,
            2,
            "k",
            "pc",
            AgentWorkspace {
                folders: &folders,
                commands: true,
                claude_owner: None,
            },
        );
        assert!(has(&on));
        let off = agent_command(
            &runtime,
            &data,
            1,
            2,
            "k",
            "pc",
            AgentWorkspace {
                folders: &folders,
                commands: false,
                claude_owner: None,
            },
        );
        assert!(!has(&off));
        let no_folders = agent_command(
            &runtime,
            &data,
            1,
            2,
            "k",
            "pc",
            AgentWorkspace {
                folders: &[],
                commands: true,
                claude_owner: None,
            },
        );
        assert!(
            !has(&no_folders),
            "commands need an allowed workspace folder"
        );
    }
    #[test]
    fn the_agent_gets_this_program_only_when_the_user_allowed_it() {
        let given = |on: bool| {
            let mut cmd = tokio::process::Command::new("agent");
            with_computer_control(&mut cmd, on);
            cmd.as_std()
                .get_envs()
                .filter_map(|(k, v)| {
                    Some((
                        k.to_string_lossy().into_owned(),
                        v?.to_string_lossy().into_owned(),
                    ))
                })
                .collect::<Vec<_>>()
        };
        assert!(given(false).is_empty());
        let on = given(true);
        let own = std::env::current_exe().unwrap();
        assert!(on.contains(&("LYCOSA_COMPUTER_CONTROL".into(), "true".into())));
        assert!(on.contains(&(
            "LYCOSA_COMPUTER_PROGRAM".into(),
            own.to_string_lossy().into_owned()
        )));
    }

    #[test]
    fn the_browser_reaches_the_agent_only_when_it_is_on() {
        let given = |browser: Option<Browser>| {
            let mut cmd = tokio::process::Command::new("x");
            with_browser(&mut cmd, browser.as_ref());
            env_of(&cmd)
        };
        assert!(given(None).is_empty());
        let on = given(Some(Browser {
            sites: "github.com".into(),
            visible: false,
            app: "brave".into(),
        }));
        for (key, value) in [
            ("LYCOSA_BROWSER", "true"),
            ("LYCOSA_BROWSER_SITES", "github.com"),
            ("LYCOSA_BROWSER_VISIBLE", "false"),
            ("LYCOSA_BROWSER_APP", "brave"),
        ] {
            assert!(on.contains(&(key.to_string(), value.to_string())), "{key}");
        }
        // for the window of the browser alone: it is no leave to use the computer
        let has = |name: &str| on.iter().any(|(key, _)| key == name);
        assert!(has("LYCOSA_COMPUTER_PROGRAM") && !has("LYCOSA_COMPUTER_CONTROL"));
    }

    #[test]
    fn web_search_reaches_the_agent_only_when_it_is_on() {
        let web = |on: Option<WebSearch>| {
            let mut cmd = tokio::process::Command::new("agent");
            with_web_search(&mut cmd, on.as_ref());
            env_of(&cmd)
        };
        assert!(web(None).is_empty());
        let pair = |k: &str, v: &str| (k.to_string(), v.to_string());
        let public = WebSearch {
            engines: "exa,parallel".into(),
            searxng_url: None,
        };
        assert_eq!(
            web(Some(public)),
            [pair("LYCOSA_WEB_SEARCH", "exa,parallel")]
        );
        let own = WebSearch {
            engines: "searxng".into(),
            searxng_url: Some("http://127.0.0.1:8888".into()),
        };
        let env = web(Some(own));
        assert!(env.contains(&pair("LYCOSA_WEB_SEARCH", "searxng")));
        assert!(env.contains(&pair("LYCOSA_SEARXNG_URL", "http://127.0.0.1:8888")));
    }

    #[test]
    fn the_agent_offers_claude_only_for_the_named_user() {
        let dir = tempfile::tempdir().unwrap();
        let runtime = RuntimeLayout::new(dir.path().join("runtime"));
        let data = DataLayout::new(dir.path().join("data"));
        let claude = |owner: Option<&str>| {
            let cmd = agent_command(
                &runtime,
                &data,
                1,
                2,
                "k",
                "pc",
                AgentWorkspace {
                    folders: &[],
                    commands: false,
                    claude_owner: owner,
                },
            );
            let mut env = env_of(&cmd);
            env.retain(|(k, _)| k.starts_with("LYCOSA_CLAUDE"));
            env.sort();
            env
        };
        assert_eq!(
            claude(Some("me@example.com")),
            [
                ("LYCOSA_CLAUDE_SUBSCRIPTION".to_string(), "true".to_string()),
                (
                    "LYCOSA_CLAUDE_SUBSCRIPTION_OWNER".to_string(),
                    "me@example.com".to_string()
                ),
            ]
        );
        assert!(claude(None).is_empty());
    }
}
