//! The standalone-mode supervisor (ADR-037): runs PostgreSQL, Qdrant, the
//! Lycosa API and optionally a local agent from the bundled runtime, in
//! dependency order, watches them, restarts a crashed one a bounded number
//! of times, and shuts everything down cleanly. It has no Tauri dependency,
//! so the integration tests and the `--smoke-test` mode drive it directly.

pub mod config;
pub mod logs;
pub mod paths;
pub mod ports;
pub mod postgres;
pub mod process;
pub mod services;

use std::collections::HashMap;
use std::fs::File;
use std::net::Ipv4Addr;
use std::path::PathBuf;
use std::sync::{Arc, Mutex as StdMutex};
use std::time::{Duration, Instant};

use serde::Serialize;
use tokio::sync::{watch, Mutex};
use tokio::task::JoinHandle;

use config::{Browser, Secrets, StandaloneConfig, WebSearch};
use logs::{LogBook, LogLine};
use paths::{DataLayout, RuntimeInfo, RuntimeLayout};
use postgres::Postgres;
use process::ServiceProcess;
use services::{BackendEnv, Bind};

const RESTART_LIMIT: usize = 3;
const RESTART_WINDOW: Duration = Duration::from_secs(600);
const KEEP_BACKUPS: usize = 5;

/// Ends of the agent that starting it again can't help (ADR-056; the codes
/// are in `lycosa_agent/netcheck.py`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum FinalEnd {
    /// Someone deleted this computer in Lycosa. Starting the agent again
    /// would bring it straight back.
    Removed,
    /// The controller refuses its node key.
    KeyRefused,
}

impl FinalEnd {
    fn of(name: ServiceName, code: Option<i32>) -> Option<Self> {
        match (name, code) {
            (ServiceName::Agent, Some(40)) => Some(Self::Removed),
            (ServiceName::Agent, Some(20)) => Some(Self::KeyRefused),
            _ => None,
        }
    }

    fn reason(self) -> &'static str {
        match self {
            Self::Removed => {
                "This computer was removed from Lycosa, so its node stopped. \
                 Turn the local node on again to add it back."
            }
            Self::KeyRefused => {
                "This computer's node key was revoked, so its node stopped. \
                 Turn the local node on again to add it back with a new key."
            }
        }
    }
}

#[derive(Debug, Clone, Copy, Serialize, PartialEq, Eq, Hash)]
#[serde(rename_all = "snake_case")]
pub enum ServiceName {
    Postgres,
    Qdrant,
    Backend,
    Agent,
}

impl ServiceName {
    pub const ALL: [ServiceName; 4] = [Self::Postgres, Self::Qdrant, Self::Backend, Self::Agent];

    pub fn key(self) -> &'static str {
        match self {
            Self::Postgres => "postgres",
            Self::Qdrant => "qdrant",
            Self::Backend => "backend",
            Self::Agent => "agent",
        }
    }

    pub fn label(self) -> &'static str {
        match self {
            Self::Postgres => "PostgreSQL",
            Self::Qdrant => "Qdrant",
            Self::Backend => "Lycosa API",
            Self::Agent => "Local node",
        }
    }
}

#[derive(Debug, Clone, Copy, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum ServiceState {
    Stopped,
    Starting,
    Running,
    Restarting,
    Failed,
}

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct ServiceStatus {
    pub name: ServiceName,
    pub label: &'static str,
    pub state: ServiceState,
    pub pid: Option<u32>,
    pub port: Option<u16>,
    pub restarts: u32,
    pub detail: Option<String>,
}

#[derive(Debug, Clone, Copy, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Phase {
    /// No runtime bundled (a development build): remote mode only.
    Unavailable,
    Off,
    Starting,
    Running,
    Stopping,
    Error,
}

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct Status {
    pub phase: Phase,
    /// What startup is doing right now.
    pub stage: Option<String>,
    /// How far the start is, in percent: the part of its stages that is behind it.
    pub progress: Option<u8>,
    /// Why the last start failed or what went wrong while running.
    pub message: Option<String>,
    pub services: Vec<ServiceStatus>,
    /// Loopback URL of the local API, for this app's own profile.
    pub api_url: Option<String>,
    /// Port other machines use in network-controller mode.
    pub lan_port: u16,
    pub enabled: bool,
    pub expose_on_lan: bool,
    pub local_node: bool,
    /// What the local node is called among the nodes.
    pub local_node_name: String,
    pub workspace_folders: Vec<String>,
    pub agent_commands: bool,
    /// Who the local node runs this computer's Claude Code for, if anyone.
    pub claude_owner: Option<String>,
    /// Web search on this computer; None is off.
    pub web_search: Option<WebSearch>,
    pub browser: Option<Browser>,
    pub computer_control: bool,
    pub data_dir: String,
    pub runtime: Option<RuntimeInfo>,
    pub admin_email: String,
}

/// The stages of a start, in their order. One can be left out: the backup
/// before an upgrade, the local node.
const STAGES: [&str; 10] = [
    "Preparing the data folder",
    "Cleaning up after the previous session",
    "Preparing the database",
    "Starting PostgreSQL",
    "Starting Qdrant",
    "Backing up the database before upgrading",
    "Applying database migrations",
    "Preparing the admin account",
    "Starting the Lycosa API",
    "Starting the local node",
];

/// How many ports PostgreSQL may be refused before the start gives up.
const PORT_TRIES: usize = 5;

#[derive(Debug, Default, Clone, Copy)]
struct RunPorts {
    postgres: u16,
    qdrant_http: u16,
    qdrant_grpc: u16,
    api: u16,
    agent: u16,
}

#[derive(Default)]
struct Live {
    secrets: Option<Secrets>,
    ports: RunPorts,
    bind: Option<Bind>,
    procs: HashMap<ServiceName, ServiceProcess>,
    restarts: HashMap<ServiceName, Vec<Instant>>,
    postgres_up: bool,
}

struct Inner {
    runtime: RuntimeLayout,
    data: DataLayout,
    app_version: String,
    runtime_info: Result<RuntimeInfo, String>,
    logs: Arc<LogBook>,
    ops: Mutex<()>,
    live: Mutex<Live>,
    status: watch::Sender<Status>,
    lock: StdMutex<Option<File>>,
    monitor: StdMutex<Option<JoinHandle<()>>>,
}

#[derive(Clone)]
pub struct Supervisor {
    inner: Arc<Inner>,
}

impl Supervisor {
    pub fn new(runtime_root: PathBuf, data_root: PathBuf, app_version: &str) -> Self {
        let runtime = RuntimeLayout::new(runtime_root);
        let data = DataLayout::new(data_root);
        let runtime_info = runtime.check();
        let config = StandaloneConfig::load(&data.config_file());
        let logs = Arc::new(LogBook::new(data.logs(), Vec::new()));
        let status = Status {
            phase: if runtime_info.is_ok() {
                Phase::Off
            } else {
                Phase::Unavailable
            },
            stage: None,
            progress: None,
            message: runtime_info.as_ref().err().cloned(),
            services: ServiceName::ALL
                .iter()
                .map(|&name| ServiceStatus {
                    name,
                    label: name.label(),
                    state: ServiceState::Stopped,
                    pid: None,
                    port: None,
                    restarts: 0,
                    detail: None,
                })
                .collect(),
            api_url: None,
            lan_port: config.lan_port,
            enabled: config.enabled,
            expose_on_lan: config.expose_on_lan,
            local_node: config.local_node,
            local_node_name: services::node_name(),
            workspace_folders: config.workspace_folders.clone(),
            agent_commands: config.agent_commands,
            claude_owner: config.claude_owner.clone(),
            web_search: config.web_search.clone(),
            browser: config.browser.clone(),
            computer_control: config.computer_control,
            data_dir: data.root.to_string_lossy().into_owned(),
            runtime: runtime_info.as_ref().ok().cloned(),
            admin_email: config::ADMIN_EMAIL.to_string(),
        };
        let (status, _) = watch::channel(status);
        Self {
            inner: Arc::new(Inner {
                runtime,
                data,
                app_version: app_version.to_string(),
                runtime_info,
                logs,
                ops: Mutex::new(()),
                live: Mutex::new(Live::default()),
                status,
                lock: StdMutex::new(None),
                monitor: StdMutex::new(None),
            }),
        }
    }

    pub fn status(&self) -> Status {
        self.inner.status.borrow().clone()
    }

    pub fn subscribe(&self) -> watch::Receiver<Status> {
        self.inner.status.subscribe()
    }

    pub fn available(&self) -> bool {
        self.inner.runtime_info.is_ok()
    }

    pub fn config(&self) -> StandaloneConfig {
        StandaloneConfig::load(&self.inner.data.config_file())
    }

