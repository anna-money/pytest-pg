import asyncio
import dataclasses
import logging
import sys
from typing import Any
from unittest import mock

import asyncpg
import pytest

import pytest_pg
from pytest_pg import settings
from pytest_pg.utils import colima_vm_address, resolve_docker_host, resolve_image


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


def test_run_pg_connects_through_the_colima_vm(pytestconfig: pytest.Config) -> None:
    vm_address = colima_vm_address(resolve_docker_host())
    if vm_address is None:
        pytest.skip("needs colima with `network.address: true`")
    image = resolve_image(str(pytestconfig.getini("pg_docker_image_name")), "17")
    with pytest_pg.run_pg(image) as pg:
        assert pg.host == vm_address
        _assert_pg_connects(pg)


@pytest.mark.skipif(sys.platform != "linux", reason="needs a second loopback address")
def test_run_pg_connects_through_a_second_address(pytestconfig: pytest.Config) -> None:
    # Stands in for the address of a colima VM, which CI does not have.
    image = resolve_image(str(pytestconfig.getini("pg_docker_image_name")), "17")
    with mock.patch("pytest_pg.fixtures.colima_vm_address", return_value="127.0.0.2"), pytest_pg.run_pg(image) as pg:
        assert pg.host == "127.0.0.2"
        _assert_pg_connects(pg)


def test_run_pg_falls_back_when_docker_cannot_bind_the_vm_address(pytestconfig: pytest.Config) -> None:
    unassigned_address = "192.0.2.1"
    image = resolve_image(str(pytestconfig.getini("pg_docker_image_name")), "17")
    with (
        mock.patch("pytest_pg.fixtures.colima_vm_address", return_value=unassigned_address),
        pytest_pg.run_pg(image) as pg,
    ):
        assert pg.host == "127.0.0.1"
        _assert_pg_connects(pg)


def test_run_pg_uses_localhost_when_direct_connection_is_off(
    pytestconfig: pytest.Config, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(settings, "direct_connection", False)
    image = resolve_image(str(pytestconfig.getini("pg_docker_image_name")), "17")
    with (
        mock.patch("pytest_pg.utils.is_wsl", return_value=True),
        mock.patch("pytest_pg.fixtures.colima_vm_address") as ask_colima,
        pytest_pg.run_pg(image) as pg,
    ):
        ask_colima.assert_not_called()
        assert pg.host == "127.0.0.1"
        assert f"postgresql://{pg.user}:{pg.password}@{pg.host}:{pg.port}/{pg.database}" in caplog.text
        _assert_pg_connects(pg)
