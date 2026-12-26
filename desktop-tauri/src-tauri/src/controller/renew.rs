//! A session at a controller lasts an hour. With this computer's own
//! controller, where one click signs in with the generated account and no
//! password is typed, the app does that click itself when the hour is over:
//! the user keeps his page and what he was typing. Everybody else gets the
//! sign-in page, as before.

use std::future::Future;

use super::profiles::{Profile, ProfileKind, ProfileStore};

/// One sign-in at a time: a page asks for many things at once, and all of
/// them are refused together.
#[derive(Default)]
pub struct Renewals(tokio::sync::Mutex<()>);

impl Renewals {
    /// The token to try again with after the controller refused `old`, or None
    /// when the user has to sign in. `own_url` is where this app's controller
    /// answers now, and `sign_in` gets a new token there.
    pub async fn after(
        &self,
        profiles: &ProfileStore,
        profile: &Profile,
        old: &str,
        own_url: Option<&str>,
        sign_in: impl Future<Output = Option<String>>,
    ) -> Option<String> {
        let _one = self.0.lock().await;
        // signed out meanwhile: stay signed out
        let held = profiles.token(&profile.id)?;
        if held != old {
            return Some(held); // another call was refused first and signed in
        }
        let own = profiles.get(&profile.id).is_some_and(|p| {
            p.kind == ProfileKind::Local && p.renews && Some(p.base_url.as_str()) == own_url
        });
        if !own || profile.base_url != own_url? {
            return None;
        }
        let fresh = sign_in.await?;
        if profiles.token(&profile.id).as_deref() != Some(old) {
            return None; // signed out, or in with another account, while it ran
        }
        profiles.set_token(&profile.id, &fresh).ok()?;
        Some(fresh)
    }
}

#[cfg(test)]
mod tests {
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::sync::Arc;

    use super::super::profiles::MemoryTokens;
    use super::*;

    const HERE: &str = "http://127.0.0.1:18000";

    struct Setup {
        profiles: ProfileStore,
        profile: Profile,
        renewals: Renewals,
        sign_ins: AtomicUsize,
        _dir: tempfile::TempDir,
    }

    /// Signed in with one click, and the token has run out.
    fn setup() -> Arc<Setup> {
        let dir = tempfile::tempdir().unwrap();
        let profiles = ProfileStore::load(
            dir.path().join("profiles.json"),
            Box::<MemoryTokens>::default(),
        );
        let profile = profiles.upsert_local(HERE).unwrap();
        profiles.set_token(&profile.id, "old").unwrap();
        profiles.set_renews(&profile.id, true).unwrap();
        Arc::new(Setup {
            profiles,
            profile,
            renewals: Renewals::default(),
            sign_ins: AtomicUsize::new(0),
            _dir: dir,
        })
    }

    async fn renew(s: &Setup, own_url: Option<&str>) -> Option<String> {
        let sign_in = async {
            tokio::time::sleep(std::time::Duration::from_millis(20)).await;
            Some(format!("new{}", s.sign_ins.fetch_add(1, Ordering::SeqCst)))
        };
        s.renewals
            .after(&s.profiles, &s.profile, "old", own_url, sign_in)
            .await
    }

    #[tokio::test]
    async fn this_computers_session_is_renewed_and_kept() {
        let s = setup();
        assert_eq!(renew(&s, Some(HERE)).await.as_deref(), Some("new0"));
        assert_eq!(s.profiles.token(&s.profile.id).as_deref(), Some("new0"));
    }

    #[tokio::test]
    async fn many_refused_calls_sign_in_once() {
        let s = setup();
        let calls = (0..8).map(|_| {
            let s = s.clone();
            tokio::spawn(async move { renew(&s, Some(HERE)).await })
        });
        for call in futures_util::future::join_all(calls).await {
            assert_eq!(call.unwrap().as_deref(), Some("new0"));
        }
        assert_eq!(s.sign_ins.load(Ordering::SeqCst), 1);
    }

    #[tokio::test]
    async fn nobody_is_signed_in_again_after_signing_out() {
        let s = setup();
        s.profiles.clear_token(&s.profile.id);
        assert_eq!(renew(&s, Some(HERE)).await, None);

        let s = setup(); // and while it runs
        let (renewed, ()) = tokio::join!(renew(&s, Some(HERE)), async {
            tokio::time::sleep(std::time::Duration::from_millis(5)).await;
            s.profiles.clear_token(&s.profile.id);
        });
        assert_eq!(renewed, None);
        assert_eq!(s.profiles.token(&s.profile.id), None);
    }

    #[tokio::test]
    async fn other_accounts_and_other_controllers_get_the_sign_in_page() {
        let s = setup(); // an account whose password was typed
        s.profiles.set_renews(&s.profile.id, false).unwrap();
        assert_eq!(renew(&s, Some(HERE)).await, None);

        let s = setup(); // Lycosa runs elsewhere now, or not at all
        assert_eq!(renew(&s, Some("http://127.0.0.1:19000")).await, None);
        assert_eq!(renew(&s, None).await, None);

        let s = setup(); // another controller, even with the mark and the address
        let remote = s.profiles.add("Lab", HERE, ProfileKind::Remote).unwrap();
        s.profiles.set_token(&remote.id, "old").unwrap();
        s.profiles.set_renews(&remote.id, true).unwrap();
        let sign_in = async { Some("new".to_string()) };
        let got = s
            .renewals
            .after(&s.profiles, &remote, "old", Some(HERE), sign_in)
            .await;
        assert_eq!(got, None);
        assert_eq!(s.sign_ins.load(Ordering::SeqCst), 0);
    }

    #[tokio::test]
    async fn a_refused_sign_in_changes_nothing() {
        let s = setup();
        let refused = async { None };
        let got = s
            .renewals
            .after(&s.profiles, &s.profile, "old", Some(HERE), refused)
            .await;
        assert_eq!(got, None);
        assert_eq!(s.profiles.token(&s.profile.id).as_deref(), Some("old"));
    }
}