    /// The Python that runs the controller, for its firewall rule.
    pub fn python(&self) -> PathBuf {
        self.inner.runtime.python()
    }

    pub fn data_dir(&self) -> PathBuf {
        self.inner.data.root.clone()
    }

    pub fn logs(&self, service: &str, limit: usize) -> Vec<LogLine> {
        self.inner.logs.tail(service, limit.min(2000))
    }

    /// The generated admin account, for this app's one-click sign-in. Never
    /// sent to the webview.
    pub async fn admin_credentials(&self) -> Option<(String, String)> {
        let live = self.inner.live.lock().await;
        live.secrets
            .clone()
            .or_else(|| Secrets::load(&self.inner.data.secrets_file()))
            .map(|s| (s.admin_email, s.admin_password))
    }

    /// Looks as if the controller had started there.
    #[cfg(test)]
    pub fn answers_at(&self, api_url: &str) {
        self.update(|s| s.api_url = Some(api_url.to_string()));
    }

    fn update(&self, change: impl FnOnce(&mut Status)) {
        self.inner.status.send_modify(change);
    }

    fn set_stage(&self, stage: &str) {
        self.inner.logs.append("supervisor", stage);
        let at = STAGES.iter().position(|s| *s == stage);
        self.update(|s| {
            s.stage = Some(stage.to_string());
            s.progress = at.map(|i| (i * 100 / STAGES.len()) as u8);
        });
    }

    fn set_service(
        &self,
        name: ServiceName,
        state: ServiceState,
        pid: Option<u32>,
        port: Option<u16>,
        detail: Option<String>,
    ) {
        self.update(|s| {
            if let Some(svc) = s.services.iter_mut().find(|svc| svc.name == name) {
                svc.state = state;
                svc.pid = pid;
                if port.is_some() || state == ServiceState::Stopped {
                    svc.port = port;
                }
                svc.detail = detail;
            }
        });
    }

    fn sync_config_flags(&self, config: &StandaloneConfig) {
        self.update(|s| {
            s.enabled = config.enabled;
            s.expose_on_lan = config.expose_on_lan;
            s.lan_port = config.lan_port;
            s.local_node = config.local_node;
            s.workspace_folders = config.workspace_folders.clone();
            s.agent_commands = config.agent_commands;
            s.claude_owner = config.claude_owner.clone();
            s.web_search = config.web_search.clone();
            s.browser = config.browser.clone();
            s.computer_control = config.computer_control;
        });
    }

    pub fn set_enabled(&self, enabled: bool) -> Result<(), String> {
        let mut config = self.config();
        config.enabled = enabled;
        config
            .save(&self.inner.data.config_file())
            .map_err(|e| format!("cannot save settings: {e}"))?;
        self.sync_config_flags(&config);
        Ok(())
    }

    /// Network-controller mode on or off; a running controller restarts so
    /// the API rebinds.
    pub async fn set_network(&self, expose_on_lan: bool, lan_port: u16) -> Result<Status, String> {
        if lan_port < 1024 {
            return Err("choose a port from 1024 to 65535".into());
        }
        std::fs::create_dir_all(&self.inner.data.root).map_err(|e| e.to_string())?;
        let mut config = self.config();
        config.expose_on_lan = expose_on_lan;
        config.lan_port = lan_port;
        config
            .save(&self.inner.data.config_file())
            .map_err(|e| format!("cannot save settings: {e}"))?;
        self.sync_config_flags(&config);
        if matches!(self.status().phase, Phase::Running | Phase::Error) {
            self.restart().await
        } else {
            Ok(self.status())
        }
    }

    pub async fn set_local_node(&self, enabled: bool) -> Result<Status, String> {
        std::fs::create_dir_all(&self.inner.data.root).map_err(|e| e.to_string())?;
        let mut config = self.config();
        config.local_node = enabled;
        config
            .save(&self.inner.data.config_file())
            .map_err(|e| format!("cannot save settings: {e}"))?;
        self.sync_config_flags(&config);
        if self.status().phase == Phase::Running {
            let _guard = self.inner.ops.lock().await;
            if enabled {
                self.start_agent().await?;
            } else {
                self.stop_service(ServiceName::Agent).await;
            }
        }
        Ok(self.status())
    }

    /// Folders the local node's agent may work in (ADR-046). Each must be an
    /// existing absolute folder, not a drive root, the home folder itself or
    /// this app's data. A running local node restarts to pick them up.
    pub async fn set_workspace_folders(&self, folders: Vec<String>) -> Result<Status, String> {
        let folders = validate_workspace_folders(&folders, &self.inner.data.root)?;
        std::fs::create_dir_all(&self.inner.data.root).map_err(|e| e.to_string())?;
        let mut config = self.config();
        config.workspace_folders = folders;
        config
            .save(&self.inner.data.config_file())
            .map_err(|e| format!("cannot save settings: {e}"))?;
        self.sync_config_flags(&config);
        if self.status().phase == Phase::Running && config.local_node {
            let _guard = self.inner.ops.lock().await;
            self.stop_service(ServiceName::Agent).await;
            self.start_agent().await?;
        }
        Ok(self.status())
    }

    /// Let the local node's agent run terminal commands (ADR-049). A running
    /// local node restarts to pick the change up.
    pub async fn set_agent_commands(&self, enabled: bool) -> Result<Status, String> {
        std::fs::create_dir_all(&self.inner.data.root).map_err(|e| e.to_string())?;
        let mut config = self.config();
        config.agent_commands = enabled;
        config
            .save(&self.inner.data.config_file())
            .map_err(|e| format!("cannot save settings: {e}"))?;
        self.sync_config_flags(&config);
        if self.status().phase == Phase::Running && config.local_node {
            let _guard = self.inner.ops.lock().await;
            self.stop_service(ServiceName::Agent).await;
            self.start_agent().await?;
        }
        Ok(self.status())
    }

    /// Let the local node run this computer's own Claude Code for one Lycosa
    /// user (ADR-032), or for nobody. Turning it on also turns the local node
    /// on, because the node is what runs it; a running one restarts to pick
    /// the change up.
    pub async fn set_claude_owner(&self, owner: Option<String>) -> Result<Status, String> {
        let owner = owner.map(|o| validate_owner(&o)).transpose()?;
        std::fs::create_dir_all(&self.inner.data.root).map_err(|e| e.to_string())?;
        let mut config = self.config();
        config.local_node = config.local_node || owner.is_some();
        config.claude_owner = owner;
        config
            .save(&self.inner.data.config_file())
            .map_err(|e| format!("cannot save settings: {e}"))?;
        self.sync_config_flags(&config);
        if self.status().phase == Phase::Running && config.local_node {
            let _guard = self.inner.ops.lock().await;
            self.stop_service(ServiceName::Agent).await;
            self.start_agent().await?;
        }
        Ok(self.status())
    }

    /// Let agents and bots search the web from this computer (ADR-071), or not.
    /// Turning it on also turns the local node on, which does the searching; a
    /// running one restarts to pick the change up.
    pub async fn set_web_search(&self, web: Option<WebSearch>) -> Result<Status, String> {
        let web = web.map(validate_web_search).transpose()?;
        std::fs::create_dir_all(&self.inner.data.root).map_err(|e| e.to_string())?;
        let mut config = self.config();
        config.local_node = config.local_node || web.is_some();
        config.web_search = web;
        config
            .save(&self.inner.data.config_file())
            .map_err(|e| format!("cannot save settings: {e}"))?;
        self.sync_config_flags(&config);
        if self.status().phase == Phase::Running && config.local_node {
            let _guard = self.inner.ops.lock().await;
            self.stop_service(ServiceName::Agent).await;
            self.start_agent().await?;
        }
        Ok(self.status())
    }

    /// Let agents use a browser on this computer (ADR-075), or not. Like web search:
    /// it needs the local node, which restarts to pick the change up.
    pub async fn set_browser(&self, browser: Option<Browser>) -> Result<Status, String> {
        let browser = browser.map(validate_browser).transpose()?;
        std::fs::create_dir_all(&self.inner.data.root).map_err(|e| e.to_string())?;
        let mut config = self.config();
        config.local_node = config.local_node || browser.is_some();
        config.browser = browser;
        config
            .save(&self.inner.data.config_file())
            .map_err(|e| format!("cannot save settings: {e}"))?;
        self.sync_config_flags(&config);
        if self.status().phase == Phase::Running && config.local_node {
            let _guard = self.inner.ops.lock().await;
            self.stop_service(ServiceName::Agent).await;
            self.start_agent().await?;
        }
        Ok(self.status())
    }

