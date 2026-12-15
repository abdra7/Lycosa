"""Official download pages for models and runtimes.

Lycosa does not download or host models: it points the user at the official
source and picks the model up after the user installs it (ADR-044). Every
link built here is https on an allowlisted official host; the desktop app
enforces the same allowlist before opening anything.
"""

import re
from urllib.parse import quote

# hosts the desktop may open for model/runtime downloads (mirrored in
# desktop-tauri/src-tauri/src/links.rs)
OFFICIAL_DOWNLOAD_HOSTS = frozenset({"ollama.com", "huggingface.co", "lmstudio.ai", "github.com"})

RUNTIME_DOWNLOADS: dict[str, str] = {
    "ollama": "https://ollama.com/download",
    "lmstudio": "https://lmstudio.ai/download",
    "llama.cpp": "https://github.com/ggml-org/llama.cpp/releases",
}

# Ollama library tags: name[:tag], optionally namespaced (user/name)
_OLLAMA_TAG = re.compile(
    r"^(?:[a-z0-9][a-z0-9._-]{0,63}/)?[a-z0-9][a-z0-9._-]{0,63}(?::[A-Za-z0-9._-]{1,64})?$"
)
_HF_REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
_HF_REVISION = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_HF_FILE = re.compile(r"^(?!.*\.\.)[A-Za-z0-9._/-]{1,255}\.gguf$")


def ollama_model_url(tag: str) -> str:
    """The model's page in the official Ollama library (shows its pull command)."""
    if not _OLLAMA_TAG.fullmatch(tag):
        raise ValueError(f"not an Ollama library tag: {tag!r}")
    return f"https://ollama.com/library/{quote(tag, safe=':/._-')}"


def huggingface_file_url(repo: str, revision: str, filename: str) -> str:
    """The GGUF file's page on Hugging Face (with its download button), pinned
    to a revision so the user gets exactly the artifact Lycosa evaluated."""
    if not (
        _HF_REPO.fullmatch(repo)
        and _HF_REVISION.fullmatch(revision)
        and _HF_FILE.fullmatch(filename)
    ):
        raise ValueError("not a valid Hugging Face GGUF reference")
    return f"https://huggingface.co/{repo}/blob/{revision}/{quote(filename, safe='/._-')}"
