"""Runs an orchestrator task through the universal LLM layer.

The orchestrator stays provider-agnostic: it hands over the (grounded)
prompt and gets back the same outcome dict shape as the legacy routes.
"""

import asyncio
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.llm import gateway, routing, spent
from app.llm.accounts import AccountError, Actor, require_account
from app.llm.errors import LLMError, retry_hint
from app.llm.types import FinishReason, LLMRequest, Message
from app.models.task import TaskType
from app.models.user import ROLE_OPERATOR
from app.schemas.task import TaskCreate

MAX_THINKING_CHARS = 40_000


def thought(text: str | None, latency_ms: int | None) -> dict[str, Any]:
    """The thinking that a provider gave with its answer, for the user to read: `seconds` is
    the time of the whole answer, because no provider says how long it thought."""
    if not text or not text.strip():
        return {}
    text = text.strip()
    if len(text) > MAX_THINKING_CHARS:
        text = text[:MAX_THINKING_CHARS] + " … (shortened)"
    return {
        "thinking": {"text": text, "seconds": None if latency_ms is None else latency_ms // 1000}
    }


async def complete_task(
    db: AsyncSession,
    body: TaskCreate,
    prompt: str,
    *,
    task_id: uuid.UUID,
    task_type: TaskType,
    user_id: uuid.UUID | None,
    api_key_id: uuid.UUID | None,
    workflow_run_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    # account use depends on ownership only; the role is not consulted
    actor = Actor(role=ROLE_OPERATOR, user_id=user_id, api_key_id=api_key_id)
    # "auto": route by task type (coding -> coding route, vision -> vision
    # route, else default); resolution falls back to the default route
    purpose = routing.purpose_for_task(task_type) if body.route == "auto" else body.route
    try:
        if body.llm_account_id is not None:
            account = await require_account(db, actor, body.llm_account_id, "use")
            if body.requires_privacy and not routing.is_local_target(account):
                return {"error": "Privacy requires a local model; this account is not local"}
            targets = [routing.Target(account, body.model or "")]
        else:
            targets = await routing.resolve(
                db, actor, purpose or "default", requires_privacy=body.requires_privacy
            )
    except AccountError as exc:
        return {"error": exc.message}
    except LLMError as exc:
        return {"error": exc.public_message}

    request = LLMRequest(
        model=targets[0].model,
        messages=[Message(role="user", content=prompt)],
        max_tokens=body.max_tokens,
        # only an explicitly chosen temperature is sent; several newer models
        # reject anything but their own default
        temperature=body.temperature if "temperature" in body.model_fields_set else None,
        reasoning_effort=body.reasoning_effort,
    )
    ctx = gateway.CallContext(
        actor=actor,
        purpose=purpose,
        task_id=task_id,
        workflow_run_id=workflow_run_id,
        requires_privacy=body.requires_privacy,
    )
    try:
        result = await gateway.generate(db, ctx, request, targets)
    except asyncio.CancelledError:
        await db.rollback()
        await gateway.record_stopped(db, ctx)
        await db.commit()
        raise
    except LLMError as exc:
        tried = len(getattr(exc, "skipped", []) or [1])
        return {
            "error": exc.public_message + (f" ({tried} models tried)" if tried > 1 else ""),
            # which account's credential failed and how to fix it (Phase E), and
            # whether the same prompt can work after a wait
            "error_info": {"error_code": exc.code, **exc.credential_hint(), **retry_hint(exc)},
        }

    response = result.response
    if response.finish_reason == FinishReason.LENGTH:
        return {"error": "Output was truncated at max_tokens; raise max_tokens and resubmit"}
    if response.finish_reason == FinishReason.CONTENT_FILTER:
        return {"error": "The provider withheld the answer (content filter)"}
    if not response.content.strip():
        return {"error": "The provider returned no text"}
    used = result.target.account
    local = routing.is_local_target(used)
    on_node = used.node_id is not None  # node-run provider (ADR-032)
    return {
        "output": response.content,
        "model": f"{used.provider}:{result.target.model}",
        "node": str(used.node_id) if on_node else None,
        "usage": response.usage.counts(),
        "estimated_cost": result.estimated_cost,
        "cost_source": result.cost_source,
        "spent": spent.of_answer(
            used.provider,
            result.target.model,
            response.usage,
            result.estimated_cost,
            result.cost_source,
        ),
        **thought(response.reasoning, result.latency_ms),
        "routing": {
            "provider": used.provider,
            "account_id": str(used.id),
            "account_label": used.label,
            "model": result.target.model,
            "execution_mode": "local" if local else "cloud",
            "executor": "node" if on_node else "controller",
            "purpose": purpose,
            "fallback_index": result.fallback_index,
            "attempts": result.attempts,
            "skipped": result.skipped,
            "reasons": [
                "explicit account selection"
                if body.llm_account_id
                else f"routing policy '{purpose}'",
                "owner's own sign-in on the node"
                if on_node
                else "local runtime"
                if local
                else "external provider",
            ],
        },
    }
