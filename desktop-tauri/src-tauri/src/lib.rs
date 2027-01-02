//! Lycosa desktop (ADR-037): a Tauri shell around the React UI, plus the
//! Rust side that talks to controllers and supervises the standalone local
//! services.

pub mod appearance;
pub mod commands;
pub mod controller;
pub mod discovery;
pub mod edge;
pub mod error;
pub mod firewall;
pub mod links;
pub mod netinfo;
pub mod oauth;
pub mod pc;
pub mod smoke;
pub mod supervisor;
pub mod updates;
pub mod voice;
pub mod window;

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;

use tauri::{Emitter, Manager, RunEvent};

use commands::AppState;
use controller::events::EventsHub;
use controller::http::http_client;
use controller::profiles::{KeyringTokens, ProfileStore};
use controller::renew::Renewals;
use oauth::Receivers;
use supervisor::{Phase, Supervisor};
use updates::Updates;

/// A development override for the bundled runtime (debug builds only), so
/// `tauri dev` can use a runtime staged anywhere.
fn runtime_override() -> Option<std::path::PathBuf> {
    if cfg!(debug_assertions) {
        std::env::var_os("LYCOSA_RUNTIME_DIR").map(Into::into)
    } else {
        None
    }
}

pub fn run() {
    // a helper of the local node that opens no window (pc/mod.rs)
    if std::env::args().nth(1).as_deref() == Some("--pc") {
        std::process::exit(pc::run_cli());
    }
    // WebKitGTK's DMA-BUF renderer draws a blank window where no usable GPU
    // path exists (virtual machines, some NVIDIA drivers, Xvfb). Turn it off
    // unless the user chose otherwise; set before any thread starts.
    #[cfg(target_os = "linux")]
    if std::env::var_os("WEBKIT_DISABLE_DMABUF_RENDERER").is_none() {
        std::env::set_var("WEBKIT_DISABLE_DMABUF_RENDERER", "1");
    }
    // reqwest and tokio-tungstenite share one TLS crypto provider
    let _ = rustls::crypto::ring::default_provider().install_default();
    let context = tauri::generate_context!();
    let version = context.package_info().version.to_string();
    let key = updates::key(context.config());

    let args: Vec<String> = std::env::args().collect();
    if args.iter().any(|a| a == "--smoke-test") {
        let runtime = runtime_override().or_else(|| {
            tauri::utils::platform::resource_dir(context.package_info(), &tauri::Env::default())
                .ok()
                .map(|dir| dir.join("runtime"))
        });
        std::process::exit(smoke::run_cli(&args, runtime, &version));
    }

    let exiting = Arc::new(AtomicBool::new(false));
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        .setup(move |app| {
            let paths = app.path();
            let runtime = match runtime_override() {
                Some(dir) => dir,
                None => paths.resource_dir()?.join("runtime"),
            };
            // kept short: Qdrant's files nest deep and Windows caps paths at 260
            let data = paths.app_local_data_dir()?;
            let config = paths.app_config_dir()?;
            let supervisor = Supervisor::new(runtime, data, &version);
            let profiles = ProfileStore::load(
                config.join("profiles.json"),
                Box::<KeyringTokens>::default(),
            );

            // the webview follows the supervisor; the local profile follows
            // the port the local API got
            let mut status = supervisor.subscribe();
            let handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let mut last_url = None;
                while status.changed().await.is_ok() {
                    let snapshot = status.borrow_and_update().clone();
                    if snapshot.api_url.is_some() && snapshot.api_url != last_url {
                        last_url = snapshot.api_url.clone();
                        let state = handle.state::<AppState>();
                        let has_local = state
                            .profiles
                            .views()
                            .0
                            .iter()
                            .any(|p| p.kind == controller::profiles::ProfileKind::Local);
                        if has_local {
                            let _ = state
                                .profiles
                                .upsert_local(last_url.as_deref().unwrap_or_default());
                        }
                    }
                    let _ = handle.emit(commands::STANDALONE_CHANNEL, snapshot);
                }
            });

            if supervisor.available() && supervisor.config().enabled {
                let starter = supervisor.clone();
                tauri::async_runtime::spawn(async move {
                    let _ = starter.start().await;
                });
            }

            let updates = Updates::new(
                paths.app_cache_dir()?.join("update"),
                !updates::changes_itself(tauri::utils::platform::bundle_type(), &key),
            );
            let mut update = updates.subscribe();
            let handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                while update.changed().await.is_ok() {
                    let snapshot = update.borrow_and_update().clone();
                    let _ = handle.emit(updates::CHANNEL, snapshot);
                }
            });

            app.manage(voice::Voice::default());
            app.manage(AppState {
                updates,
                profiles,
                http: http_client(),
                events: EventsHub::default(),
                oauth: Receivers::default(),
                supervisor,
                renewals: Renewals::default(),
            });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            appearance::set_window_theme,
            window::window_action,
            window::window_frame,
            window::notify_waiting,
            commands::app_info,
            commands::session_state,
            commands::session_restore,
            commands::session_add_profile,
            commands::session_login,
            commands::session_logout,
            commands::session_switch,
            commands::session_remove_profile,
            commands::api_request,
            commands::knowledge_upload,
            commands::events_start,
            commands::events_stop,
            commands::lan_scan,
            commands::lan_ipv4,
            commands::firewall_allowed,
            commands::firewall_allow,
            commands::oauth_loopback_start,
            commands::oauth_loopback_wait,
            commands::oauth_loopback_cancel,
            commands::open_sign_in_page,
            commands::open_official_link,
            commands::open_provider_page,
            commands::open_lycosa_page,
            commands::standalone_set_workspace_folders,
            commands::standalone_set_agent_commands,
            commands::standalone_set_claude_owner,
            commands::standalone_set_web_search,
            commands::standalone_set_browser,
            commands::pick_folder,
            commands::save_picture,
            commands::save_diagram,
            commands::standalone_status,
            commands::standalone_enable,
            commands::standalone_disable,
            commands::standalone_start,
            commands::standalone_stop,
            commands::standalone_restart,
            commands::standalone_logs,
            commands::standalone_set_network,
            commands::standalone_set_local_node,
            commands::standalone_sign_in,
            commands::standalone_open_data_dir,
            commands::standalone_backup_now,
            commands::update_status,
            commands::update_look,
            commands::update_get,
            commands::update_stop,
            commands::update_work,
            commands::update_install,
            commands::standalone_set_computer_control,
            voice::voice_start,
            voice::voice_stop,
            voice::voice_hush,
            voice::voice_answer,
            voice::voice_clicked,
            voice::voice_devices,
            voice::voice_try,
            voice::voice_shortcut,
            voice::voice_wake,
            voice::voice_lead,
        ])
        .build(context)
        .expect("failed to build the Lycosa desktop app");

    app.run(move |handle, event| match event {
        // closing the app stops the local services first: the API, Qdrant,
        // then PostgreSQL with a clean shutdown checkpoint
        RunEvent::ExitRequested { api, .. } => {
            handle.state::<voice::Voice>().stop();
            let supervisor = handle.state::<AppState>().supervisor.clone();
            if matches!(supervisor.status().phase, Phase::Off | Phase::Unavailable) {
                return;
            }
            api.prevent_exit();
            if !exiting.swap(true, Ordering::SeqCst) {
                let handle = handle.clone();
                tauri::async_runtime::spawn(async move {
                    let _ = tokio::time::timeout(Duration::from_secs(90), supervisor.stop()).await;
                    handle.exit(0);
                });
            }
        }
        RunEvent::Exit => {
            let supervisor = handle.state::<AppState>().supervisor.clone();
            if !matches!(supervisor.status().phase, Phase::Off | Phase::Unavailable) {
                tauri::async_runtime::block_on(async {
                    let _ = tokio::time::timeout(Duration::from_secs(60), supervisor.stop()).await;
                });
            }
        }
        RunEvent::WindowEvent { event, .. } if edge::may_change(&event) => edge::cover(handle),
        _ => {}
    });
}

