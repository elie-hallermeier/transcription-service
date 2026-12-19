import httpx


async def test_health_reports_ok_when_database_is_reachable(client: httpx.AsyncClient) -> None:
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_health_reports_unavailable_when_database_is_unreachable(
    client_without_database: httpx.AsyncClient,
) -> None:
    response = await client_without_database.get("/health")

    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable"}
