import httpx


class AgentClient:
    """Read-only client of agent.py: the dashboard never activates or deactivates a company."""

    def __init__(self, base_url: str, tenant_id: str, api_key: str):
        self.base_url = base_url.rstrip("/")
        self.tenant_id = tenant_id
        self.api_key = api_key

    async def _get(self, path: str, auth: bool) -> dict:
        headers = {"Authorization": f"Bearer {self.api_key}"} if auth else {}
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                return (await client.get(f"{self.base_url}{path}", headers=headers)).json()
        except Exception as exc:
            return {"status": "error", "data": None, "error": str(exc)}

    async def health(self) -> dict:
        return await self._get("/health", auth=False)

    async def status(self) -> dict:
        return await self._get(f"/tenant/{self.tenant_id}/status", auth=True)
