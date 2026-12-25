//! Windows Firewall: lets other computers on this network reach the controller
//! of this computer, after the administrator prompt (Sprint 18, phase 5).
//!
//! The rule is as small as it can be: incoming TCP on the controller's own port,
//! only for the Python that runs it, only from the local network. When Windows
//! asked about that program before and the answer was no, it made a rule that
//! blocks it, and a block wins over every allow. So the earlier rules of this
//! one program are replaced.

use std::path::Path;
use std::time::Duration;

use tokio::process::Command;

/// Windows gives this when the user says no to the administrator prompt.
const CANCELLED: i32 = 1223;
const ASK_SECONDS: u64 = 300;

fn rule_name(port: u16) -> String {
    format!("Lycosa-controller-{port}")
}

fn system_dir() -> String {
    let root = std::env::var("SystemRoot").unwrap_or_else(|_| r"C:\Windows".into());
    format!(r"{root}\System32")
}

/// What the administrator's command window runs: replace this program's rules.
fn elevated_line(netsh: &str, program: &str, port: u16) -> String {
    let name = rule_name(port);
    format!(
        "/d /s /c \"\"{netsh}\" advfirewall firewall delete rule name=all dir=in program=\"{program}\" & \
         \"{netsh}\" advfirewall firewall add rule name={name} dir=in action=allow protocol=TCP \
         localport={port} remoteip=localsubnet program=\"{program}\"\""
    )
}

/// PowerShell that asks for the administrator's OK, waits, and ends with the
/// exit code of the command.
fn asking_script(cmd: &str, line: &str) -> String {
    let quoted = |text: &str| format!("'{}'", text.replace('\'', "''"));
    format!(
        "try {{ $p = Start-Process -FilePath {} -ArgumentList {} -Verb RunAs -WindowStyle Hidden \
         -Wait -PassThru -ErrorAction Stop; exit $p.ExitCode }} catch {{ exit {CANCELLED} }}",
        quoted(cmd),
        quoted(line)
    )
}

fn hidden(program: String) -> Command {
    let mut command = Command::new(program);
    command
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .kill_on_drop(true);
    #[cfg(windows)]
    {
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(CREATE_NO_WINDOW);
    }
    command
}

async fn exit_code(mut command: Command, seconds: u64) -> Result<i32, String> {
    match tokio::time::timeout(Duration::from_secs(seconds), command.status()).await {
        Ok(Ok(status)) => Ok(status.code().unwrap_or(-1)),
        Ok(Err(e)) => Err(format!("Windows couldn't start the command: {e}")),
        Err(_) => Err("Windows didn't answer. Try again.".into()),
    }
}

/// Whether Lycosa's rule for this port is there; None where there is no
/// Windows Firewall, or when it can't be asked.
pub async fn allowed(port: u16) -> Option<bool> {
    if !cfg!(windows) {
        return None;
    }
    let mut show = hidden(format!(r"{}\netsh.exe", system_dir()));
    show.args(["advfirewall", "firewall", "show", "rule"]);
    show.arg(format!("name={}", rule_name(port)));
    exit_code(show, 15).await.ok().map(|code| code == 0)
}

/// Add the rule. `program` is the Python that runs the controller.
pub async fn allow(program: &Path, port: u16) -> Result<(), String> {
    if !cfg!(windows) {
        return Err("Only Windows needs this.".into());
    }
    let program = program.to_string_lossy();
    // cmd would read a name between two % signs as a variable
    if program.contains(['"', '%']) {
        return Err(format!(
            "Lycosa is in a folder whose name Windows can't take in a firewall command. Allow \
             port {port} in Windows Firewall yourself."
        ));
    }
    let system = system_dir();
    let line = elevated_line(&format!(r"{system}\netsh.exe"), &program, port);
    let mut ask = hidden(format!(r"{system}\WindowsPowerShell\v1.0\powershell.exe"));
    ask.args(["-NoProfile", "-NonInteractive", "-Command"]);
    ask.arg(asking_script(&format!(r"{system}\cmd.exe"), &line));
    match exit_code(ask, ASK_SECONDS).await? {
        0 if allowed(port).await == Some(true) => Ok(()),
        CANCELLED => Err("Nothing changed: Windows needs an administrator's OK for this.".into()),
        code => Err(format!(
            "Windows didn't add the rule (code {code}). A security program or your organization \
             may manage the firewall."
        )),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const PYTHON: &str = r"C:\Users\Sara O'Neil\AppData\Local\Lycosa\runtime\python\python.exe";

    #[test]
    fn the_rule_is_for_one_program_one_port_and_this_network() {
        let line = elevated_line(r"C:\Windows\System32\netsh.exe", PYTHON, 8000);
        let (removed, added) = line.split_once(" & ").unwrap();
        assert!(removed.ends_with(&format!("delete rule name=all dir=in program=\"{PYTHON}\"")));
        for part in [
            "name=Lycosa-controller-8000 ",
            "dir=in action=allow protocol=TCP",
            "localport=8000 remoteip=localsubnet",
            &format!("program=\"{PYTHON}\""),
        ] {
            assert!(added.contains(part), "{part} is missing from {added}");
        }
        // cmd /s takes away exactly the first and the last quote
        assert!(line.starts_with("/d /s /c \"\"C:"));
        assert!(line.ends_with("python.exe\"\""));
    }

    #[test]
    fn a_quote_in_a_folder_name_cannot_end_the_script_early() {
        let script = asking_script(
            r"C:\Windows\System32\cmd.exe",
            &elevated_line("n", PYTHON, 1),
        );
        assert!(script.contains("Sara O''Neil"));
        let alone = script.replace("''", "").matches('\'').count();
        assert_eq!(alone, 4, "two quoted texts: {script}");
        assert!(script.contains("-Verb RunAs") && script.contains("catch { exit 1223 }"));
    }

    #[cfg(not(windows))]
    #[tokio::test]
    async fn other_systems_have_nothing_to_ask() {
        assert_eq!(allowed(8000).await, None);
        assert!(allow(Path::new("/usr/bin/python3"), 8000).await.is_err());
    }
}