    /// Let the voice assistant use this computer's programs, sound and screen (ADR-096), or
    /// not. It needs the local node too, which restarts.
    pub async fn set_computer_control(&self, on: bool) -> Result<Status, String> {
        std::fs::create_dir_all(&self.inner.data.root).map_err(|e| e.to_string())?;
        let mut config = self.config();
        config.local_node = config.local_node || on;
        config.computer_control = on;
        config
            .save(&self.inner.data.config_file())
            .map_err(|e| format!("cannot save settings: {e}"))?;
        self.sync_config_flags(&config);
        if self.status().phase == Phase::Running && config.local_node {
            let _guard = self.inner.ops.lock().await;
            self.stop_service(ServiceName::Agent).await;
            self.start_agent().await?;
        }
        Ok(self.status())
    }

    /// Start every service in dependency order. On failure, whatever had
    /// started is stopped again and the reason is in the status.
    pub async fn start(&self) -> Result<Status, String> {
        let _guard = self.inner.ops.lock().await;
        if matches!(self.status().phase, Phase::Running | Phase::Starting) {
            return Ok(self.status());
        }
        let info = self.inner.runtime_info.clone()?;
        self.update(|s| {
            s.phase = Phase::Starting;
            s.progress = Some(0);
            s.message = None;
            for svc in &mut s.services {
                svc.restarts = 0;
                svc.detail = None;
            }
        });
        match self.start_all(&info).await {
            Ok(()) => {
                self.update(|s| {
                    s.phase = Phase::Running;
                    s.stage = None;
                    s.progress = None;
                });
                self.spawn_monitor();
                Ok(self.status())
            }
            Err(message) => {
                self.inner
                    .logs
                    .append("supervisor", &format!("start failed: {message}"));
                // without the lock another instance owns these services and
                // their pid file: touch nothing
                if self.inner.lock.lock().unwrap().is_some() {
                    self.stop_all().await;
                    self.release_lock();
                }
                self.update(|s| {
                    s.phase = Phase::Error;
                    s.stage = None;
                    s.progress = None;
                    s.message = Some(message.clone());
                });
                Err(message)
            }
        }
    }

    fn acquire_lock(&self) -> Result<(), String> {
        let mut slot = self.inner.lock.lock().unwrap();
        if slot.is_some() {
            return Ok(());
        }
        let file = File::options()
            .create(true)
            .truncate(false)
            .write(true)
            .open(self.inner.data.lock_file())
            .map_err(|e| format!("cannot open the supervisor lock: {e}"))?;
        file.try_lock().map_err(|_| {
            "another Lycosa app is already running the local controller from this data folder"
                .to_string()
        })?;
        *slot = Some(file);
        Ok(())
    }

    fn release_lock(&self) {
        if let Some(file) = self.inner.lock.lock().unwrap().take() {
            let _ = file.unlock();
        }
    }

    async fn start_all(&self, info: &RuntimeInfo) -> Result<(), String> {
        let inner = &self.inner;
        let data = &inner.data;
        self.set_stage("Preparing the data folder");
        data.create_dirs()
            .map_err(|e| format!("cannot create {}: {e}", data.root.display()))?;
        paths::shell_safe(&data.root)?;
        if let Some(warning) = paths::long_path_warning(data) {
            inner.logs.append("supervisor", &warning);
        }
        self.acquire_lock()?;

        let secrets = Secrets::load_or_create(&data.secrets_file())?;
        inner.logs.set_secrets(secrets.values());
        let mut config = self.config();
        self.sync_config_flags(&config);
        let postgres = Postgres::new(
            inner.runtime.clone(),
            data.clone(),
            secrets.postgres_password.clone(),
            inner.logs.clone(),
        );

        self.set_stage("Cleaning up after the previous session");
        self.kill_leftovers();
        postgres.stop_leftover().await;

        let mut ports = self.choose_ports(&config)?;
        let bind = if config.expose_on_lan {
            Bind::AllInterfaces
        } else {
            Bind::Loopback
        };
        {
            let mut live = inner.live.lock().await;
            live.secrets = Some(secrets.clone());
            live.ports = ports;
            live.bind = Some(bind);
            live.restarts.clear();
        }

        self.set_stage("Preparing the database");
        self.set_service(
            ServiceName::Postgres,
            ServiceState::Starting,
            None,
            Some(ports.postgres),
            None,
        );
        let major = info
            .postgres_major()
            .ok_or("the bundled runtime reports no PostgreSQL version")?;
        let fresh = postgres.ensure_cluster(major).await?;
        if fresh {
            // making the database took a while: the ports may be taken by now
            ports = self.choose_ports(&config)?;
            inner.live.lock().await.ports = ports;
        }
        self.set_stage("Starting PostgreSQL");
        ports = self.start_postgres(&postgres, ports).await?;
        inner.live.lock().await.postgres_up = true;
        postgres
            .wait_ready(ports.postgres, Duration::from_secs(90))
            .await?;
        postgres.ensure_database(ports.postgres).await?;
        self.set_service(
            ServiceName::Postgres,
            ServiceState::Running,
            None,
            Some(ports.postgres),
            None,
        );

        self.set_stage("Starting Qdrant");
        self.spawn_qdrant(&secrets, ports).await?;

        let upgrading = config.last_app_version.as_deref() != Some(inner.app_version.as_str());
        if !fresh && upgrading && postgres.has_schema(ports.postgres).await {
            self.set_stage("Backing up the database before upgrading");
            let from = config
                .last_app_version
                .clone()
                .unwrap_or_else(|| "unknown".into());
            self.backup_with(
                &postgres,
                ports.postgres,
                &format!("before-{}-from-{from}", inner.app_version),
            )
            .await
            .map_err(|e| format!("the pre-upgrade backup failed, so nothing was migrated: {e}"))?;
        }

        let env = services::backend_env(
            &inner.runtime,
            data,
            &secrets,
            &BackendEnv {
                postgres_port: ports.postgres,
                qdrant_http_port: ports.qdrant_http,
            },
        );
        self.set_stage("Applying database migrations");
        self.set_service(
            ServiceName::Backend,
            ServiceState::Starting,
            None,
            Some(ports.api),
            None,
        );
        let migrated = process::run(
            services::migrate_command(&inner.runtime, &env),
            "backend",
            &inner.logs,
            Duration::from_secs(900),
        )
        .await
        .map_err(|e| format!("migrations could not run: {e}"))?;
        if !migrated.success {
            return Err("database migrations failed; see the backend log".into());
        }
        self.set_stage("Preparing the admin account");
        let seeded = process::run(
            services::seed_command(&inner.runtime, &env),
            "backend",
            &inner.logs,
            Duration::from_secs(300),
        )
        .await
        .map_err(|e| format!("the admin seed could not run: {e}"))?;
        if !seeded.success {
            return Err("creating the admin account failed; see the backend log".into());
        }

        self.set_stage("Starting the Lycosa API");
        self.spawn_backend(&env, bind, ports).await?;
        let api_url = format!("http://127.0.0.1:{}", ports.api);
        self.update(|s| s.api_url = Some(api_url.clone()));

        config.ports.postgres = Some(ports.postgres);
        config.ports.qdrant_http = Some(ports.qdrant_http);
        config.ports.qdrant_grpc = Some(ports.qdrant_grpc);
        if !config.expose_on_lan {
            config.ports.api = Some(ports.api);
        }
        config.last_app_version = Some(inner.app_version.clone());
        config
            .save(&data.config_file())
            .map_err(|e| format!("cannot save settings: {e}"))?;
        self.write_pids().await;

        if config.local_node {
            self.set_stage("Starting the local node");
            if let Err(e) = self.start_agent().await {
                // the controller itself is fine; the node shows as failed
                inner
                    .logs
                    .append("supervisor", &format!("local node failed: {e}"));
            }
        }
        Ok(())
    }

    /// Start PostgreSQL, on another port when the system refuses the chosen one:
    /// a program can take a port right after it was found free, and Windows can
    /// refuse one that looks free. Returns the ports that are really used.
    async fn start_postgres(
        &self,
        postgres: &Postgres,
        mut ports: RunPorts,
    ) -> Result<RunPorts, String> {
        let mut taken = vec![ports.qdrant_http, ports.qdrant_grpc, ports.api, ports.agent];
        for _ in 0..PORT_TRIES {
            match postgres.start(ports.postgres).await {
                Err(e) if postgres::port_was_refused(&e) => {
                    self.inner.logs.append(
                        "supervisor",
                        &format!("PostgreSQL could not have port {}: {e}", ports.postgres),
                    );
                    taken.push(ports.postgres);
                    ports.postgres = ports::pick(None, &taken)
                        .map_err(|e| format!("no free local port: {e}"))?;
                    self.inner.live.lock().await.ports = ports;
                    self.set_service(
                        ServiceName::Postgres,
                        ServiceState::Starting,
                        None,
                        Some(ports.postgres),
                        None,
                    );
                }
                other => return other.map(|()| ports),
            }
        }
        Err(format!(
            "This computer refused {PORT_TRIES} ports for Lycosa's database. A security \
             program can do that: allow {} in it, then start again. The supervisor log \
             has the details.",
            self.inner.runtime.postgres_bin("postgres").display()
        ))
    }

