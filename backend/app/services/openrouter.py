"""Controller-owned OpenRouter execution: fixed origin, any OpenRouter model.

The user picks the model (any OpenRouter model id, free or paid); without one,
OpenRouter's general Auto Router chooses. There is no pinned model and no
hidden price cap: billing follows the user's own OpenRouter account
(ADR-044, superseding the free-only boundary of ADR-029).
"""

import re

import httpx

from app.core.config import get_settings
from app.core.proxy import http_options
from app.schemas.task import TaskCreate
from app.services.provider_secrets import SecretStoreUnavailable, provider_key

DEFAULT_MODEL = "openrouter/auto"
ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"


# vendor/model[:variant], e.g. anthropic/claude-sonnet-5, x/y:free, openrouter/auto
_MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}/[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$")


def valid_model(model: str) -> bool:
    return bool(_MODEL_ID.fullmatch(model))


async def complete(body: TaskCreate, prompt: str) -> dict:
    if body.requires_privacy:
        return {"error": "Privacy requires local execution; OpenRouter is external"}
    model = (body.model or "").strip() or DEFAULT_MODEL
    if not valid_model(model):
        return {
            "error": "Use an OpenRouter model id such as openrouter/auto or "
            "anthropic/claude-sonnet-5"
        }
    credential = None
    try:
        credential = provider_key("openrouter")
        if not credential:
            return {"error": "Add an OpenRouter API key in Settings > Admin > Legacy provider keys"}
        async with httpx.AsyncClient(
            timeout=get_settings().task_dispatch_timeout_seconds,
            follow_redirects=False,
            **http_options(ENDPOINT),
        ) as client:
            response = await client.post(
                ENDPOINT,
                headers={"Authorization": f"Bearer {credential}"},
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": body.max_tokens,
                    "temperature": body.temperature,
                    "stream": False,
                },
            )
        if not response.is_success:
            return {
                "error": f"OpenRouter request failed (HTTP {response.status_code}); "
                "check key, quota or model availability"
            }
        data = response.json()
        if data["choices"][0].get("finish_reason") == "length":
            return {"error": "OpenRouter output was truncated; retry with a larger output budget"}
        output = data["choices"][0]["message"]["content"]
        if not isinstance(output, str) or not output.strip():
            return {"error": "OpenRouter returned no text; retry with a larger output budget"}
        # Persist only allowlisted numeric usage, never raw provider responses.
        usage = {
            k: v
            for k, v in data.get("usage", {}).items()
            if k in {"prompt_tokens", "completion_tokens", "total_tokens", "cost"}
            and isinstance(v, (int, float))
            and not isinstance(v, bool)
        }
        return {
            "output": output.replace(credential, "[REDACTED]"),
            "model": model,
            "node": None,
            "usage": usage,
            "routing": {
                "provider": "openrouter",
                "execution_mode": "cloud",
                "executor": "controller",
                "reasons": [
                    "explicit provider selection",
                    "fixed HTTPS origin",
                    "user-selected OpenRouter model"
                    if body.model
                    else "OpenRouter Auto Router (no model chosen)",
                ],
            },
        }
    except SecretStoreUnavailable:
        return {
            "error": "Provider vault unavailable; configure the OS vault "
            "or explicitly use a single-worker session key"
        }
    except (
        httpx.HTTPError,
        httpx.InvalidURL,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
    ):
        return {
            "error": "OpenRouter request failed; no provider response or credential was retained"
        }
    finally:
        credential = None
