import asyncio
import dataclasses
import logging
import pathlib
import sys
from typing import Any
from unittest import mock

import asyncpg
import pytest

import pytest_pg

HOME = str(pathlib.Path.home())
WSL_KERNEL = "6.6.87.2-microsoft-standard-WSL2"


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


def test_pg_version_sets_the_version_of_pg(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
    # pytester points HOME to an empty directory, where docker and colima do not find their configs.
    monkeypatch.setenv("HOME", HOME)
    pytester.makepyprojecttoml("""
        [tool.pytest.ini_options]
        pg_version = "16"
    """)
    pytester.makepyfile("""
        import asyncio

        import asyncpg

        async def server_version(pg):
            connection = await asyncpg.connect(
                host=pg.host, port=pg.port, user=pg.user, password=pg.password, database=pg.database
            )
            try:
                return connection.get_server_version().major
            finally:
                await connection.close()

        def test_version(pg):
            assert asyncio.run(server_version(pg)) == 16
    """)

    pytester.runpytest_subprocess().assert_outcomes(passed=1)


def test_every_container_has_its_own_password(pg_17: pytest_pg.PG, pg_18: pytest_pg.PG) -> None:
    assert pg_17.password != pg_18.password


def test_run_pg_logs_the_url_of_the_database(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    with pytest_pg.run_pg("postgres:17") as pg:
        assert f"postgresql://{pg.user}:{pg.password}@{pg.host}:{pg.port}/{pg.database}" in caplog.text


@pytest.mark.skipif(sys.platform != "linux", reason="container addresses are reachable only on Linux")
def test_run_pg_connects_past_docker_proxy_under_wsl() -> None:
    with mock.patch("platform.release", return_value=WSL_KERNEL), pytest_pg.run_pg("postgres:17") as pg:
        assert pg.host != "127.0.0.1"
        assert pg.port == 5432
        _assert_pg_connects(pg)


def test_direct_connection_can_be_turned_off(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
    # pytester points HOME to an empty directory, where docker and colima do not find their configs.
    monkeypatch.setenv("HOME", HOME)
    pytester.makeini("[pytest]\npg_direct_connection = false")
    pytester.makeconftest(f"""
        import platform

        import pytest_pg

        platform.release = lambda: "{WSL_KERNEL}"

        def pytest_configure(config):
            with pytest_pg.run_pg("postgres:17") as pg:
                assert pg.host == "127.0.0.1"
    """)
    pytester.makepyfile("""
        def test_fixture(pg_17):
            assert pg_17.host == "127.0.0.1"
    """)

    pytester.runpytest_subprocess().assert_outcomes(passed=1)
