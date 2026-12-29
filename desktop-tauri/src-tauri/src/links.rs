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
    allowed(url, OFFICIAL)
}

/// Provider pages (Sprint 17 Phase D): each provider's docs, "get a key" and
/// data-policy pages from `backend/config/llm_providers.yml`. A backend test
/// checks that every page in the catalog is allowed here, so adding a
/// provider with a new host fails CI until this list is updated.
pub const PROVIDER_PAGES: &[(&str, &[&str])] = &[
    ("ai.developer.meta.com", &["/"]),
    ("ai.google.dev", &["/"]),
    ("aistudio.google.com", &["/"]),
    ("api-docs.deepseek.com", &["/"]),
    ("api.together.ai", &["/"]),
    ("app.fireworks.ai", &["/"]),
    ("app.kilo.ai", &["/"]),
    ("build.nvidia.com", &["/"]),
    ("cloud.cerebras.ai", &["/"]),
    ("code.claude.com", &["/"]),
    ("commandcode.ai", &["/"]),
    ("console.gmicloud.ai", &["/"]),
    ("console.groq.com", &["/"]),
    ("console.mistral.ai", &["/"]),
    ("console.x.ai", &["/"]),
    ("deepinfra.com", &["/"]),
    ("dev.meta.ai", &["/"]),
    ("developers.openai.com", &["/"]),
    ("docs.api.nvidia.com", &["/"]),
    ("docs.arcee.ai", &["/"]),
    ("docs.deepinfra.com", &["/"]),
    ("docs.fireworks.ai", &["/"]),
    ("docs.litellm.ai", &["/"]),
    ("docs.mistral.ai", &["/"]),
    ("docs.novita.ai", &["/"]),
    ("docs.ollama.com", &["/"]),
    ("docs.sglang.ai", &["/"]),
    ("docs.together.ai", &["/"]),
    ("docs.tokenfactory.nebius.com", &["/"]),
    ("docs.vllm.ai", &["/"]),
    ("docs.x.ai", &["/"]),
    ("docs.z.ai", &["/"]),
    ("huggingface.co", &["/"]),
    ("inference-docs.cerebras.ai", &["/"]),
    ("kilo.ai", &["/"]),
    ("lmstudio.ai", &["/"]),
    ("localai.io", &["/"]),
    ("mimo.mi.com", &["/"]),
    ("novita.ai", &["/"]),
    ("ollama.com", &["/"]),
    ("opencode.ai", &["/"]),
    ("openrouter.ai", &["/"]),
    ("platform.arcee.ai", &["/"]),
    ("platform.claude.com", &["/"]),
    ("platform.deepseek.com", &["/"]),
    ("platform.kimi.ai", &["/"]),
    ("platform.minimax.io", &["/"]),
    ("platform.minimaxi.com", &["/"]),
    ("platform.openai.com", &["/"]),
    ("platform.stepfun.ai", &["/"]),
    ("platform.xiaomimimo.com", &["/"]),
    ("tokenfactory.nebius.com", &["/"]),
    ("vercel.com", &["/"]),
    ("www.alibabacloud.com", &["/"]),
    ("www.gmicloud.ai", &["/"]),
    ("www.jan.ai", &["/"]),
    ("www.tencentcloud.com", &["/"]),
    ("z.ai", &["/"]),
    (
        "github.com",
        &["/ggml-org/llama.cpp/", "/BlockRunAI/ClawRouter"],
    ),
];

/// True only for an https page on a provider's own allowlisted host.
pub fn is_provider_page(url: &str) -> bool {
    allowed(url, PROVIDER_PAGES)
}

/// Lycosa's own pages, opened from Settings, About (ADR-079).
const LYCOSA: &[(&str, &[&str])] = &[("github.com", &["/abdra7/Lycosa/"])];

/// True only for a page of Lycosa's own repository.
pub fn is_lycosa_page(url: &str) -> bool {
    allowed(url, LYCOSA)
}

fn allowed(url: &str, list: &[(&str, &[&str])]) -> bool {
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
    list.iter()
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

    #[test]
    fn only_lycosas_own_pages_open_from_about() {
        for url in [
            "https://github.com/abdra7/Lycosa/",
            "https://github.com/abdra7/Lycosa/blob/main/CHANGELOG.md",
        ] {
            assert!(is_lycosa_page(url), "{url}");
            assert!(!is_provider_page(url) && !is_official_download(url));
        }
        for url in [
            "http://github.com/abdra7/Lycosa/",
            "https://github.com/abdra7/Lycosa-other/",
            "https://github.com/abdra7/Lycosa/../../someone/malware",
            "https://github.com/someone/Lycosa/",
            "https://github.com.evil.example/abdra7/Lycosa/",
        ] {
            assert!(!is_lycosa_page(url), "{url}");
        }
    }

    #[test]
    fn provider_docs_and_key_pages_open() {
        for url in [
            "https://console.groq.com/keys",
            "https://build.nvidia.com/settings/api-keys",
            "https://inference-docs.cerebras.ai/resources/openai",
            "https://huggingface.co/settings/tokens/new?ownUserPermissions=inference.serverless.write&tokenType=fineGrained",
            "https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md",
            "https://github.com/BlockRunAI/ClawRouter",
            "https://openrouter.ai/settings/keys",
        ] {
            assert!(is_provider_page(url), "{url}");
        }
    }

    #[test]
    fn non_provider_pages_are_refused() {
        for url in [
            "http://console.groq.com/keys",
            "https://console.groq.com.evil.example/keys",
            "https://evil.example/console.groq.com",
            "https://console.groq.com:444/keys",
            "https://user:pw@console.groq.com/keys",
            "https://github.com/someone/malware",
            "https://github.com/ggml-org/llama.cpp.evil/x",
            "javascript:alert(1)",
            "file:///etc/passwd",
        ] {
            assert!(!is_provider_page(url), "{url}");
        }
        // the two allowlists stay separate
        assert!(!is_official_download("https://console.groq.com/keys"));
    }
}
