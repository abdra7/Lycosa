"""Which models a picture would go to, before it is sent (ADR-090): a picture can show private
things, and not every model can see."""

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.llm import catalog, gateway, local_model, routing
from app.llm.accounts import Actor
from app.llm.errors import LLMError
from app.models import Bot, CliSession, CliWorkspace, LLMProviderAccount
from app.models.agent_session import AgentSession
from app.schemas.cli import CliSettings

CANT = "This model can't see pictures. Choose another model, or take the picture out."


@dataclass(frozen=True)
class Reader:
    name: str
    sees: bool | None  # None: nobody said it. Then it is tried
    goes_to: str | None  # who gets it outside of the user's network


async def of_session(db: AsyncSession, actor: Actor, session: CliSession) -> Reader:
    """A bot's chat as its next message finds it: with the bot's settings of now."""
    bot = await db.get(Bot, session.workspace_id)
    settings = CliSettings.model_validate((bot or session).settings)
    if bot is not None:
        reader = await of_bot(db, actor, bot)
    else:
        reader = await _of(db, actor, session.name, settings, session.node_id)
    state = await db.scalar(
        select(AgentSession.state).where(AgentSession.cli_session_id == session.id)
    )
    if settings.agent.mode != "chat" and (state or {}).get("blind"):  # its provider refused one
        return Reader(reader.name, False, reader.goes_to)
    return reader


async def of_bot(db: AsyncSession, actor: Actor, bot: Bot) -> Reader:
    workspace = await db.get(CliWorkspace, bot.workspace_id)
    settings = CliSettings.model_validate(bot.settings)
    return await _of(db, actor, workspace.name if workspace else "", settings, bot.node_id)


async def _of(
    db: AsyncSession, actor: Actor, name: str, settings: CliSettings, node_id: uuid.UUID | None
) -> Reader:
    target = await _target(db, actor, settings, node_id)
    if target is None:
        older = settings.provider != "ollama" and not settings.route
        return Reader(name, False if older else None, None)
    at_home = routing.is_local_target(target.account)
    account = target.account
    company = catalog.spec(account.provider).display_name
    where = account.label if isinstance(account, local_model.NodeModel) else company
    return Reader(name, gateway.sees(target), None if at_home else where)


async def _target(
    db: AsyncSession, actor: Actor, settings: CliSettings, node_id: uuid.UUID | None
) -> routing.Target | None:
    try:
        if settings.llm_account_id is not None:
            account = await db.get(LLMProviderAccount, settings.llm_account_id)
            return routing.Target(account, settings.model or "") if account else None
        if settings.route is not None:
            auto = settings.route == "auto"
            tools = settings.agent.mode != "chat"
            purpose = ("coding" if tools else "vision") if auto else settings.route
            return (await routing.resolve(db, actor, purpose))[0]
        if node_id is None:
            return None
        found = await local_model.find(db, node_id, settings.model, settings.model_runtime)
        return routing.Target(found, found.model.id)
    except (LLMError, local_model.NodeModelError):  # sending says what is wrong
        return None
