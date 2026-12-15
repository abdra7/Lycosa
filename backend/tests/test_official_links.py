"""Official download links: https, allowlisted hosts, no injectable paths."""

from urllib.parse import urlsplit

import pytest

from app.services.official_links import (
    OFFICIAL_DOWNLOAD_HOSTS,
    RUNTIME_DOWNLOADS,
    huggingface_file_url,
    ollama_model_url,
)


@pytest.mark.parametrize(
    ("tag", "url"),
    [
        ("llama3.1:8b", "https://ollama.com/library/llama3.1:8b"),
        ("qwen2.5-coder:7b", "https://ollama.com/library/qwen2.5-coder:7b"),
        ("phi3:mini", "https://ollama.com/library/phi3:mini"),
        ("mistral", "https://ollama.com/library/mistral"),
    ],
)
def test_ollama_model_page(tag, url):
    assert ollama_model_url(tag) == url


@pytest.mark.parametrize(
    "bad", ["", "../x", "a b", "x?y=1", "x#frag", "https://evil.example/x", "UPPER:1b", "a/b/c"]
)
def test_ollama_rejects_non_tags(bad):
    with pytest.raises(ValueError):
        ollama_model_url(bad)


def test_huggingface_file_page_is_pinned():
    url = huggingface_file_url(
        "bartowski/Qwen2.5-Coder-7B-Instruct-GGUF", "abc123", "Qwen2.5-Coder-7B-Q4_K_M.gguf"
    )
    assert url == (
        "https://huggingface.co/bartowski/Qwen2.5-Coder-7B-Instruct-GGUF/blob/abc123/"
        "Qwen2.5-Coder-7B-Q4_K_M.gguf"
    )


@pytest.mark.parametrize(
    ("repo", "rev", "file"),
    [
        ("org/repo", "main", "../../etc/passwd.gguf"),
        ("org/repo", "main", "model.bin"),
        ("org", "main", "m.gguf"),
        ("org/repo", "ma in", "m.gguf"),
        ("org/repo?x=1", "main", "m.gguf"),
    ],
)
def test_huggingface_rejects_bad_references(repo, rev, file):
    with pytest.raises(ValueError):
        huggingface_file_url(repo, rev, file)


def test_every_runtime_link_is_official_https():
    for url in RUNTIME_DOWNLOADS.values():
        parts = urlsplit(url)
        assert parts.scheme == "https"
        assert parts.hostname in OFFICIAL_DOWNLOAD_HOSTS
        assert parts.port is None