    fn choose_ports(&self, config: &StandaloneConfig) -> Result<RunPorts, String> {
        let pick = |preferred: Option<u16>, taken: &[u16]| {
            ports::pick(preferred, taken).map_err(|e| format!("no free local port: {e}"))
        };
        let pg = pick(config.ports.postgres, &[])?;
        let qh = pick(config.ports.qdrant_http, &[pg])?;
        let qg = pick(config.ports.qdrant_grpc, &[pg, qh])?;
        let api = if config.expose_on_lan {
            let port = config.lan_port;
            if [pg, qh, qg].contains(&port) || !ports::is_free(Ipv4Addr::UNSPECIFIED, port) {
                return Err(format!(
                    "port {port} is already in use on this computer, so the network \
                     controller cannot listen on it. Stop the program using it (for \
                     example a Docker controller) or choose another port."
                ));
            }
            port
        } else {
            pick(config.ports.api, &[pg, qh, qg])?
        };
        let agent = pick(config.ports.agent, &[pg, qh, qg, api])?;
        Ok(RunPorts {
            postgres: pg,
            qdrant_http: qh,
            qdrant_grpc: qg,
            api,
            agent,
        })
    }

    async fn spawn_qdrant(&self, secrets: &Secrets, ports: RunPorts) -> Result<(), String> {
        let inner = &self.inner;
        self.set_service(
            ServiceName::Qdrant,
            ServiceState::Starting,
            None,
            Some(ports.qdrant_http),
            None,
        );
        let cmd = services::qdrant_command(
            &inner.runtime,
            &inner.data,
            secrets,
            ports.qdrant_http,
            ports.qdrant_grpc,
        );
        let proc = process::spawn_service(cmd, "qdrant", &inner.logs)
            .map_err(|e| format!("Qdrant could not start: {e}"))?;
        let pid = proc.pid;
        inner
            .live
            .lock()
            .await
            .procs
            .insert(ServiceName::Qdrant, proc);
        self.await_ready(
            ServiceName::Qdrant,
            &format!("http://127.0.0.1:{}/readyz", ports.qdrant_http),
            Duration::from_secs(90),
        )
        .await
        .map_err(|e| format!("Qdrant did not become ready: {e}"))?;
        self.set_service(
            ServiceName::Qdrant,
            ServiceState::Running,
            Some(pid),
            Some(ports.qdrant_http),
            None,
        );
        Ok(())
    }

    async fn spawn_backend(
        &self,
        env: &process::Env,
        bind: Bind,
        ports: RunPorts,
    ) -> Result<(), String> {
        let inner = &self.inner;
        let cmd = services::serve_command(&inner.runtime, env, bind, ports.api);
        let proc = process::spawn_service(cmd, "backend", &inner.logs)
            .map_err(|e| format!("the Lycosa API could not start: {e}"))?;
        let pid = proc.pid;
        inner
            .live
            .lock()
            .await
            .procs
            .insert(ServiceName::Backend, proc);
        self.await_ready(
            ServiceName::Backend,
            &format!("http://127.0.0.1:{}/healthz", ports.api),
            Duration::from_secs(180),
        )
        .await
        .map_err(|e| format!("the Lycosa API did not become healthy: {e}"))?;
        self.set_service(
            ServiceName::Backend,
            ServiceState::Running,
            Some(pid),
            Some(ports.api),
            None,
        );
        Ok(())
    }

    /// Poll a service's HTTP probe until it answers 2xx. A service that
    /// exits meanwhile fails at once, with its exit status and last log
    /// lines: `try_wait` sees the real exit, where a pid check would still
    /// find the unreaped (zombie) process alive on Unix.
    async fn await_ready(
        &self,
        name: ServiceName,
        url: &str,
        timeout: Duration,
    ) -> Result<(), String> {
        let client = reqwest::Client::builder()
            .timeout(Duration::from_secs(5))
            .no_proxy()
            .build()
            .map_err(|e| e.to_string())?;
        let deadline = tokio::time::Instant::now() + timeout;
        loop {
            if let Ok(response) = client.get(url).send().await {
                if response.status().is_success() {
                    return Ok(());
                }
            }
            let exited = {
                let mut live = self.inner.live.lock().await;
                live.procs
                    .get_mut(&name)
                    .and_then(|p| p.child.try_wait().ok().flatten())
            };
            if let Some(status) = exited {
                // let the output pump drain the last lines first
                tokio::time::sleep(Duration::from_millis(300)).await;
                let tail: Vec<String> = self
                    .inner
                    .logs
                    .tail(name.key(), 6)
                    .into_iter()
                    .map(|l| l.line)
                    .collect();
                return Err(if tail.is_empty() {
                    format!("it exited during startup ({status})")
                } else {
                    format!("it exited during startup ({status}): {}", tail.join(" | "))
                });
            }
            if tokio::time::Instant::now() >= deadline {
                return Err(format!(
                    "no healthy answer from {url} within {}s",
                    timeout.as_secs()
                ));
            }
            tokio::time::sleep(Duration::from_millis(400)).await;
        }
    }

    /// Mint (once) a node key through the local API, then run the agent.
    async fn start_agent(&self) -> Result<(), String> {
        let inner = &self.inner;
        if inner
            .live
            .lock()
            .await
            .procs
            .contains_key(&ServiceName::Agent)
        {
            return Ok(());
        }
        let (ports, mut secrets) = {
            let live = inner.live.lock().await;
            (
                live.ports,
                live.secrets
                    .clone()
                    .ok_or("the controller is not running")?,
            )
        };
        self.set_service(
            ServiceName::Agent,
            ServiceState::Starting,
            None,
            Some(ports.agent),
            None,
        );
        let key = match secrets.node_api_key.clone() {
            Some(key) => key,
            None => {
                let key = mint_node_key(ports.api, &secrets).await.inspect_err(|e| {
                    self.set_service(
                        ServiceName::Agent,
                        ServiceState::Failed,
                        None,
                        None,
                        Some(e.clone()),
                    );
                })?;
                secrets.node_api_key = Some(key.clone());
                secrets
                    .save(&inner.data.secrets_file())
                    .map_err(|e| format!("cannot save the node key: {e}"))?;
                inner.logs.set_secrets(secrets.values());
                inner.live.lock().await.secrets = Some(secrets.clone());
                key
            }
        };
        let config = self.config();
        let mut cmd = services::agent_command(
            &inner.runtime,
            &inner.data,
            ports.api,
            ports.agent,
            &key,
            &services::node_name(),
            services::AgentWorkspace {
                folders: &config.workspace_folders,
                commands: config.agent_commands,
                claude_owner: config.claude_owner.as_deref(),
            },
        );
        services::with_web_search(&mut cmd, config.web_search.as_ref());
        services::with_browser(&mut cmd, config.browser.as_ref());
        services::with_computer_control(&mut cmd, config.computer_control);
        let proc = process::spawn_service(cmd, "agent", &inner.logs)
            .map_err(|e| format!("the local node could not start: {e}"))?;
        let pid = proc.pid;
        inner
            .live
            .lock()
            .await
            .procs
            .insert(ServiceName::Agent, proc);
        let ready = self
            .await_ready(
                ServiceName::Agent,
                &format!("http://127.0.0.1:{}/healthz", ports.agent),
                Duration::from_secs(60),
            )
            .await;
        match ready {
            Ok(()) => {
                self.set_service(
                    ServiceName::Agent,
                    ServiceState::Running,
                    Some(pid),
                    Some(ports.agent),
                    None,
                );
                self.write_pids().await;
                Ok(())
            }
            Err(e) => {
                let code = {
                    let mut live = self.inner.live.lock().await;
                    live.procs
                        .get_mut(&ServiceName::Agent)
                        .and_then(|p| p.child.try_wait().ok().flatten())
                        .and_then(|status| status.code())
                };
                self.stop_service(ServiceName::Agent).await;
                if let Some(end) = FinalEnd::of(ServiceName::Agent, code) {
                    self.retire_agent(end).await;
                    return Ok(());
                }
                let message = format!("the local node did not start: {e}");
                self.set_service(
                    ServiceName::Agent,
                    ServiceState::Failed,
                    None,
                    None,
                    Some(message.clone()),
                );
                Err(message)
            }
        }
    }