#[cfg(test)]
mod acl_tests {
    //! Every command the webview can invoke must also be declared in build.rs
    //! (which generates its permission) and allowed in the capability file;
    //! otherwise Tauri refuses it at runtime with "not allowed by ACL"
    //! (found live, Sprint 17 Phase D: open_provider_page).

    const LIB: &str = include_str!("lib.rs");
    const BUILD: &str = include_str!("../build.rs");
    const CAPS: &str = include_str!("../capabilities/main.json");

    fn handler_commands() -> Vec<String> {
        let start = LIB.find("generate_handler![").expect("generate_handler") + 18;
        let end = start + LIB[start..].find(']').expect("end of handler list");
        LIB[start..end]
            .split(',')
            .filter_map(|item| item.trim().rsplit("::").next().map(str::to_owned))
            .filter(|name| !name.is_empty())
            .collect()
    }

    #[test]
    fn every_invoked_command_has_a_permission_and_is_allowed() {
        let commands = handler_commands();
        assert!(commands.len() > 20, "parsed {commands:?}");
        for name in commands {
            assert!(
                BUILD.contains(&format!("\"{name}\"")),
                "{name} is missing from build.rs"
            );
            let permission = format!("\"allow-{}\"", name.replace('_', "-"));
            assert!(
                CAPS.contains(&permission),
                "{permission} is missing from capabilities/main.json"
            );
        }
    }
}
