import re

import httpx


async def test_home_page_serves_the_upload_form(client_without_database: httpx.AsyncClient) -> None:
    response = await client_without_database.get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert 'type="file"' in response.text


async def test_home_page_loads_nothing_from_other_sites(
    client_without_database: httpx.AsyncClient,
) -> None:
    response = await client_without_database.get("/")

    assert response.status_code == 200
    assert re.search(r'(src|href)\s*=\s*"(https?:)?//', response.text) is None


async def test_home_page_is_revalidated_on_every_visit(
    client_without_database: httpx.AsyncClient,
) -> None:
    response = await client_without_database.get("/")

    assert response.headers["cache-control"] == "no-cache"