    /// The agent ended for good: switch the local node off, so that neither
    /// the monitor nor the next start of the app brings it back, and keep the
    /// reason in the status. The caller holds `ops`.
    async fn retire_agent(&self, end: FinalEnd) {
        let inner = &self.inner;
        inner.logs.append("supervisor", end.reason());
        let mut config = self.config();
        config.local_node = false;
        if let Err(e) = config.save(&inner.data.config_file()) {
            inner
                .logs
                .append("supervisor", &format!("cannot save settings: {e}"));
        }
        self.sync_config_flags(&config);
        if end == FinalEnd::KeyRefused {
            // the next start must mint a new key instead of trying this one
            let mut live = inner.live.lock().await;
            if let Some(secrets) = live.secrets.as_mut() {
                secrets.node_api_key = None;
                if let Err(e) = secrets.save(&inner.data.secrets_file()) {
                    inner.logs.append(
                        "supervisor",
                        &format!("cannot remove the old node key: {e}"),
                    );
                }
            }
        }
        self.set_service(
            ServiceName::Agent,
            ServiceState::Stopped,
            None,
            None,
            Some(end.reason().into()),
        );
        self.write_pids().await;
    }

    async fn stop_service(&self, name: ServiceName) {
        let proc = self.inner.live.lock().await.procs.remove(&name);
        if let Some(mut proc) = proc {
            let grace = if name == ServiceName::Backend { 10 } else { 5 };
            process::terminate(&mut proc, Duration::from_secs(grace)).await;
        }
        self.set_service(name, ServiceState::Stopped, None, None, None);
    }

    async fn stop_all(&self) {
        for name in [
            ServiceName::Agent,
            ServiceName::Backend,
            ServiceName::Qdrant,
        ] {
            self.stop_service(name).await;
        }
        let (postgres_up, secrets) = {
            let live = self.inner.live.lock().await;
            (live.postgres_up, live.secrets.clone())
        };
        if postgres_up {
            if let Some(secrets) = secrets {
                Postgres::new(
                    self.inner.runtime.clone(),
                    self.inner.data.clone(),
                    secrets.postgres_password,
                    self.inner.logs.clone(),
                )
                .stop()
                .await;
            }
            self.inner.live.lock().await.postgres_up = false;
        }
        self.set_service(
            ServiceName::Postgres,
            ServiceState::Stopped,
            None,
            None,
            None,
        );
        let _ = std::fs::remove_file(self.inner.data.pids_file());
        self.update(|s| s.api_url = None);
    }

    /// Stop everything (agent, API, Qdrant, then PostgreSQL).
    pub async fn stop(&self) {
        if let Some(handle) = self.inner.monitor.lock().unwrap().take() {
            handle.abort();
        }
        let _guard = self.inner.ops.lock().await;
        if matches!(self.status().phase, Phase::Off | Phase::Unavailable) {
            return;
        }
        self.update(|s| {
            s.phase = Phase::Stopping;
            s.stage = Some("Stopping the local services".into());
        });
        self.stop_all().await;
        self.release_lock();
        self.inner.logs.append("supervisor", "all services stopped");
        self.update(|s| {
            s.phase = Phase::Off;
            s.stage = None;
            s.progress = None;
            s.message = None;
        });
    }

    pub async fn restart(&self) -> Result<Status, String> {
        self.stop().await;
        self.start().await
    }

    async fn write_pids(&self) {
        let live = self.inner.live.lock().await;
        let pids: HashMap<&str, u32> = live
            .procs
            .iter()
            .map(|(name, p)| (name.key(), p.pid))
            .collect();
        if let Ok(bytes) = serde_json::to_vec(&pids) {
            let _ = config::write_atomic(&self.inner.data.pids_file(), &bytes, true);
        }
    }

    /// Processes from a run that ended without a clean stop (an app crash on
    /// macOS, where children cannot be tied to the app's lifetime).
    fn kill_leftovers(&self) {
        let Ok(text) = std::fs::read_to_string(self.inner.data.pids_file()) else {
            return;
        };
        let Ok(pids) = serde_json::from_str::<HashMap<String, u32>>(&text) else {
            return;
        };
        for (name, pid) in pids {
            let exe = if name == "qdrant" {
                self.inner.runtime.qdrant()
            } else {
                self.inner.runtime.python()
            };
            process::kill_stale(pid, &exe);
        }
        let _ = std::fs::remove_file(self.inner.data.pids_file());
    }

    /// A `pg_dump` into the backups folder; the newest five are kept.
    pub async fn backup_now(&self) -> Result<PathBuf, String> {
        let _guard = self.inner.ops.lock().await;
        if self.status().phase != Phase::Running {
            return Err("start the local controller first".into());
        }
        let (port, secrets) = {
            let live = self.inner.live.lock().await;
            (
                live.ports.postgres,
                live.secrets.clone().ok_or("not running")?,
            )
        };
        let postgres = Postgres::new(
            self.inner.runtime.clone(),
            self.inner.data.clone(),
            secrets.postgres_password,
            self.inner.logs.clone(),
        );
        self.backup_with(&postgres, port, "manual").await
    }

    async fn backup_with(
        &self,
        postgres: &Postgres,
        port: u16,
        label: &str,
    ) -> Result<PathBuf, String> {
        let dir = self.inner.data.backups();
        std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
        let stamp = chrono::Local::now().format("%Y%m%d-%H%M%S");
        let dest = dir.join(format!("lycosa-{stamp}-{label}.dump"));
        postgres.backup(port, &dest).await?;
        prune_backups(&dir, KEEP_BACKUPS);
        self.inner.logs.append(
            "supervisor",
            &format!("database backed up to {}", dest.display()),
        );
        Ok(dest)
    }

    fn spawn_monitor(&self) {
        let this = self.clone();
        let handle = tokio::spawn(async move {
            let mut tick: u64 = 0;
            loop {
                tokio::time::sleep(Duration::from_secs(2)).await;
                tick += 1;
                if this.status().phase != Phase::Running {
                    continue;
                }
                this.check_processes().await;
                if tick.is_multiple_of(3) {
                    this.check_postgres().await;
                }
            }
        });
        if let Some(old) = self.inner.monitor.lock().unwrap().replace(handle) {
            old.abort();
        }
    }

    async fn check_processes(&self) {
        let exited: Vec<(ServiceName, Option<i32>, String)> = {
            let mut live = self.inner.live.lock().await;
            let mut out = Vec::new();
            for (name, proc) in live.procs.iter_mut() {
                if let Ok(Some(status)) = proc.child.try_wait() {
                    out.push((
                        *name,
                        status.code(),
                        format!("exited unexpectedly ({status})"),
                    ));
                }
            }
            for (name, _, _) in &out {
                live.procs.remove(name);
            }
            out
        };
        for (name, code, why) in exited {
            if let Some(end) = FinalEnd::of(name, code) {
                let _guard = self.inner.ops.lock().await;
                // unless the user already started it again meanwhile
                let started = self.inner.live.lock().await.procs.contains_key(&name);
                if !started && self.status().phase == Phase::Running {
                    self.retire_agent(end).await;
                }
                continue;
            }
            self.inner
                .logs
                .append("supervisor", &format!("{} {why}", name.label()));
            self.recover(name, why).await;
        }
    }

    async fn check_postgres(&self) {
        let (port, secrets) = {
            let live = self.inner.live.lock().await;
            (live.ports.postgres, live.secrets.clone())
        };
        let Some(secrets) = secrets else { return };
        let postgres = Postgres::new(
            self.inner.runtime.clone(),
            self.inner.data.clone(),
            secrets.postgres_password,
            self.inner.logs.clone(),
        );
        if postgres.accepts_tcp(port).await {
            return;
        }
        tokio::time::sleep(Duration::from_secs(2)).await;
        if postgres.accepts_tcp(port).await {
            return;
        }
        self.inner
            .logs
            .append("supervisor", "PostgreSQL stopped answering");
        self.recover(ServiceName::Postgres, "stopped answering".into())
            .await;
    }

