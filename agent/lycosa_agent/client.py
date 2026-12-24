"""HTTP client for the controller's API (register + heartbeat)."""

from datetime import UTC, datetime
from typing import Any

import httpx

from lycosa_agent.netcheck import (
    ControllerInfo,
    api_error,
    clock_ahead,
    direct_mounts,
    fresh_connections,
    read_identity,
    wrong_key_type,
)

API_KEY_HEADER = "X-API-Key"


class ControllerClient:
    def __init__(self, controller_url: str, api_key: str) -> None:
        self.url = controller_url.rstrip("/")
        self._auth = {API_KEY_HEADER: api_key}
        self._client = httpx.AsyncClient(
            base_url=self.url,
            timeout=httpx.Timeout(15, connect=8),
            mounts=direct_mounts(self.url),
            limits=fresh_connections(),
        )

    async def identify(self) -> ControllerInfo:
        """Is a Lycosa controller there, which version, and does its clock agree?
        The key is not sent, since another program may be listening."""
        sent = datetime.now(UTC)
        response = await self._client.get("/healthz")
        ahead = clock_ahead(response.headers.get("date"), sent, datetime.now(UTC))
        if response.status_code == 404:
            # a reverse proxy may publish only the API itself
            api = await self._client.get("/api/v1/me")
            if api.status_code == 401 and api_error(api) is not None:
                return ControllerInfo(version=None, clock_ahead=ahead)
        return ControllerInfo(version=read_identity(response, self.url), clock_ahead=ahead)

    async def check_key(self) -> None:
        """Does the controller accept this key for a computer? Changes nothing."""
        response = await self._client.get("/api/v1/me", headers=self._auth)
        response.raise_for_status()
        if response.json().get("role") != "node":
            raise wrong_key_type()

    async def register(
        self,
        name: str,
        hardware_profile: dict[str, Any],
        agent_url: str | None = None,
        agent_token: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"name": name, "hardware_profile": hardware_profile}
        if agent_url is not None:
            payload["agent_url"] = agent_url
        if agent_token is not None:
            payload["agent_token"] = agent_token
        response = await self._client.post(
            "/api/v1/nodes/register", json=payload, headers=self._auth
        )
        response.raise_for_status()
        return response.json()

    async def llm_recommendations(self, node_id: str) -> list[dict[str, Any]]:
        """Hardware-fit model recommendations for this agent's own node."""
        response = await self._client.get(
            f"/api/v1/nodes/{node_id}/llm-recommendations", headers=self._auth
        )
        response.raise_for_status()
        return response.json()

    async def heartbeat(self, metrics: dict[str, Any]) -> dict[str, Any]:
        response = await self._client.post(
            "/api/v1/nodes/heartbeat", json={"metrics": metrics}, headers=self._auth
        )
        response.raise_for_status()
        return response.json()

    async def aclose(self) -> None:
        await self._client.aclose()
