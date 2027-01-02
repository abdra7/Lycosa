from fastapi import APIRouter

from app.api.v1 import (
    admin,
    agent,
    agent_workflows,
    auth,
    bot_groups,
    bots,
    cli,
    knowledge,
    llm,
    me,
    nodes,
    phantom,
    providers,
    recommendations,
    tasks,
    triggers,
    voice,
    waiting,
    work,
    workflows,
)

api_v1_router = APIRouter(prefix="/api/v1")

api_v1_router.include_router(auth.router)
api_v1_router.include_router(me.router)
api_v1_router.include_router(work.router)
api_v1_router.include_router(admin.router)
api_v1_router.include_router(nodes.router)
api_v1_router.include_router(recommendations.router)
api_v1_router.include_router(tasks.router)
api_v1_router.include_router(cli.router)
api_v1_router.include_router(agent_workflows.router)
api_v1_router.include_router(waiting.router)
api_v1_router.include_router(triggers.router)
api_v1_router.include_router(bot_groups.router)  # before /bots/{bot_id}, which would take it
api_v1_router.include_router(bots.router)
api_v1_router.include_router(knowledge.router)
api_v1_router.include_router(workflows.router)
api_v1_router.include_router(phantom.router)
api_v1_router.include_router(providers.router)
api_v1_router.include_router(llm.router)
api_v1_router.include_router(agent.router)
api_v1_router.include_router(voice.router)