    /// Restart a crashed service unless it already crashed RESTART_LIMIT
    /// times within RESTART_WINDOW; then it is marked failed and the reason
    /// shown.
    async fn recover(&self, name: ServiceName, why: String) {
        let _guard = self.inner.ops.lock().await;
        if self.status().phase != Phase::Running {
            return;
        }
        let allowed = {
            let mut live = self.inner.live.lock().await;
            let history = live.restarts.entry(name).or_default();
            history.retain(|t| t.elapsed() < RESTART_WINDOW);
            history.push(Instant::now());
            history.len() <= RESTART_LIMIT
        };
        let attempts = self
            .inner
            .live
            .lock()
            .await
            .restarts
            .get(&name)
            .map_or(0, |h| h.len());
        self.update(|s| {
            if let Some(svc) = s.services.iter_mut().find(|svc| svc.name == name) {
                svc.restarts += 1;
            }
        });
        if !allowed {
            let message = format!(
                "{} keeps stopping ({why}); it was restarted {RESTART_LIMIT} times in 10 minutes. \
                 See its log, then press Restart.",
                name.label()
            );
            self.set_service(name, ServiceState::Failed, None, None, Some(why));
            self.update(|s| {
                s.phase = Phase::Error;
                s.message = Some(message);
            });
            return;
        }
        self.set_service(name, ServiceState::Restarting, None, None, Some(why));
        tokio::time::sleep(Duration::from_secs(attempts as u64)).await;
        let result = self.restart_service(name).await;
        if let Err(e) = result {
            self.inner.logs.append(
                "supervisor",
                &format!("restarting {} failed: {e}", name.label()),
            );
            self.set_service(name, ServiceState::Failed, None, None, Some(e.clone()));
            self.update(|s| {
                s.phase = Phase::Error;
                s.message = Some(format!("{} could not be restarted: {e}", name.label()));
            });
        }
        self.write_pids().await;
    }

    async fn restart_service(&self, name: ServiceName) -> Result<(), String> {
        let (ports, secrets, bind) = {
            let live = self.inner.live.lock().await;
            (
                live.ports,
                live.secrets.clone().ok_or("not running")?,
                live.bind.unwrap_or(Bind::Loopback),
            )
        };
        let env = services::backend_env(
            &self.inner.runtime,
            &self.inner.data,
            &secrets,
            &BackendEnv {
                postgres_port: ports.postgres,
                qdrant_http_port: ports.qdrant_http,
            },
        );
        match name {
            ServiceName::Qdrant => self.spawn_qdrant(&secrets, ports).await,
            ServiceName::Backend => self.spawn_backend(&env, bind, ports).await,
            ServiceName::Agent => self.start_agent().await,
            ServiceName::Postgres => {
                // the API's connection pool would hold dead connections
                self.stop_service(ServiceName::Backend).await;
                let postgres = Postgres::new(
                    self.inner.runtime.clone(),
                    self.inner.data.clone(),
                    secrets.postgres_password.clone(),
                    self.inner.logs.clone(),
                );
                postgres.stop_leftover().await;
                postgres.start(ports.postgres).await?;
                postgres
                    .wait_ready(ports.postgres, Duration::from_secs(90))
                    .await?;
                self.set_service(
                    ServiceName::Postgres,
                    ServiceState::Running,
                    None,
                    Some(ports.postgres),
                    None,
                );
                self.spawn_backend(&env, bind, ports).await
            }
        }
    }
}

async fn mint_node_key(api_port: u16, secrets: &Secrets) -> Result<String, String> {
    let client = reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(30))
        .build()
        .map_err(|e| e.to_string())?;
    let base = format!("http://127.0.0.1:{api_port}/api/v1");
    let login: serde_json::Value = client
        .post(format!("{base}/auth/login"))
        .json(
            &serde_json::json!({"email": secrets.admin_email, "password": secrets.admin_password}),
        )
        .send()
        .await
        .map_err(|e| e.to_string())?
        .error_for_status()
        .map_err(|_| "the local admin account could not sign in to mint a node key".to_string())?
        .json()
        .await
        .map_err(|e| e.to_string())?;
    let token = login["access_token"].as_str().ok_or("no access token")?;
    let minted: serde_json::Value = client
        .post(format!("{base}/admin/api-keys"))
        .bearer_auth(token)
        .json(&serde_json::json!({"name": format!("local node ({})", services::node_name()), "role": "node"}))
        .send()
        .await
        .map_err(|e| e.to_string())?
        .error_for_status()
        .map_err(|e| format!("minting the node key failed: {e}"))?
        .json()
        .await
        .map_err(|e| e.to_string())?;
    let _ = client
        .post(format!("{base}/auth/logout"))
        .bearer_auth(token)
        .send()
        .await;
    minted["api_key"]
        .as_str()
        .map(str::to_string)
        .ok_or_else(|| "the controller returned no node key".into())
}

fn prune_backups(dir: &std::path::Path, keep: usize) {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return;
    };
    let mut dumps: Vec<PathBuf> = entries
        .filter_map(|e| e.ok().map(|e| e.path()))
        .filter(|p| p.extension().is_some_and(|x| x == "dump"))
        .collect();
    // names start with a sortable timestamp
    dumps.sort();
    let excess = dumps.len().saturating_sub(keep);
    for old in dumps.into_iter().take(excess) {
        let _ = std::fs::remove_file(old);
    }
}

/// At most 10 existing, absolute folders; refuses drive roots, the home
/// folder itself and anything inside or containing the app's data folder.
pub fn validate_workspace_folders(
    folders: &[String],
    data_root: &std::path::Path,
) -> Result<Vec<String>, String> {
    if folders.len() > 10 {
        return Err("at most 10 workspace folders".into());
    }
    let data = std::fs::canonicalize(data_root).unwrap_or_else(|_| data_root.to_path_buf());
    let home = dirs_home();
    let mut out: Vec<String> = Vec::new();
    for folder in folders {
        let path = std::path::Path::new(folder);
        if !path.is_absolute() {
            return Err(format!("{folder} is not an absolute path"));
        }
        let real = std::fs::canonicalize(path).map_err(|_| format!("{folder} does not exist"))?;
        if !real.is_dir() {
            return Err(format!("{folder} is not a folder"));
        }
        if real.parent().is_none() {
            return Err(format!(
                "{folder} is a whole drive; choose a folder inside it"
            ));
        }
        if home.as_deref() == Some(real.as_path()) {
            return Err(
                "choose a folder inside your home folder, not the home folder itself".into(),
            );
        }
        if real.starts_with(&data) || data.starts_with(&real) {
            return Err(format!("{folder} contains Lycosa's own data"));
        }
        let text = real.to_string_lossy().into_owned();
        if !out.contains(&text) {
            out.push(text);
        }
    }
    Ok(out)
}

/// A Lycosa user's e-mail, as the controller sends it with each call.
fn validate_owner(owner: &str) -> Result<String, String> {
    let owner = owner.trim();
    let plausible = owner.len() <= 320
        && owner
            .split_once('@')
            .is_some_and(|(name, host)| !name.is_empty() && !host.is_empty())
        && !owner.chars().any(|c| c.is_whitespace() || c.is_control());
    if plausible {
        Ok(owner.to_string())
    } else {
        Err("sign in to Lycosa with an e-mail address first".into())
    }
}

/// The engines the agent knows (agent/lycosa_agent/web_search.py). A wrong value
/// would keep the local node from starting, so it is refused here.
fn validate_web_search(web: WebSearch) -> Result<WebSearch, String> {
    let engines: Vec<&str> = web.engines.split(',').map(str::trim).collect();
    if engines == ["searxng"] {
        let url = web.searxng_url.as_deref().unwrap_or_default().trim();
        let plain = url.len() <= 300 && !url.chars().any(|c| c.is_whitespace() || c.is_control());
        let host = url
            .strip_prefix("http://")
            .or_else(|| url.strip_prefix("https://"))
            .is_some_and(|rest| !rest.is_empty() && !rest.starts_with('/'));
        if !plain || !host {
            return Err("give the full address of your SearXNG, with http:// or https://".into());
        }
        return Ok(WebSearch {
            engines: "searxng".into(),
            searxng_url: Some(url.to_string()),
        });
    }
    let known = |e: &&str| matches!(*e, "exa" | "parallel");
    if engines.is_empty() || !engines.iter().all(known) {
        return Err("choose a search engine from the list".into());
    }
    Ok(WebSearch {
        engines: engines.join(","),
        searxng_url: None,
    })
}

