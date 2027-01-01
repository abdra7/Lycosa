"""Agent entrypoint: open the local execution API, register with the
controller, and heartbeat until stopped.

Every setup mistake ends as one `Problem` (netcheck.py): a reason, a next step
and an exit code, never a traceback. A network failure is not a mistake: the
agent keeps trying, since the controller may be off or restarting.
"""

import argparse
import asyncio
import ipaddress
import logging
import os
import secrets
import shutil
import socket
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import uvicorn
from pydantic import ValidationError

from lycosa_agent import __version__, netcheck, settings_file, web_search
from lycosa_agent.browser import Browsers
from lycosa_agent.client import ControllerClient
from lycosa_agent.config import AgentSettings
from lycosa_agent.discovery import DiscoveryAdvertiser
from lycosa_agent.executor import create_app
from lycosa_agent.hwprofile import collect_profile
from lycosa_agent.knowledge import capabilities
from lycosa_agent.metrics import collect_metrics
from lycosa_agent.netcheck import Problem
from lycosa_agent.runtimes import local as local_models
from lycosa_agent.runtimes.claude_code import ClaudeCodeRuntime
from lycosa_agent.runtimes.registry import with_model_details
from lycosa_agent.workspace.computer import Computer
from lycosa_agent.workspace.mcp_client import McpServers, report
from lycosa_agent.workspace.tools import ToolRunner

logger = logging.getLogger("lycosa.agent")

# between tries while the controller can't be reached; the last one repeats
_RETRY_SECONDS = [2, 5, 10, 30, 60]
_MIN_HEARTBEAT_SECONDS = 1.0

# what an httpx call can raise, including an answer that isn't JSON
_CALL_ERRORS = (httpx.HTTPError, httpx.InvalidURL, ValueError, Problem)


def _with_capabilities(profile: dict, settings: AgentSettings) -> dict:
    """What this agent can do, reported with its hardware profile."""
    extra = profile.setdefault("extra", {})
    extra["cloud_execution_capability"] = settings.cloud_execution_enabled
    extra["agent_version"] = __version__
    files = bool(settings.workspace_roots)
    extra["agent_capabilities"] = {
        **capabilities(
            files=files,
            commands=files and settings.agent_commands,
            mcp=files and (bool(settings.web_search) or _mcp_servers(settings).file.is_file()),
            browser=files and settings.browser,
            computer=files
            and settings.computer_control
            and Computer(settings.computer_program).available(),
        ),
        "claude_subscription": settings.claude_subscription,
        # whether this computer's owner allowed workspace folders (ADR-042)
        "workspace_tools": files,
        # its models can be used by agents too, not only for one answer (phase 3d)
        "local_chat": True,
        # whether its owner lets Lycosa use only some of its models
        "models_limited": bool(settings.allowed_programs or settings.allowed_models),
    }
    return profile


def _local_models(settings: AgentSettings) -> local_models.LocalModels:
    return local_models.build(
        settings.ollama_url,
        settings.local_servers,
        search=settings.find_local_servers,
        limit=local_models.Limit.of(settings.allowed_programs, settings.allowed_models),
    )


def _claude_runtime(settings: AgentSettings) -> ClaudeCodeRuntime | None:
    if not settings.claude_subscription:
        return None
    if not settings.claude_subscription_owner.strip():
        raise Problem(
            "bad_settings",
            "LYCOSA_CLAUDE_SUBSCRIPTION is on, but LYCOSA_CLAUDE_SUBSCRIPTION_OWNER is empty.",
            "Set it to the Lycosa user email this computer's Claude plan serves.",
        )
    return ClaudeCodeRuntime(
        settings.claude_binary,
        timeout_seconds=settings.claude_timeout_seconds,
        max_concurrency=settings.claude_max_concurrency,
    )


def _mcp_servers(settings: AgentSettings) -> McpServers:
    file = Path(settings.mcp_file) if settings.mcp_file else None
    return McpServers(file or Path.home() / ".lycosa-agent" / "mcp.json", _web_search(settings))


