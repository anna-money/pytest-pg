import asyncio

import asyncpg
import pytest

import pytest_pg
from pytest_pg.utils import resolve_image


def _assert_pg_connects(pg: pytest_pg.PG) -> None:
    async def _check() -> tuple[int, str]:
        conn = await asyncpg.connect(
            host=pg.host,
            port=pg.port,
            user=pg.user,
            password=pg.password,
            database=pg.database,
        )
        try:
            one = await conn.fetchval("SELECT 1")
            cluster_name = await conn.fetchval("SHOW cluster_name")
            return one, cluster_name
        finally:
            await conn.close()

    one, cluster_name = asyncio.run(_check())
    assert one == 1
    assert cluster_name.startswith("pytest-pg-")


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


def test_run_pg_direct_container_ip_opt_out(pytestconfig: pytest.Config) -> None:
    image = resolve_image(str(pytestconfig.getini("pg_docker_image_name")), "17")
    with pytest_pg.run_pg(image, direct_container_ip=False) as pg:
        assert pg.host == "127.0.0.1"
        _assert_pg_connects(pg)