/// The websites as the agent reads them (agent/lycosa_agent/browser.py, sites_of).
/// A wrong one would keep the local node from starting, so it is refused here.
fn validate_browser(browser: Browser) -> Result<Browser, String> {
    if !["", "edge", "chrome", "brave"].contains(&browser.app.as_str()) {
        return Err("Lycosa doesn't know this browser".into());
    }
    let mut sites: Vec<String> = Vec::new();
    for word in browser
        .sites
        .split(|c: char| c.is_whitespace() || c == ',')
        .filter(|w| !w.is_empty())
    {
        let lower = word.to_lowercase();
        let name = lower
            .strip_prefix("https://")
            .or_else(|| lower.strip_prefix("http://"))
            .unwrap_or(&lower)
            .trim_end_matches('/');
        let (host, port) = match name.split_once(':') {
            Some((host, port)) => (host, Some(port)),
            None => (name, None),
        };
        let labels: Vec<&str> = host.strip_prefix("*.").unwrap_or(host).split('.').collect();
        let label = |l: &&str| {
            !l.is_empty()
                && l.len() <= 63
                && l.chars()
                    .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
                && l.starts_with(|c: char| c.is_ascii_alphanumeric())
                && l.ends_with(|c: char| c.is_ascii_alphanumeric())
        };
        let last = labels.last().copied().unwrap_or_default();
        let good = labels.len() >= 2
            && labels.iter().all(label)
            && last.len() >= 2
            && last.starts_with(|c: char| c.is_ascii_alphabetic())
            && !last.contains('_')
            && port.is_none_or(|p| (1..=5).contains(&p.len()) && p.parse::<u16>().is_ok());
        if !good {
            let shown: String = word.chars().take(100).collect();
            return Err(format!(
                "{shown} is not the name of a website. Write it like example.com or *.example.com"
            ));
        }
        if !sites.iter().any(|s| s == name) {
            sites.push(name.to_string());
        }
    }
    if sites.len() > 200 {
        return Err("the list can have 200 websites at most".into());
    }
    Ok(Browser {
        sites: sites.join("\n"),
        visible: browser.visible,
        app: browser.app,
    })
}

fn dirs_home() -> Option<std::path::PathBuf> {
    std::env::var_os(if cfg!(windows) { "USERPROFILE" } else { "HOME" })
        .map(std::path::PathBuf::from)
        .and_then(|p| std::fs::canonicalize(p).ok())
}

#[cfg(test)]
mod tests {
    #[test]
    fn workspace_folders_are_validated() {
        let base = tempfile::tempdir().unwrap();
        let data = base.path().join("data");
        let lab = base.path().join("lab");
        std::fs::create_dir_all(&data).unwrap();
        std::fs::create_dir_all(&lab).unwrap();
        let lab_s = lab.to_string_lossy().into_owned();
        let ok = super::validate_workspace_folders(&[lab_s.clone(), lab_s.clone()], &data).unwrap();
        assert_eq!(ok.len(), 1); // duplicates collapse
        for bad in [
            "relative/dir".to_string(),
            base.path().join("missing").to_string_lossy().into_owned(),
            data.to_string_lossy().into_owned(),
            base.path().to_string_lossy().into_owned(), // contains the data folder
            if cfg!(windows) {
                "C:\\".into()
            } else {
                "/".into()
            },
        ] {
            assert!(
                super::validate_workspace_folders(std::slice::from_ref(&bad), &data).is_err(),
                "{bad}"
            );
        }
    }

    use super::*;

    #[test]
    fn every_stage_of_a_start_moves_the_bar() {
        let source = include_str!("mod.rs");
        let start = source.find("async fn start_all").unwrap();
        let named: Vec<&str> = source[start..]
            .split("self.set_stage(\"")
            .skip(1)
            .filter_map(|rest| rest.split('"').next())
            .take(STAGES.len())
            .collect();
        assert_eq!(named, STAGES);
    }

