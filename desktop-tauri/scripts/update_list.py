"""The list that installed apps look at for a newer version: latest.json of a release (ADR-094).

    python update_list.py 0.11.0 artifacts
    python update_list.py --check 0.11.0 file    only the signature beside one file

`artifacts` holds the files of the release under their names there, each one that an app can
install with the signature of `tauri signer sign` beside it (`<name>.sig`). Every signature is
checked with the public key in tauri.conf.json, as the app does it, before anything is written:
with another key no installed app could ever update. The .sig files are taken away, because
their text is in the list.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ROOT = Path(__file__).resolve().parents[2]
DOWNLOADS = "https://github.com/abdra7/Lycosa/releases/download"
# what `target()` in src-tauri/src/updates.rs says, and the file it installs
FILES = {
    "windows-x86_64": "Lycosa-windows-x64-setup-{}.exe",
    "linux-x86_64": "Lycosa-linux-x86_64-{}.AppImage",
    "darwin-aarch64": "Lycosa-macos-arm64-{}.app.tar.gz",
    "darwin-x86_64": "Lycosa-macos-x64-{}.app.tar.gz",
}


def public_key() -> str:
    config = json.loads((ROOT / "desktop-tauri/src-tauri/tauri.conf.json").read_text("utf-8"))
    return config["plugins"]["updater"]["pubkey"]


def check(key: str, data: bytes, signature: str, version: str) -> None:
    """Minisign's format, twice in base64: the file's hash is signed, and then that signature
    together with the comment, which names the version."""
    if not key.strip():
        raise SystemExit("tauri.conf.json has no public key for updates")
    box = base64.b64decode(base64.b64decode(key).decode().splitlines()[1])
    lines = base64.b64decode(signature).decode().splitlines()
    signed, comment = base64.b64decode(lines[1]), lines[2].removeprefix("trusted comment: ")
    signer = Ed25519PublicKey.from_public_bytes(box[10:])
    if signed[2:10] != box[2:10] or signed[:2] != b"ED":
        raise SystemExit("signed with another key than the one in tauri.conf.json")
    try:
        signer.verify(signed[10:], hashlib.blake2b(data).digest())
        signer.verify(base64.b64decode(lines[3]), signed[10:] + comment.encode())
    except InvalidSignature:
        raise SystemExit("the signature doesn't belong to this file") from None
    if f"version:{version}" not in comment.split("\t"):
        raise SystemExit(f"signed for another version than {version}: {comment}")


def news(changelog: str, version: str) -> str:
    """What the changelog says first about a version, before its lists."""
    found = re.search(rf"^## \[{re.escape(version)}\].*?\n(.*?)(?=^#|\Z)", changelog, re.M | re.S)
    return " ".join(found[1].split()) if found else ""


def beside(file: Path) -> Path:
    return file.with_name(f"{file.name}.sig")


def check_file(version: str, file: Path) -> None:
    check(public_key(), file.read_bytes(), beside(file).read_text("utf-8").strip(), version)
    print(f"{file.name}: signed with the key that the app knows")


def make(version: str, folder: Path, key: str, changelog: str) -> dict[str, object]:
    platforms = {}
    for target, pattern in FILES.items():
        file = folder / pattern.format(version)
        signature = beside(file)
        for needed in (file, signature):
            if not needed.is_file():
                raise SystemExit(f"missing: {needed.name}")
        text = signature.read_text("utf-8").strip()
        check(key, file.read_bytes(), text, version)
        platforms[target] = {"url": f"{DOWNLOADS}/v{version}/{file.name}", "signature": text}
    return {
        "version": version,
        "notes": news(changelog, version),
        "pub_date": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "platforms": platforms,
    }


def main(version: str, folder: Path) -> None:
    changelog = (ROOT / "CHANGELOG.md").read_text("utf-8")
    made = make(version, folder, public_key(), changelog)
    (folder / "latest.json").write_text(json.dumps(made, indent=2) + "\n", "utf-8")
    for signature in folder.glob("*.sig"):
        signature.unlink()
    print(f"latest.json: {version} for {', '.join(FILES)}")


if __name__ == "__main__":
    *only, number, place = sys.argv[1:]
    (check_file if only == ["--check"] else main)(number, Path(place))
