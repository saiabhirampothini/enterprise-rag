"""Readiness use case backed by an application-owned health-check port."""

from enterprise_rag.application.ports import DatabaseHealthCheck


class ReadinessService:
    def __init__(self, database: DatabaseHealthCheck) -> None:
        self._database = database

    async def is_ready(self) -> bool:
        return await self._database.is_available()
