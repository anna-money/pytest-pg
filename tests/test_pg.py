import asyncio
import dataclasses
import sys
from typing import Any
from unittest import mock

import asyncpg
import pytest

import pytest_pg
from pytest_pg.utils import resolve_image


async def _connect(pg: pytest_pg.PG) -> Any:
    return await asyncpg.connect(
        host=pg.host,
        port=pg.port,
        user=pg.user,
        password=pg.password,
        database=pg.database,
    )


def _assert_pg_connects(pg: pytest_pg.PG) -> None:
    async def _check() -> tuple[int, str]:
        conn = await _connect(pg)
        try:
            one = await conn.fetchval("SELECT 1")
            cluster_name = await conn.fetchval("SHOW cluster_name")
            return one, cluster_name
        finally:
            await conn.close()

    one, cluster_name = asyncio.run(_check())
    assert one == 1
    assert cluster_name.startswith("pytest-pg-")

    with pytest.raises(asyncpg.InvalidPasswordError):
        asyncio.run(_connect(dataclasses.replace(pg, password="wrong")))


def test_pg(pg: pytest_pg.PG) -> None:
    _assert_pg_connects(pg)


def test_pg_14(pg_14: pytest_pg.PG) -> None:
    _assert_pg_connects(pg_14)


def test_pg_15(pg_15: pytest_pg.PG) -> None:
    _assert_pg_connects(pg_15)


def test_pg_16(pg_16: pytest_pg.PG) -> None:
    _assert_pg_connects(pg_16)


def test_pg_17(pg_17: pytest_pg.PG) -> None:
    _assert_pg_connects(pg_17)


def test_pg_18(pg_18: pytest_pg.PG) -> None:
    _assert_pg_connects(pg_18)


@pytest.mark.skipif(sys.platform != "linux", reason="container addresses are reachable only on Linux")
def test_run_pg_connects_past_docker_proxy_under_wsl(pytestconfig: pytest.Config) -> None:
    image = resolve_image(str(pytestconfig.getini("pg_docker_image_name")), "17")
    with mock.patch("pytest_pg.utils.is_wsl", return_value=True), pytest_pg.run_pg(image) as pg:
        assert pg.host != "127.0.0.1"
        assert pg.port == 5432
        _assert_pg_connects(pg)


def test_run_pg_gives_every_container_its_own_password(pg_17: pytest_pg.PG, pg_18: pytest_pg.PG) -> None:
    assert pg_17.password != pg_18.password
