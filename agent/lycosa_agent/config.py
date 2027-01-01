import os
import platform
from typing import Any

from pydantic import Field, model_validator
from pydantic_settings import (
    BaseSettings,
    InitSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from lycosa_agent import settings_file
from lycosa_agent.browser import known_browser, sites_of
from lycosa_agent.runtimes.local import LocalServerSetting, ollama_address
from lycosa_agent.web_search import engines_of


class AgentSettings(BaseSettings):
    """Agent configuration. Env vars use the LYCOSA_ prefix
    (e.g. LYCOSA_CONTROLLER_URL, LYCOSA_API_KEY). Command line flags win over
    them, and they win over the settings saved by an earlier run."""

    model_config = SettingsConfigDict(
        env_prefix="LYCOSA_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        known: dict[str, Any] = {
            key: value
            for key, value in settings_file.load().items()
            if key in settings_cls.model_fields
        }
        saved = InitSettingsSource(settings_cls, init_kwargs=known)
        return init_settings, env_settings, dotenv_settings, saved

    @model_validator(mode="after")
    def _find_ollama(self) -> "AgentSettings":
        self.ollama_url = self.ollama_url.strip() or ollama_address(os.environ.get("OLLAMA_HOST"))
        return self

    @model_validator(mode="after")
    def _known_websites(self) -> "AgentSettings":
        sites_of(self.browser_sites)
        known_browser(self.browser_app)
        return self

    @model_validator(mode="after")
    def _known_engines(self) -> "AgentSettings":
        if "searxng" in engines_of(self.web_search) and not self.searxng_url.strip():
            raise ValueError("web search with searxng needs its address (LYCOSA_SEARXNG_URL)")
        return self

    controller_url: str = "http://localhost:8000"
    api_key: str = ""
    node_name: str = Field(default_factory=platform.node)
    heartbeat_interval_seconds: int = 15

    # local execution API
    exec_host: str = "0.0.0.0"
    exec_port: int = Field(default=8010, ge=0, le=65535)
    # URL the controller should use to reach this agent; by default the address
    # that routes to the controller
    advertise_url: str | None = None
    # announce this agent over mDNS so the dashboard's LAN scan can find it
    discovery_enabled: bool = True

    # empty = OLLAMA_HOST, as Ollama itself reads it, else http://localhost:11434
    ollama_url: str = ""
    # Other programs that run models here (LM Studio, llama.cpp, vLLM, ...).
    # Lycosa looks for the ones it knows on this computer's own addresses;
    # give the address of any other one that speaks the OpenAI API, e.g.
    # LYCOSA_LOCAL_SERVERS='[{"url": "http://localhost:9000/v1", "key": ""}]'
    local_servers: list[LocalServerSetting] = []
    find_local_servers: bool = True
    # What Lycosa may use of all that, by the names `lycosa-agent models` shows.
    # Empty = everything. The agent refuses the rest and doesn't report it.
    allowed_programs: list[str] = []
    allowed_models: list[str] = []
    cloud_execution_enabled: bool = False
    # opt-in model setup: on first run with an empty Ollama, pull the best-fit
    # model for this hardware (LYCOSA_AUTO_PULL_MODEL=true). Off by default:
    # Lycosa never downloads a model silently; it links to the official page
    # (ADR-044)
    auto_pull_model: bool = False

    # Workspace tools (ADR-042): absolute folders this computer's owner lets
    # Lycosa agents read and change, e.g. LYCOSA_WORKSPACE_ROOTS='["/home/me/lab"]'.
    # Empty (default) = file tools are off on this computer.
    workspace_roots: list[str] = []
    # Terminal commands for the agent (ADR-049): off unless the owner enables
    # them (LYCOSA_AGENT_COMMANDS=true). Not a sandbox: an approved command runs
    # with this account's permissions.
    agent_commands: bool = False
    # The owner's MCP servers, whose tools Lycosa agents may call (ADR-059):
    # {"mcpServers": {"name": {"command": ...} or {"url": ...}}}. Empty =
    # ~/.lycosa-agent/mcp.json; without that file there are none.
    mcp_file: str = ""
    # Web search for agents with tools (ADR-071): the engines in the order they are
    # asked, e.g. "exa,parallel". Empty (default) = off. The search words go to
    # these engines. "searxng" is one of your own and needs its address.
    web_search: str = ""
    searxng_url: str = ""
    # A browser for agents with tools (ADR-075), with the Edge, Chrome or Brave of this
    # computer. Websites that may be opened and read without a question, one per line
    # or with commas: "example.com" only this name, "*.example.com" its subdomains.
    # Clicking, typing and downloading ask all the same.
    browser: bool = False
    browser_sites: str = ""
    browser_visible: bool = True
    browser_app: str = ""  # edge, chrome or brave; empty = the first that is there
    # Programs, windows, sound, screen, mouse and keyboard for the voice assistant (ADR-096).
    # Lycosa's desktop app does it and gives its own path in computer_program, which also
    # brings the window of the browser above to the front in a talk.
    computer_control: bool = False
    computer_program: str = ""
    # where checkpoints (copies taken before a change, for rollback) are kept;
    # empty = ~/.lycosa-agent/checkpoints
    checkpoint_dir: str = ""

    # Claude subscription runtime (ADR-032): runs this machine's own Claude
    # Code, signed in by its owner with `claude auth login`. Off by default;
    # serves only the Lycosa user named in claude_subscription_owner.
    claude_subscription: bool = False
    claude_subscription_owner: str = ""
    claude_binary: str = "claude"
    claude_timeout_seconds: int = Field(default=300, ge=10, le=3600)
    claude_max_concurrency: int = Field(default=1, ge=1, le=4)
