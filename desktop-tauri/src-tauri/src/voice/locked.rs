//! Whether the user locked this computer: nobody should be listened to then.

#[cfg(windows)]
pub fn locked() -> bool {
    use windows::core::PWSTR;
    use windows::Win32::System::RemoteDesktop::{
        WTSFreeMemory, WTSQuerySessionInformationW, WTSSessionInfoEx, WTSINFOEXW,
        WTS_CURRENT_SERVER_HANDLE, WTS_CURRENT_SESSION, WTS_SESSIONSTATE_LOCK,
    };
    let (mut found, mut size) = (PWSTR::null(), 0);
    unsafe {
        let asked = WTSQuerySessionInformationW(
            Some(WTS_CURRENT_SERVER_HANDLE),
            WTS_CURRENT_SESSION,
            WTSSessionInfoEx,
            &mut found,
            &mut size,
        );
        if asked.is_err() || found.is_null() {
            return false;
        }
        let whole = size as usize >= size_of::<WTSINFOEXW>();
        let about = found.0.cast::<WTSINFOEXW>().read_unaligned();
        WTSFreeMemory(found.0.cast());
        whole
            && about.Level == 1
            && about.Data.WTSInfoExLevel1.SessionFlags as u32 == WTS_SESSIONSTATE_LOCK
    }
}

/// Not known elsewhere yet.
#[cfg(not(windows))]
pub fn locked() -> bool {
    false
}
