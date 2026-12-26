"""Stop for a plain answer (Sprint 21, F-08): the controller hangs up, and the
model program on this computer stops working on it."""

import asyncio
import threading

import httpx
import uvicorn

from lycosa_agent.executor import create_app
from lycosa_agent.runtimes import passthrough
from tests.fake_model_server import FakeModelServer
from tests.test_local_servers import HEADERS, TOKEN, searching


async def test_when_the_controller_hangs_up_the_model_stops_too(monkeypatch):
    monkeypatch.setattr(passthrough, "GONE_CHECK_SECONDS", 0.05)
    with FakeModelServer("lmstudio") as program:
        program.wait = threading.Event()
        models = searching(program.origin)
        app = create_app(models, token=TOKEN)
        server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="error"))
        serving = asyncio.create_task(server.serve())
        while not server.started:  # noqa: ASYNC110 - uvicorn offers no event
            await asyncio.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        try:
            async with httpx.AsyncClient(headers=HEADERS) as client:
                url = f"http://127.0.0.1:{port}"
                [found] = (await client.get(f"{url}/runtimes", timeout=30)).json()["runtimes"]
                body = {"runtime": found["name"], "model": found["models"][0], "prompt": "hi"}
                asking = asyncio.create_task(client.post(f"{url}/execute", json=body, timeout=30))
                async with asyncio.timeout(5):
                    while not program.chats:  # noqa: ASYNC110 - it works in a thread
                        await asyncio.sleep(0.01)
                asking.cancel()
                await asyncio.gather(asking, return_exceptions=True)
            assert await asyncio.to_thread(program.hung_up.wait, 5)
            async with asyncio.timeout(5):
                while app.state.running_tasks:  # noqa: ASYNC110
                    await asyncio.sleep(0.02)
        finally:
            program.wait.set()
            server.should_exit = True
            await serving
            await models.aclose()
