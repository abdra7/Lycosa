//! Official download pages (ADR-044). Lycosa never downloads or installs a
//! model itself: it opens the model's or runtime's official page in the
//! user's browser. Only https URLs on these hosts are ever handed to the OS
//! URL handler, so a URL from a model answer, a document or a compromised
//! controller cannot open anything else. Mirrors
//! `backend/app/services/official_links.py`.

/// Host plus the path prefixes allowed on it.
const OFFICIAL: &[(&str, &[&str])] = &[
    ("ollama.com", &["/library/", "/download"]),
    ("huggingface.co", &["/"]),
    ("lmstudio.ai", &["/download"]),
    ("github.com", &["/ggml-org/llama.cpp/releases"]),
];

/// True only for an official model or runtime download page.
pub fn is_official_download(url: &str) -> bool {
    let Ok(u) = url::Url::parse(url) else {
        return false;
    };
    if u.scheme() != "https"
        || u.port().is_some()
        || !u.username().is_empty()
        || u.password().is_some()
    {
        return false;
    }
    let Some(host) = u.host_str() else {
        return false;
    };
    let path = u.path();
    if path.contains("..") {
        return false;
    }
    OFFICIAL
        .iter()
        .any(|(h, prefixes)| *h == host && prefixes.iter().any(|p| path.starts_with(p)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn official_model_and_runtime_pages_open() {
        for url in [
            "https://ollama.com/library/llama3.1:8b",
            "https://ollama.com/download",
            "https://huggingface.co/org/repo/blob/abc123/model-Q4_K_M.gguf",
            "https://lmstudio.ai/download",
            "https://github.com/ggml-org/llama.cpp/releases",
            // Sprint 17 Phase C: quantization tags and pinned GGUF downloads
            "https://ollama.com/library/qwen3.6:27b-q4_K_M",
            "https://ollama.com/library/deepseek-r1:8b-0528-qwen3-q4_K_M",
            "https://huggingface.co/google/gemma-4-12B-it-qat-q4_0-gguf/blob/29d097773436b69ff9feafd636ab4cf873786537/gemma-4-12b-it-qat-q4_0.gguf",
            "https://huggingface.co/google/gemma-4-12B-it-qat-q4_0-gguf/resolve/29d097773436b69ff9feafd636ab4cf873786537/gemma-4-12b-it-qat-q4_0.gguf?download=true",
        ] {
            assert!(is_official_download(url), "{url}");
        }
    }

    #[test]
    fn anything_else_is_refused() {
        for url in [
            "http://ollama.com/library/llama3.1:8b",
            "https://ollama.com.evil.example/library/x",
            "https://evil.example/ollama.com/library/x",
            "https://ollama.com:8443/library/x",
            "https://user:pw@ollama.com/library/x",
            "https://ollama.com/settings",
            "https://github.com/someone/malware/releases",
            "https://ollama.com/library/../settings",
            "https://ollama.com/library/%2e%2e/settings",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "not a url",
        ] {
            assert!(!is_official_download(url), "{url}");
        }
    }
}
