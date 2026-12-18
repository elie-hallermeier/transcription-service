from httpx import ASGITransport, AsyncClient

from transcription_service.api import create_app
from transcription_service.config import Settings


async def test_health_reports_ok_when_database_is_reachable(client: AsyncClient) -> None:
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_health_reports_unavailable_when_database_is_down() -> None:
    app = create_app(Settings(database_url="postgresql+asyncpg://nobody:nothing@127.0.0.1:1/none"))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        response = await client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"status": "database unavailable"}