def _web_search(settings: AgentSettings) -> dict[str, dict[str, Any]]:
    """Lycosa's own MCP server, when this computer's owner turned web search on
    (ADR-071). It runs with the same Python as the agent."""
    if not settings.web_search:
        return {}
    package = Path(web_search.__file__).parents[1]
    python = {"PYTHONPATH": str(package), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
    args = ["-m", "lycosa_agent.web_search", "--engines", settings.web_search]
    if settings.searxng_url:
        args += ["--searxng", settings.searxng_url]
    return {web_search.SERVER: {"command": sys.executable, "args": args, "env": python}}


def _tool_runner(settings: AgentSettings, agent_token: str) -> ToolRunner | None:
    """Workspace tools, only for folders this computer's owner allowed."""
    if not settings.workspace_roots:
        return None
    checkpoints = (
        Path(settings.checkpoint_dir)
        if settings.checkpoint_dir
        else (Path.home() / ".lycosa-agent" / "checkpoints")
    )
    computer = Computer(settings.computer_program)
    try:
        runner = ToolRunner(
            settings.workspace_roots,
            agent_token,
            checkpoints,
            commands=settings.agent_commands,
            mcp=_mcp_servers(settings),
            browsers=Browsers(
                settings.browser_sites,
                visible=settings.browser_visible,
                app=settings.browser_app,
                front=computer.show if computer.available() else None,
            )
            if settings.browser
            else None,
            computer=computer if settings.computer_control else None,
        )
    except (OSError, ValueError) as exc:
        raise Problem(
            "bad_settings",
            f"A workspace folder can't be used: {exc}",
            "Give the full path of a folder that exists, or remove it from the settings.",
        ) from None
    logger.info("workspace tools enabled for: %s", ", ".join(sorted(runner.workspaces)))
    if runner.commands is not None:
        logger.info("terminal commands enabled: %s", runner.commands_info())
    if settings.computer_control:
        logger.info("control of this computer: %s", "on" if runner.computer else "not possible")
    if runner.browsers is not None:
        logger.info("browser enabled: %s", runner.browser_info())
    return runner


def _open_port(settings: AgentSettings) -> socket.socket:
    """Take the port before registering: a computer that can't receive tasks
    must not join."""
    host, port = settings.exec_host, settings.exec_port
    try:
        family = (
            socket.AF_INET6
            if ":" in host or ipaddress.ip_address(host).version == 6
            else socket.AF_INET
        )
    except ValueError:  # a host name
        family = socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        if os.name == "nt":  # SO_REUSEADDR would share a port already in use
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
    except (OSError, OverflowError) as exc:
        sock.close()
        raise Problem(
            "port_taken",
            f"This agent can't listen on {host} port {port}: {getattr(exc, 'strerror', exc)}",
            "Another program, perhaps a second lycosa-agent, may use the port. Close it, "
            "or choose another one with --port.",
        ) from None
    sock.setblocking(False)
    return sock


def _advertised(settings: AgentSettings, port: int) -> tuple[str, str | None]:
    """The address given to the controller, and a warning when it can't work."""
    controller = urlsplit(settings.controller_url).hostname or ""
    if settings.advertise_url:
        url = settings.advertise_url.strip().rstrip("/")
        wrong = netcheck.advertised_url_problem(url)
        if wrong:
            raise Problem(
                "bad_settings",
                f"The advertised address can't be used: {wrong}.",
                "Give an address the controller can reach, such as http://192.168.1.20:8010, "
                "or leave it out to let the agent find it.",
            )
    else:
        host = settings.exec_host
        if host in ("0.0.0.0", "::", ""):
            host = netcheck.own_ip(settings.controller_url)
        url = f"http://[{host}]:{port}" if ":" in host else f"http://{host}:{port}"
    if netcheck.is_loopback(urlsplit(url).hostname or "") and not netcheck.is_loopback(controller):
        return url, (
            f"The controller is told to use {url}, which works only on this computer, so it "
            "can't send tasks here. Set an address it can reach with --advertise-url, and "
            "listen on the network with --host 0.0.0.0."
        )
    return url, None


def _discovery_target(agent_url: str, controller_url: str, port: int) -> tuple[str, int]:
    """The IPv4 address and port to announce over mDNS: the advertised ones."""
    parts = urlsplit(agent_url)
    try:
        ip = socket.gethostbyname(parts.hostname or "")
    except (OSError, UnicodeError):
        return netcheck.own_ip(controller_url), port
    return ip, parts.port or port


class _Trouble:
    """Logs a repeated failure once in full, then briefly, then the recovery."""

    def __init__(self) -> None:
        self.code: str | None = None

    def report(self, problem: Problem, retry_in: float) -> None:
        if problem.code != self.code:
            logger.warning("%s", problem.text())
        else:
            logger.warning("[%s] still not working", problem.code)
        logger.info("trying again in %.0f s", retry_in)
        self.code = problem.code

    def over(self) -> bool:
        had, self.code = self.code is not None, None
        return had


async def _connect(client: ControllerClient, register) -> dict:
    """Find the controller and register, however long the network takes.
    Raises a Problem only when trying again can't help."""
    trouble, attempt = _Trouble(), 0
    while True:
        try:
            info = await client.identify()
            logger.info("found the controller (version %s)", info.version or "unknown")
            warning = netcheck.clock_warning(info.clock_ahead)
            if warning:
                logger.warning(warning)
            node = await register()
            logger.info(
                "registered as node %s (recommended role: %s)",
                node["id"],
                node.get("recommended_role"),
            )
            return node
        except _CALL_ERRORS as exc:
            problem = netcheck.explain(exc, client.url)
            if not problem.retry:
                raise problem from None
        delay = _RETRY_SECONDS[min(attempt, len(_RETRY_SECONDS) - 1)]
        trouble.report(problem, delay)
        attempt += 1
        await asyncio.sleep(delay)


async def _auto_configure_model(
    client: ControllerClient,
    adapter,
    node: dict,
    settings: AgentSettings,
    *,
    agent_url: str | None = None,
    agent_token: str | None = None,
    profile_factory=None,
) -> str | None:
    """Zero-config model setup: a fresh node (empty Ollama) asks the controller
    which model best fits its hardware, pulls it, and re-registers so the
    inventory updates — no operator action, no inbound ports. Returns the
    pulled model tag, or None when nothing was done."""
    if not settings.auto_pull_model:
        return None
    try:
        installed = await adapter.list_models()
    except Exception as exc:  # noqa: BLE001 — Ollama missing is a normal state
        logger.warning(
            "cannot reach Ollama at %s (%s) — install it from https://ollama.com "
            "and restart the agent to enable local models",
            settings.ollama_url,
            exc,
        )
        return None
    if installed:
        logger.info("models already installed (%s); skipping auto-setup", ", ".join(installed))
        return None
    try:
        recommendations = await client.llm_recommendations(node["id"])
    except httpx.HTTPError as exc:
        logger.warning("could not fetch model recommendations: %s", exc)
        return None
    best = next(
        (r for r in recommendations if r.get("recommended") and r.get("use_case") == "general"),
        None,
    ) or next((r for r in recommendations if r.get("runnable")), None)
    if best is None:
        logger.info("no catalog model fits this hardware; skipping auto-setup")
        return None
    logger.info(
        "auto-setup: pulling %s (%s) — the download may take several minutes",
        best["model"],
        best["reason"],
    )
    try:
        await adapter.pull_model(best["model"])
    except Exception as exc:  # noqa: BLE001 — report, keep the agent alive
        logger.warning("model pull failed: %s", exc)
        return None
    logger.info("auto-setup complete: %s is installed and ready", best["model"])
    try:  # re-register so the controller's inventory/scheduler see the model now
        profile = _with_capabilities(
            (profile_factory or (lambda: collect_profile(settings.ollama_url)))(), settings
        )
        await client.register(
            settings.node_name, profile, agent_url=agent_url, agent_token=agent_token
        )
    except httpx.HTTPError as exc:
        logger.warning("re-register after model install failed: %s", exc)
    return best["model"]


async def _heartbeat_loop(
    client: ControllerClient,
    interval: float,
    exec_app=None,
    adapter=None,
    *,
    moved=None,
    models_changed=None,
) -> None:
    """Report this computer's state until the controller says it was removed or
    its key was revoked, which raises a Problem. `moved` registers again when
    this computer's address changed, and `models_changed` when a program or a
    model came or went."""
    trouble = _Trouble()
    while True:
        try:
            metrics = await asyncio.to_thread(
                collect_metrics, exec_app.state.running_tasks if exec_app else 0
            )
            changed = False
            if adapter is not None:
                local = local_models.LocalModels.of(adapter)
                changed = await local.check()
                metrics["runtime_health"] = local.health()
            response = await client.heartbeat(metrics)
            interval = float(response.get("heartbeat_interval_seconds", interval))
            if trouble.over():
                logger.info("the controller answers again")
            if moved is not None:
                await moved()
            if changed and models_changed is not None:
                logger.info("the models on this computer changed; telling the controller")
                await models_changed()
        except _CALL_ERRORS as exc:
            problem = netcheck.explain(exc, client.url, registered=True)
            if problem.code in ("removed", "bad_key"):
                raise problem from None
            # anything else can pass: a restart, an update, a lost network
            trouble.report(problem, interval)
        await asyncio.sleep(max(interval, _MIN_HEARTBEAT_SECONDS))


async def run(settings: AgentSettings, *, remember: dict[str, Any] | None = None) -> None:
    """Serve this computer until stopped. Raises a Problem when it can't."""
    api_key = netcheck.check_key(settings.api_key)
    settings.controller_url = netcheck.parse_controller_url(settings.controller_url)
    claude = _claude_runtime(settings)
    agent_token = secrets.token_urlsafe(32)
    tools = _tool_runner(settings, agent_token)
    try:
        sock = _open_port(settings)
    except Problem:
        if tools is not None:
            tools.shutdown()
        raise
    port = sock.getsockname()[1]

    adapter = _local_models(settings)
    exec_app = create_app(
        adapter,
        token=agent_token,
        cloud_enabled=settings.cloud_execution_enabled,
        claude=claude,
        claude_owner=settings.claude_subscription_owner,
        tools=tools,
        hardware=lambda refresh: _with_capabilities(
            collect_profile(settings.ollama_url, refresh=refresh), settings
        ),
    )
    if claude is not None:
        logger.info("Claude subscription runtime enabled (runs this machine's Claude Code)")
    server = uvicorn.Server(uvicorn.Config(exec_app, log_level="warning"))
    client = ControllerClient(settings.controller_url, api_key)
    announced: dict[str, Any] = {"url": None, "mdns": None}

    async def register() -> dict:
        url, warning = await asyncio.to_thread(_advertised, settings, port)
        if warning:
            logger.warning(warning)
        profile = await with_model_details(
            await asyncio.to_thread(collect_profile, settings.ollama_url), adapter
        )
        node = await client.register(
            settings.node_name,
            _with_capabilities(profile, settings),
            agent_url=url,
            agent_token=agent_token,
        )
        if url != announced["url"]:
            announced["url"] = url
            logger.info("the controller sends tasks to %s", url)
            await announce(url)
        return node

    async def announce(url: str) -> None:
        if announced["mdns"] is not None:
            await announced["mdns"].stop()
            announced["mdns"] = None
        if settings.discovery_enabled:
            ip, public_port = await asyncio.to_thread(
                _discovery_target, url, settings.controller_url, port
            )
            announced["mdns"] = DiscoveryAdvertiser(settings.node_name, ip, public_port)
            await announced["mdns"].start()

    async def moved() -> None:
        """Routers reassign addresses, and laptops change networks."""
        url, _ = await asyncio.to_thread(_advertised, settings, port)
        if url != announced["url"]:
            logger.info("this computer's address changed; registering again")
            await register()

    async def work() -> None:
        while not server.started:  # noqa: ASYNC110 - uvicorn offers no event
            await asyncio.sleep(0.02)
        node = await _connect(client, register)
        _remember(remember)
        await asyncio.gather(
            _heartbeat_loop(
                client,
                settings.heartbeat_interval_seconds,
                exec_app,
                adapter,
                moved=moved,
                models_changed=register,
            ),
            _auto_configure_model(
                client,
                adapter,
                node,
                settings,
                agent_url=announced["url"],
                agent_token=agent_token,
            ),
        )

    serving = asyncio.create_task(server.serve(sockets=[sock]))
    working = asyncio.create_task(work())
    try:
        await asyncio.wait({serving, working}, return_when=asyncio.FIRST_COMPLETED)
        if working.done():
            working.result()  # raises the Problem that ended it
    finally:
        working.cancel()
        server.should_exit = True
        await asyncio.gather(serving, working, return_exceptions=True)
        sock.close()
        if tools is not None:
            tools.shutdown()  # background commands end with the agent
        if announced["mdns"] is not None:
            await announced["mdns"].stop()
        await adapter.aclose()
        await client.aclose()


def _remember(values: dict[str, Any] | None) -> None:
    if not values:
        return
    try:
        path = settings_file.save(values)
    except OSError as exc:
        logger.warning("the settings weren't saved: %s", exc)
        return
    if path is not None:
        logger.info("settings saved in %s; next time just run: lycosa-agent run", path)


async def check(settings: AgentSettings) -> None:
    """Test the connection without registering; changes nothing anywhere."""
    api_key = netcheck.check_key(settings.api_key)
    url = settings.controller_url = netcheck.parse_controller_url(settings.controller_url)
    print("OK    the key is complete")
    client = ControllerClient(url, api_key)
    try:
        info = await client.identify()
        print(f"OK    a Lycosa controller answers at {url} (version {info.version or 'unknown'})")
        await client.check_key()
        print("OK    the controller accepts this key")
    except _CALL_ERRORS as exc:
        raise netcheck.explain(exc, url) from None
    finally:
        await client.aclose()
    warning = netcheck.clock_warning(info.clock_ahead)
    print(f"NOTE  {warning}" if warning else "OK    the clocks agree")
    try:
        sock = _open_port(settings)
        port = sock.getsockname()[1]
        sock.close()
        print(f"OK    port {port} is free")
    except Problem as problem:
        port = settings.exec_port
        print(f"NOTE  {problem.message} That is normal while the agent is running.")
    address, warning = _advertised(settings, port)
    print(f"NOTE  {warning}" if warning else f"OK    the controller would send tasks to {address}")
    print(
        "\nThis computer can reach the controller. Whether the controller can reach this\n"
        "computer shows in the Lycosa app once the agent runs."
    )


async def models(settings: AgentSettings) -> bool:
    """Print this computer's model programs and their models; changes nothing."""
    local = _local_models(settings)
    try:
        await local.refresh()
        text, ready = local_models.report(local, shutil.which)
    finally:
        await local.aclose()
    print(text)
    return ready


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lycosa-agent", description="Lycosa Local Agent")
    parser.add_argument("--version", action="version", version=f"lycosa-agent {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    programs = argparse.ArgumentParser(add_help=False)
    programs.add_argument(
        "--local-server",
        action="append",
        nargs="+",
        metavar=("URL", "KEY"),
        help="address of a program that runs models on this computer and speaks the OpenAI API, "
        "with its key if it asks for one; repeat it for several. Programs Lycosa knows are "
        "found by themselves",
    )
    programs.add_argument(
        "--only-program",
        action="append",
        metavar="NAME",
        help="Lycosa may use only this program, named as in the brackets of `lycosa-agent "
        "models`; repeat it for several, or give `all` to lift the limit",
    )
    programs.add_argument(
        "--only-model",
        action="append",
        metavar="NAME",
        help="Lycosa may use only this model; repeat it for several, or give `all` to lift "
        "the limit",
    )
    connection = argparse.ArgumentParser(add_help=False, parents=[programs])
    connection.add_argument("--controller-url", metavar="URL", help="address of the Lycosa app")
    connection.add_argument("--api-key", metavar="KEY", help="this computer's node key")
    connection.add_argument("--name", help="this computer's name in Lycosa")
    connection.add_argument("--host", help="address to listen on (default 0.0.0.0, all)")
    connection.add_argument("--port", type=int, help="port to listen on (default 8010)")
    connection.add_argument(
        "--advertise-url", metavar="URL", help="address the controller uses to reach this computer"
    )
    connection.add_argument(
        "--workspace",
        action="append",
        metavar="FOLDER",
        help="folder Lycosa agents may read and change; repeat it for several",
    )
    run_parser = sub.add_parser(
        "run", parents=[connection], help="connect to the controller and serve this computer"
    )
    run_parser.add_argument(
        "--no-save", action="store_true", help="don't remember these settings for the next run"
    )
    sub.add_parser("check", parents=[connection], help="test the connection without joining Lycosa")
    sub.add_parser(
        "models", parents=[programs], help="list the models Lycosa can use on this computer"
    )
    sub.add_parser("settings", help="show the saved settings (never the key)")
    sub.add_parser("mcp", help="start your MCP servers once and list their tools")
    web_search.add_arguments(
        sub.add_parser("web-search", help="Lycosa's web search as an MCP server, over stdio")
    )
    return parser


def _local_servers(given: list[list[str]] | None) -> list[dict[str, str]] | None:
    if given is None:
        return None
    if any(len(one) > 2 for one in given):
        raise Problem(
            "bad_settings",
            "--local-server takes an address and, if needed, one key.",
            "Repeat --local-server for each program.",
        )
    return [{"url": one[0], "key": one[1] if len(one) > 1 else ""} for one in given]


def _only(given: list[str] | None) -> list[str] | None:
    """The names of a limit; `all` lifts it."""
    if given is None:
        return None
    names = [name.strip() for name in given]
    if "" in names:
        raise Problem(
            "bad_settings",
            "--only-program and --only-model need a name.",
            "`lycosa-agent models` shows the names. Give `all` to lift the limit.",
        )
    return [] if "all" in names else list(dict.fromkeys(names))


def _settings(args: argparse.Namespace) -> tuple[AgentSettings, dict[str, Any]]:
    """The settings to use, and the ones given as flags."""
    flags = {
        "controller_url": "controller_url",
        "api_key": "api_key",
        "node_name": "name",
        "exec_host": "host",
        "exec_port": "port",
        "advertise_url": "advertise_url",
        "workspace_roots": "workspace",
    }
    flags = {setting: getattr(args, flag, None) for setting, flag in flags.items()}
    flags["local_servers"] = _local_servers(args.local_server)
    flags["allowed_programs"] = _only(args.only_program)
    flags["allowed_models"] = _only(args.only_model)
    given = {key: value for key, value in flags.items() if value is not None}
    try:
        settings = AgentSettings(**given)
    except ValidationError as exc:
        # never the values: one of them is the key
        wrong = "; ".join(
            f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors(include_input=False)
        )
        raise Problem(
            "bad_settings",
            f"A setting isn't valid: {wrong}.",
            "Correct it and run the agent again.",
        ) from None
    except ValueError as exc:  # pydantic-settings, for a list that isn't JSON
        raise Problem(
            "bad_settings",
            f"A setting can't be read: {exc}.",
            'Lists are written as JSON, for example ["/home/me/lab"].',
        ) from None
    if "controller_url" in given:
        given["controller_url"] = netcheck.parse_controller_url(given["controller_url"])
    if "api_key" in given:
        given["api_key"] = given["api_key"].strip()
    return settings, given


def cli() -> None:
    args = _parser().parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # one line for every heartbeat would bury what matters
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        if args.command == "settings":
            print(settings_file.describe())
            return
        if args.command == "web-search":
            try:
                return web_search.serve(args.engines, args.searxng)
            except ValueError as exc:
                raise Problem(
                    "bad_settings", str(exc), "See `lycosa-agent web-search --help`."
                ) from None
        if args.command == "mcp":
            servers = _mcp_servers(AgentSettings())
            try:
                ready = report(servers, print)
            finally:
                servers.shutdown()
            raise SystemExit(0 if ready else 1)
        settings, given = _settings(args)
        if args.command == "models":
            logging.getLogger("lycosa.agent.models").setLevel(logging.WARNING)  # it's all printed
            raise SystemExit(0 if asyncio.run(models(settings)) else 1)
        if args.command == "check":
            asyncio.run(check(settings))
        else:
            asyncio.run(run(settings, remember=None if args.no_save else given))
    except Problem as problem:
        print(f"\n{problem.text()}", file=sys.stderr)
        raise SystemExit(problem.exit_code) from None
    except KeyboardInterrupt:
        raise SystemExit(130) from None


if __name__ == "__main__":
    cli()