    /// A stand-in for `pg_ctl start` that fails `times` times with this line in
    /// its log, and writes down the port of each try.
    #[cfg(unix)]
    async fn start_with(times: usize, line: &str) -> (Result<RunPorts, String>, Vec<u16>) {
        use std::os::unix::fs::PermissionsExt;
        let rt = tempfile::tempdir().unwrap();
        let data = tempfile::tempdir().unwrap();
        let sup = Supervisor::new(rt.path().into(), data.path().into(), "0.5.0");
        sup.inner.data.create_dirs().unwrap();
        std::fs::create_dir_all(sup.inner.data.pgdata()).unwrap();
        let tool = sup.inner.runtime.postgres_bin("pg_ctl");
        std::fs::create_dir_all(tool.parent().unwrap()).unwrap();
        let tries = data.path().join("tries");
        let script = format!(
            "#!/bin/sh\n\
             sed -n 's/^port = //p' \"$3/lycosa.conf\" >> '{0}'\n\
             [ $(wc -l < '{0}') -gt {times} ] && exit 0\n\
             echo 'LOG:  could not bind IPv4 address \"127.0.0.1\": Permission denied' >> \"$5\"\n\
             echo 'FATAL:  {line}' >> \"$5\"\n\
             exit 1\n",
            tries.display()
        );
        std::fs::write(&tool, script).unwrap();
        std::fs::set_permissions(&tool, std::fs::Permissions::from_mode(0o755)).unwrap();
        let postgres = Postgres::new(
            sup.inner.runtime.clone(),
            sup.inner.data.clone(),
            "secret".into(),
            sup.inner.logs.clone(),
        );
        let ports = sup.choose_ports(&StandaloneConfig::default()).unwrap();
        let result = sup.start_postgres(&postgres, ports).await;
        let asked = std::fs::read_to_string(&tries).unwrap();
        (result, asked.lines().map(|p| p.parse().unwrap()).collect())
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn a_refused_port_is_replaced() {
        let refused = "could not create any TCP/IP sockets";
        let (result, asked) = start_with(2, refused).await;
        assert_eq!(result.unwrap().postgres, asked[2]);
        assert_eq!(asked.len(), 3);
        assert!(asked[0] != asked[1] && asked[1] != asked[2] && asked[0] != asked[2]);

        let (result, asked) = start_with(99, refused).await;
        let message = result.unwrap_err();
        assert!(message.contains("refused 5 ports") && message.contains("security program"));
        assert_eq!(asked.len(), PORT_TRIES);
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn another_failure_of_postgres_is_not_repeated() {
        let (result, asked) = start_with(99, "data directory has wrong ownership").await;
        assert!(result.unwrap_err().contains("wrong ownership"));
        assert_eq!(asked.len(), 1);

        // nor when an older refusal is still in the log
        assert!(!postgres::port_was_refused(
            "PostgreSQL did not start: FATAL:  could not create any TCP/IP sockets \
             | LOG:  database system is shut down | FATAL:  data directory has wrong ownership"
        ));
    }

    #[test]
    fn without_a_runtime_the_supervisor_is_unavailable() {
        let rt = tempfile::tempdir().unwrap();
        let data = tempfile::tempdir().unwrap();
        let sup = Supervisor::new(rt.path().into(), data.path().into(), "0.5.0");
        let status = sup.status();
        assert_eq!(status.phase, Phase::Unavailable);
        assert!(status.message.unwrap().contains("not bundled"));
        assert!(!sup.available());
    }

    #[test]
    fn old_backups_are_pruned_oldest_first() {
        let dir = tempfile::tempdir().unwrap();
        for i in 0..7 {
            std::fs::write(
                dir.path().join(format!("lycosa-2026010{i}-000000-x.dump")),
                b"x",
            )
            .unwrap();
        }
        std::fs::write(dir.path().join("notes.txt"), b"keep").unwrap();
        prune_backups(dir.path(), 5);
        let mut left: Vec<String> = std::fs::read_dir(dir.path())
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
            .collect();
        left.sort();
        assert_eq!(left.len(), 6);
        assert!(left.contains(&"notes.txt".to_string()));
        assert!(!left.contains(&"lycosa-20260100-000000-x.dump".to_string()));
        assert!(!left.contains(&"lycosa-20260101-000000-x.dump".to_string()));
    }

    /// A supervisor whose controller runs and whose agent just ended with
    /// `code`, with no runtime behind it: a restart can only fail.
    async fn agent_that_ended(
        rt: &tempfile::TempDir,
        data: &tempfile::TempDir,
        code: i32,
    ) -> Supervisor {
        let sup = Supervisor::new(rt.path().into(), data.path().into(), "0.7.0");
        StandaloneConfig {
            enabled: true,
            local_node: true,
            ..Default::default()
        }
        .save(&sup.inner.data.config_file())
        .unwrap();
        let mut secrets = Secrets::generate();
        secrets.node_api_key = Some("lyc_test".into());
        secrets.save(&sup.inner.data.secrets_file()).unwrap();

        let (shell, flag) = if cfg!(windows) {
            (std::env::var("COMSPEC").unwrap(), "/C")
        } else {
            ("/bin/sh".to_string(), "-c")
        };
        let exit = format!("exit {code}");
        let mut proc = process::spawn_service(
            process::command(
                std::path::Path::new(&shell),
                &[flag, &exit],
                data.path(),
                &process::base_env(),
            ),
            "agent",
            &sup.inner.logs,
        )
        .unwrap();
        proc.child.wait().await.unwrap();
        {
            let mut live = sup.inner.live.lock().await;
            live.secrets = Some(secrets);
            live.procs.insert(ServiceName::Agent, proc);
        }
        sup.update(|s| {
            s.phase = Phase::Running;
            s.message = None; // "not bundled": there is no runtime here
        });
        sup.sync_config_flags(&sup.config());
        sup
    }

    impl Supervisor {
        fn saved_node_key(&self) -> Option<String> {
            Secrets::load(&self.inner.data.secrets_file()).and_then(|s| s.node_api_key)
        }
    }

    fn agent_status(sup: &Supervisor) -> ServiceStatus {
        sup.status()
            .services
            .into_iter()
            .find(|s| s.name == ServiceName::Agent)
            .unwrap()
    }

    #[tokio::test]
    async fn a_removed_computer_is_not_started_again() {
        let (rt, data) = (tempfile::tempdir().unwrap(), tempfile::tempdir().unwrap());
        let sup = agent_that_ended(&rt, &data, 40).await;
        sup.check_processes().await;

        let agent = agent_status(&sup);
        assert_eq!(agent.restarts, 0, "it was started again: {agent:?}");
        assert_eq!(agent.state, ServiceState::Stopped);
        assert!(agent.detail.unwrap().contains("removed from Lycosa"));
        // the controller itself is fine
        assert_eq!(sup.status().phase, Phase::Running);
        assert!(sup.status().message.is_none());
        // and the next start of the app must not bring it back either
        assert!(!sup.status().local_node);
        assert!(!sup.config().local_node);
        // its key still works, so adding it back needs no new one
        assert!(sup.saved_node_key().is_some());
    }

    #[tokio::test]
    async fn a_revoked_key_is_dropped_and_not_tried_again() {
        let (rt, data) = (tempfile::tempdir().unwrap(), tempfile::tempdir().unwrap());
        let sup = agent_that_ended(&rt, &data, 20).await;
        sup.check_processes().await;

        let agent = agent_status(&sup);
        assert_eq!(agent.restarts, 0, "it was started again: {agent:?}");
        assert_eq!(agent.state, ServiceState::Stopped);
        assert!(agent.detail.unwrap().contains("revoked"));
        assert_eq!(sup.status().phase, Phase::Running);
        assert!(!sup.config().local_node);
        // switching the node on again must mint a new key, not reuse this one
        assert!(sup.saved_node_key().is_none());
        assert!(sup
            .inner
            .live
            .lock()
            .await
            .secrets
            .as_ref()
            .is_some_and(|s| s.node_api_key.is_none()));
    }

    #[tokio::test]
    async fn any_other_end_of_the_agent_is_still_recovered() {
        for code in [0, 1, 30, 50] {
            let (rt, data) = (tempfile::tempdir().unwrap(), tempfile::tempdir().unwrap());
            let sup = agent_that_ended(&rt, &data, code).await;
            sup.check_processes().await;
            assert_eq!(agent_status(&sup).restarts, 1, "exit code {code}");
            assert!(sup.config().local_node, "exit code {code}");
        }
    }

    /// The same end while the agent is being started: its key was revoked,
    /// or the computer was removed, while the app was closed.
    #[cfg(unix)]
    #[tokio::test]
    async fn an_agent_refused_while_starting_is_not_an_error_of_the_controller() {
        use std::os::unix::fs::PermissionsExt;
        let (rt, data) = (tempfile::tempdir().unwrap(), tempfile::tempdir().unwrap());
        // the first end is an ordinary crash, the restart is refused
        let sup = agent_that_ended(&rt, &data, 1).await;
        let python = sup.inner.runtime.python();
        std::fs::create_dir_all(python.parent().unwrap()).unwrap();
        std::fs::write(&python, "#!/bin/sh\nexit 20\n").unwrap();
        std::fs::set_permissions(&python, std::fs::Permissions::from_mode(0o755)).unwrap();
        sup.check_processes().await;

        let agent = agent_status(&sup);
        assert_eq!(agent.state, ServiceState::Stopped, "{agent:?}");
        assert!(agent.detail.unwrap().contains("revoked"));
        assert_eq!(sup.status().phase, Phase::Running);
        assert!(!sup.config().local_node);
        assert!(sup.saved_node_key().is_none());
    }

    #[tokio::test]
    async fn network_mode_settings_persist() {
        let rt = tempfile::tempdir().unwrap();
        let data = tempfile::tempdir().unwrap();
        let sup = Supervisor::new(rt.path().into(), data.path().into(), "0.5.0");
        assert!(sup.set_network(true, 80).await.is_err());
        let status = sup.set_network(true, 18123).await.unwrap();
        assert!(status.expose_on_lan);
        assert_eq!(status.lan_port, 18123);
        assert!(sup.config().expose_on_lan);
    }

    #[tokio::test]
    async fn claude_is_for_one_user_and_turns_the_local_node_on() {
        let rt = tempfile::tempdir().unwrap();
        let data = tempfile::tempdir().unwrap();
        let sup = Supervisor::new(rt.path().into(), data.path().into(), "0.5.0");
        assert_eq!(sup.status().claude_owner, None);
        for bad in [
            "",
            "  ",
            "nobody",
            "@x",
            "a b@x.com",
            "a@x.com\nLYCOSA_API_KEY=x",
        ] {
            assert!(
                sup.set_claude_owner(Some(bad.into())).await.is_err(),
                "{bad:?}"
            );
        }
        assert!(!sup.config().local_node);
        let on = sup
            .set_claude_owner(Some(" me@example.com ".into()))
            .await
            .unwrap();
        assert_eq!(on.claude_owner.as_deref(), Some("me@example.com"));
        assert!(on.local_node);
        assert_eq!(sup.config().claude_owner, on.claude_owner);
        let off = sup.set_claude_owner(None).await.unwrap();
        assert_eq!(off.claude_owner, None);
        assert!(off.local_node, "the node itself stays on");
    }

    #[tokio::test]
    async fn the_browser_takes_names_of_websites_and_turns_the_local_node_on() {
        let dir = tempfile::tempdir().unwrap();
        let sup = Supervisor::new(dir.path().join("rt"), dir.path().join("data"), "0.0.1");
        let with = |sites: &str| Browser {
            sites: sites.into(),
            visible: false,
            app: "brave".into(),
        };
        let mut unknown = with("");
        unknown.app = "C:\\evil.exe".into();
        assert!(sup.set_browser(Some(unknown)).await.is_err());
        for bad in [
            "*",
            "com",
            "10.0.0.1",
            "a b$.com",
            "example.com/a",
            "*.*.com",
            "x.com:99999",
        ] {
            assert!(sup.set_browser(Some(with(bad))).await.is_err(), "{bad}");
        }
        assert_eq!(sup.config().browser, None);
        let on = sup
            .set_browser(Some(with(
                "https://GitHub.com/, *.example.com github.com\nx.org:8443",
            )))
            .await
            .unwrap();
        assert_eq!(
            on.browser,
            Some(with("github.com\n*.example.com\nx.org:8443"))
        );
        assert!(on.local_node);
        assert_eq!(
            sup.set_browser(Some(with(""))).await.unwrap().browser,
            Some(with(""))
        );
        assert_eq!(sup.set_browser(None).await.unwrap().browser, None);
    }

    #[tokio::test]
    async fn web_search_takes_known_engines_and_turns_the_local_node_on() {
        let rt = tempfile::tempdir().unwrap();
        let data = tempfile::tempdir().unwrap();
        let sup = Supervisor::new(rt.path().into(), data.path().into(), "0.5.0");
        assert_eq!(sup.status().web_search, None);
        let web = |engines: &str, url: Option<&str>| WebSearch {
            engines: engines.into(),
            searxng_url: url.map(Into::into),
        };
        for bad in [
            web("", None),
            web("google", None),
            web("duckduckgo", None),
            web("exa\nLYCOSA_API_KEY=x", None),
            web("searxng,exa", Some("http://127.0.0.1:8888")),
            web("searxng", None),
            web("searxng", Some("ftp://x")),
            web("searxng", Some("http://")),
            web("searxng", Some("http://a b")),
        ] {
            assert!(
                sup.set_web_search(Some(bad.clone())).await.is_err(),
                "{bad:?}"
            );
        }
        assert!(!sup.config().local_node);
        let on = sup
            .set_web_search(Some(web(" exa, parallel ", Some("http://ignored"))))
            .await
            .unwrap();
        assert_eq!(on.web_search, Some(web("exa,parallel", None)));
        assert!(on.local_node);
        let own = web("searxng", Some("http://127.0.0.1:8888"));
        let on = sup.set_web_search(Some(own.clone())).await.unwrap();
        assert_eq!(on.web_search, Some(own));
        let off = sup.set_web_search(None).await.unwrap();
        assert_eq!((off.web_search, off.local_node), (None, true));
        assert_eq!(sup.config().web_search, None);
    }
}
