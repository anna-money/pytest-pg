import asyncio
import pathlib
import subprocess
import sys
import types
from collections.abc import Generator
from typing import Any
from unittest import mock

import asyncpg.exceptions
import docker.errors
import pytest

from pytest_pg.fixtures import (
    DEFAULT_PG_DATABASE,
    DEFAULT_PG_USER,
    LOCALHOST,
    PG,
    PG_PORT,
    run_pg,
)
from pytest_pg.utils import (
    _get_dummy_is_postgresql_ready,  # pyright: ignore[reportPrivateUsage]
    _try_get_is_postgres_ready_based_on_psycopg2,  # pyright: ignore[reportPrivateUsage]
    _try_get_is_postgres_ready_based_on_psycopg3,  # pyright: ignore[reportPrivateUsage]
    colima_vm_address,
    container_ip,
    is_pg_ready,
    is_tcp_reachable,
    is_wsl,
    published_port,
    resolve_docker_host,
    resolve_endpoint,
    resolve_image,
)

PASSWORD = "some-password"
VM_ADDRESS = "192.168.64.2"


def test_resolve_docker_host_returns_env_when_set(monkeypatch: Any) -> None:
    monkeypatch.setenv("DOCKER_HOST", "tcp://example:2375")
    with mock.patch("pytest_pg.utils.subprocess.run") as run:
        assert resolve_docker_host() == "tcp://example:2375"
    run.assert_not_called()


def test_resolve_docker_host_returns_none_when_cli_missing(monkeypatch: Any) -> None:
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    with mock.patch("pytest_pg.utils.shutil.which", return_value=None):
        assert resolve_docker_host() is None


def test_resolve_docker_host_reads_active_context(monkeypatch: Any) -> None:
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    completed = subprocess.CompletedProcess(args=[], returncode=0, stdout="unix:///tmp/colima.sock\n", stderr="")
    with (
        mock.patch("pytest_pg.utils.shutil.which", return_value="/usr/bin/docker"),
        mock.patch("pytest_pg.utils.subprocess.run", return_value=completed) as run,
    ):
        assert resolve_docker_host() == "unix:///tmp/colima.sock"
    args, _ = run.call_args
    assert args[0] == ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"]


def test_resolve_docker_host_returns_none_on_empty_output(monkeypatch: Any) -> None:
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    completed = subprocess.CompletedProcess(args=[], returncode=0, stdout="\n", stderr="")
    with (
        mock.patch("pytest_pg.utils.shutil.which", return_value="/usr/bin/docker"),
        mock.patch("pytest_pg.utils.subprocess.run", return_value=completed),
    ):
        assert resolve_docker_host() is None


def test_resolve_docker_host_returns_none_on_cli_error(monkeypatch: Any) -> None:
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    err = subprocess.CalledProcessError(returncode=1, cmd=["docker"])
    with (
        mock.patch("pytest_pg.utils.shutil.which", return_value="/usr/bin/docker"),
        mock.patch("pytest_pg.utils.subprocess.run", side_effect=err),
    ):
        assert resolve_docker_host() is None


def test_resolve_docker_host_returns_none_on_timeout(monkeypatch: Any) -> None:
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    err = subprocess.TimeoutExpired(cmd=["docker"], timeout=5)
    with (
        mock.patch("pytest_pg.utils.shutil.which", return_value="/usr/bin/docker"),
        mock.patch("pytest_pg.utils.subprocess.run", side_effect=err),
    ):
        assert resolve_docker_host() is None


def test_resolve_image_uses_default_base() -> None:
    assert resolve_image("postgres", "14") == "postgres:14"


def test_resolve_image_uses_configured_base() -> None:
    assert resolve_image("eu.gcr.io/anna-money/postgres", "14") == "eu.gcr.io/anna-money/postgres:14"


def test_published_port_reads_what_docker_bound() -> None:
    client = mock.Mock()
    client.inspect_container.return_value = {
        "NetworkSettings": {"Ports": {"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "54321"}]}}
    }

    assert published_port(client, "container-id", LOCALHOST) == 54321


def test_published_port_picks_the_port_of_the_given_address() -> None:
    client = mock.Mock()
    client.inspect_container.return_value = {
        "NetworkSettings": {
            "Ports": {
                "5432/tcp": [
                    {"HostIp": VM_ADDRESS, "HostPort": "54322"},
                    {"HostIp": LOCALHOST, "HostPort": "54321"},
                ]
            }
        }
    }

    assert published_port(client, "container-id", LOCALHOST) == 54321
    assert published_port(client, "container-id", VM_ADDRESS) == 54322
    with pytest.raises(RuntimeError):
        published_port(client, "container-id", "192.168.64.99")


def test_published_port_fails_loudly_when_nothing_was_bound() -> None:
    client = mock.Mock()
    client.inspect_container.return_value = {"NetworkSettings": {"Ports": {"5432/tcp": None}}}

    with pytest.raises(RuntimeError):
        published_port(client, "container-id", LOCALHOST)


def test_container_ip_reads_top_level_ip() -> None:
    client = mock.Mock()
    client.inspect_container.return_value = {"NetworkSettings": {"IPAddress": "172.17.0.2"}}

    assert container_ip(client, "container-id") == "172.17.0.2"


def test_container_ip_falls_back_to_networks() -> None:
    client = mock.Mock()
    client.inspect_container.return_value = {
        "NetworkSettings": {"IPAddress": "", "Networks": {"bridge": {"IPAddress": "172.18.0.5"}}}
    }

    assert container_ip(client, "container-id") == "172.18.0.5"


def test_container_ip_returns_none_when_absent() -> None:
    client = mock.Mock()
    client.inspect_container.return_value = {"NetworkSettings": {"IPAddress": "", "Networks": {}}}

    assert container_ip(client, "container-id") is None


@pytest.mark.parametrize(
    ("network_settings", "expected"),
    [
        (None, None),
        ({"IPAddress": "", "Networks": None}, None),
        ({"IPAddress": "", "Networks": {"bridge": None, "other": {"IPAddress": "172.18.0.6"}}}, "172.18.0.6"),
    ],
)
def test_container_ip_handles_non_dict_network_entries(network_settings: Any, expected: str | None) -> None:
    client = mock.Mock()
    client.inspect_container.return_value = {"NetworkSettings": network_settings}

    assert container_ip(client, "container-id") == expected


@pytest.mark.parametrize(
    ("release", "expected"),
    [
        ("6.6.87.2-microsoft-standard-WSL2", True),
        ("5.15.0-Microsoft-custom", True),
        ("6.8.0-100-generic", False),
        ("27.3.0", False),
    ],
)
def test_is_wsl_reads_the_kernel_name(release: str, expected: bool) -> None:
    with mock.patch("pytest_pg.utils.platform.release", return_value=release):
        assert is_wsl() is expected


def test_is_tcp_reachable_returns_true_on_connect() -> None:
    conn = mock.MagicMock()
    with mock.patch("pytest_pg.utils.socket.create_connection", return_value=conn) as create_conn:
        assert is_tcp_reachable("172.17.0.2", 5432, timeout=0.1) is True
    create_conn.assert_called_once_with(("172.17.0.2", 5432), timeout=0.1)
    conn.__exit__.assert_called_once()


def test_is_tcp_reachable_returns_false_on_os_error() -> None:
    with mock.patch("pytest_pg.utils.socket.create_connection", side_effect=OSError("unreachable")):
        assert is_tcp_reachable("172.17.0.2", 5432, timeout=0.1) is False


def test_dummy_is_pg_ready_rejects_cluster_name_verification() -> None:
    dummy = _get_dummy_is_postgresql_ready()
    assert (
        dummy(
            host=LOCALHOST,
            port=54321,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=PASSWORD,
        )
        is True
    )
    assert (
        dummy(
            host="172.17.0.2",
            port=PG_PORT,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=PASSWORD,
            expected_cluster_name="pytest-pg-test",
        )
        is False
    )


@pytest.mark.parametrize(
    "error",
    [
        asyncio.TimeoutError(),
        OSError("connection refused"),
        asyncpg.exceptions.PostgresError("fatal"),
        asyncpg.exceptions.InterfaceError("unsupported auth"),
        asyncpg.exceptions.InternalClientError("protocol error"),
    ],
)
def test_asyncpg_is_pg_ready_handles_errors(error: Exception) -> None:
    with mock.patch("asyncpg.connect", side_effect=error):
        assert (
            is_pg_ready(
                host="172.17.0.2",
                port=PG_PORT,
                database=DEFAULT_PG_DATABASE,
                user=DEFAULT_PG_USER,
                password=PASSWORD,
                expected_cluster_name="pytest-pg-test",
            )
            is False
        )


@pytest.mark.parametrize(
    ("actual_cluster_name", "expected"),
    [("pytest-pg-test", True), ("other-cluster", False)],
)
def test_asyncpg_is_pg_ready_checks_cluster_name(actual_cluster_name: str, expected: bool) -> None:
    conn = mock.AsyncMock()
    conn.fetchval.return_value = actual_cluster_name
    with mock.patch("asyncpg.connect", new=mock.AsyncMock(return_value=conn)) as connect:
        assert (
            is_pg_ready(
                host="172.17.0.2",
                port=PG_PORT,
                database=DEFAULT_PG_DATABASE,
                user=DEFAULT_PG_USER,
                password=PASSWORD,
                expected_cluster_name="pytest-pg-test",
            )
            is expected
        )
    connect.assert_awaited_once_with(
        host="172.17.0.2",
        port=PG_PORT,
        database=DEFAULT_PG_DATABASE,
        user=DEFAULT_PG_USER,
        password=PASSWORD,
        timeout=5,
        command_timeout=5,
    )
    conn.fetchval.assert_awaited_once_with("SHOW cluster_name")
    conn.close.assert_awaited_once_with(timeout=5)


def test_asyncpg_is_pg_ready_skips_cluster_name_when_not_expected() -> None:
    conn = mock.AsyncMock()
    with mock.patch("asyncpg.connect", new=mock.AsyncMock(return_value=conn)):
        assert (
            is_pg_ready(
                host=LOCALHOST,
                port=54321,
                database=DEFAULT_PG_DATABASE,
                user=DEFAULT_PG_USER,
                password=PASSWORD,
            )
            is True
        )
    conn.fetchval.assert_not_awaited()
    conn.close.assert_awaited_once_with(timeout=5)


@pytest.mark.parametrize(
    "error",
    [
        asyncio.TimeoutError(),
        asyncpg.exceptions.PostgresError("query failed"),
    ],
)
def test_asyncpg_is_pg_ready_closes_connection_on_fetchval_error(error: Exception) -> None:
    conn = mock.AsyncMock()
    conn.fetchval.side_effect = error
    with mock.patch("asyncpg.connect", new=mock.AsyncMock(return_value=conn)):
        assert (
            is_pg_ready(
                host="172.17.0.2",
                port=PG_PORT,
                database=DEFAULT_PG_DATABASE,
                user=DEFAULT_PG_USER,
                password=PASSWORD,
                expected_cluster_name="pytest-pg-test",
            )
            is False
        )
    conn.close.assert_awaited_once_with(timeout=5)


def _make_fake_psycopg2() -> tuple[Any, type[Exception], type[Exception]]:
    class FakeError(Exception):
        pass

    class FakeInterfaceError(FakeError):
        pass

    module = types.ModuleType("psycopg2")
    module.Error = FakeError  # type: ignore[attr-defined]
    module.InterfaceError = FakeInterfaceError  # type: ignore[attr-defined]
    module.connect = mock.Mock()  # type: ignore[attr-defined]
    return module, FakeError, FakeInterfaceError


@pytest.mark.parametrize(
    ("row", "expected"),
    [(("pytest-pg-test",), True), (("other-cluster",), False), (None, False)],
)
def test_psycopg2_is_pg_ready_checks_cluster_name(
    monkeypatch: pytest.MonkeyPatch,
    row: tuple[str] | None,
    expected: bool,
) -> None:
    fake_psycopg2, _, _ = _make_fake_psycopg2()
    cursor = mock.MagicMock()
    cursor.__enter__.return_value = cursor
    cursor.fetchone.return_value = row
    conn = mock.MagicMock()
    conn.cursor.return_value = cursor
    fake_psycopg2.connect.return_value = conn
    monkeypatch.setitem(sys.modules, "psycopg2", fake_psycopg2)

    check = _try_get_is_postgres_ready_based_on_psycopg2()
    assert check is not None
    assert (
        check(
            host="172.17.0.2",
            port=PG_PORT,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=PASSWORD,
            expected_cluster_name="pytest-pg-test",
        )
        is expected
    )
    fake_psycopg2.connect.assert_called_once_with(
        host="172.17.0.2",
        port=PG_PORT,
        database=DEFAULT_PG_DATABASE,
        user=DEFAULT_PG_USER,
        password=PASSWORD,
        connect_timeout=5,
    )
    cursor.execute.assert_called_once_with("SHOW cluster_name")
    conn.close.assert_called_once()


def test_psycopg2_is_pg_ready_skips_cluster_name_when_not_expected(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_psycopg2, _, _ = _make_fake_psycopg2()
    conn = mock.MagicMock()
    fake_psycopg2.connect.return_value = conn
    monkeypatch.setitem(sys.modules, "psycopg2", fake_psycopg2)

    check = _try_get_is_postgres_ready_based_on_psycopg2()
    assert check is not None
    assert (
        check(
            host=LOCALHOST,
            port=54321,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=PASSWORD,
        )
        is True
    )
    conn.cursor.assert_not_called()
    conn.close.assert_called_once()


def test_psycopg2_is_pg_ready_handles_connect_error(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_psycopg2, _, fake_interface_error = _make_fake_psycopg2()
    fake_psycopg2.connect.side_effect = fake_interface_error("bad auth")
    monkeypatch.setitem(sys.modules, "psycopg2", fake_psycopg2)

    check = _try_get_is_postgres_ready_based_on_psycopg2()
    assert check is not None
    assert (
        check(
            host="172.17.0.2",
            port=PG_PORT,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=PASSWORD,
            expected_cluster_name="pytest-pg-test",
        )
        is False
    )


def test_psycopg2_is_pg_ready_closes_connection_on_query_error(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_psycopg2, fake_error, _ = _make_fake_psycopg2()
    cursor = mock.MagicMock()
    cursor.__enter__.return_value = cursor
    cursor.execute.side_effect = fake_error("query failed")
    conn = mock.MagicMock()
    conn.cursor.return_value = cursor
    fake_psycopg2.connect.return_value = conn
    monkeypatch.setitem(sys.modules, "psycopg2", fake_psycopg2)

    check = _try_get_is_postgres_ready_based_on_psycopg2()
    assert check is not None
    assert (
        check(
            host="172.17.0.2",
            port=PG_PORT,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=PASSWORD,
            expected_cluster_name="pytest-pg-test",
        )
        is False
    )
    conn.close.assert_called_once()


def _make_fake_psycopg3() -> tuple[Any, type[Exception]]:
    class FakeError(Exception):
        pass

    module = types.ModuleType("psycopg")
    module.Error = FakeError  # type: ignore[attr-defined]
    module.connect = mock.Mock()  # type: ignore[attr-defined]
    return module, FakeError


@pytest.mark.parametrize(
    ("row", "expected"),
    [(("pytest-pg-test",), True), (("other-cluster",), False), (None, False)],
)
def test_psycopg3_is_pg_ready_passes_dbname_and_checks_cluster_name(
    monkeypatch: pytest.MonkeyPatch,
    row: tuple[str] | None,
    expected: bool,
) -> None:
    fake_psycopg, _ = _make_fake_psycopg3()
    conn = mock.MagicMock()
    conn.__enter__.return_value = conn
    conn.execute.return_value.fetchone.return_value = row
    fake_psycopg.connect.return_value = conn
    monkeypatch.setitem(sys.modules, "psycopg", fake_psycopg)

    check = _try_get_is_postgres_ready_based_on_psycopg3()
    assert check is not None
    assert (
        check(
            host="172.17.0.2",
            port=PG_PORT,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=PASSWORD,
            expected_cluster_name="pytest-pg-test",
        )
        is expected
    )
    fake_psycopg.connect.assert_called_once_with(
        host="172.17.0.2",
        port=PG_PORT,
        dbname=DEFAULT_PG_DATABASE,
        user=DEFAULT_PG_USER,
        password=PASSWORD,
        connect_timeout=5,
    )
    conn.execute.assert_called_once_with("SHOW cluster_name")
    conn.__exit__.assert_called_once()


def test_psycopg3_is_pg_ready_skips_cluster_name_when_not_expected(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_psycopg, _ = _make_fake_psycopg3()
    conn = mock.MagicMock()
    conn.__enter__.return_value = conn
    fake_psycopg.connect.return_value = conn
    monkeypatch.setitem(sys.modules, "psycopg", fake_psycopg)

    check = _try_get_is_postgres_ready_based_on_psycopg3()
    assert check is not None
    assert (
        check(
            host=LOCALHOST,
            port=54321,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=PASSWORD,
        )
        is True
    )
    fake_psycopg.connect.assert_called_once_with(
        host=LOCALHOST,
        port=54321,
        dbname=DEFAULT_PG_DATABASE,
        user=DEFAULT_PG_USER,
        password=PASSWORD,
        connect_timeout=5,
    )
    conn.execute.assert_not_called()
    conn.__exit__.assert_called_once()


def test_psycopg3_is_pg_ready_handles_connect_error(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_psycopg, fake_error = _make_fake_psycopg3()
    fake_psycopg.connect.side_effect = fake_error("connection failed")
    monkeypatch.setitem(sys.modules, "psycopg", fake_psycopg)

    check = _try_get_is_postgres_ready_based_on_psycopg3()
    assert check is not None
    assert (
        check(
            host="172.17.0.2",
            port=PG_PORT,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=PASSWORD,
            expected_cluster_name="pytest-pg-test",
        )
        is False
    )


def test_psycopg3_is_pg_ready_closes_connection_on_query_error(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_psycopg, fake_error = _make_fake_psycopg3()
    conn = mock.MagicMock()
    conn.__enter__.return_value = conn
    conn.execute.side_effect = fake_error("query failed")
    fake_psycopg.connect.return_value = conn
    monkeypatch.setitem(sys.modules, "psycopg", fake_psycopg)

    check = _try_get_is_postgres_ready_based_on_psycopg3()
    assert check is not None
    assert (
        check(
            host="172.17.0.2",
            port=PG_PORT,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=PASSWORD,
            expected_cluster_name="pytest-pg-test",
        )
        is False
    )
    conn.__exit__.assert_called_once()


@pytest.mark.parametrize(
    "docker_host",
    [
        None,
        "unix:///var/run/docker.sock",
        "http+unix:///var/run/docker.sock",
        " unix:///var/run/docker.sock ",
        "UNIX:///var/run/docker.sock",
        "HTTP+UNIX:///var/run/docker.sock",
    ],
)
def test_resolve_endpoint_prefers_reachable_container_ip(docker_host: str | None) -> None:
    client = mock.Mock()
    with (
        mock.patch("pytest_pg.utils.is_wsl", return_value=True),
        mock.patch("pytest_pg.utils.container_ip", return_value="172.17.0.2") as get_ip,
        mock.patch("pytest_pg.utils.is_tcp_reachable", return_value=True) as tcp_reachable,
        mock.patch("pytest_pg.utils.is_pg_ready", return_value=True) as pg_ready,
    ):
        assert resolve_endpoint(
            docker_host=docker_host,
            docker_client=client,
            container_id="cid",
            expected_cluster_name="pytest-pg-test",
            fallback_host=LOCALHOST,
            fallback_port=54321,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=PASSWORD,
            container_port=PG_PORT,
        ) == ("172.17.0.2", PG_PORT)
    get_ip.assert_called_once_with(client, "cid")
    tcp_reachable.assert_called_once_with("172.17.0.2", PG_PORT)
    pg_ready.assert_called_once_with(
        host="172.17.0.2",
        port=PG_PORT,
        database=DEFAULT_PG_DATABASE,
        user=DEFAULT_PG_USER,
        password=PASSWORD,
        expected_cluster_name="pytest-pg-test",
    )


def test_resolve_endpoint_skips_container_ip_outside_wsl() -> None:
    client = mock.Mock()
    with (
        mock.patch("pytest_pg.utils.is_wsl", return_value=False),
        mock.patch("pytest_pg.utils.container_ip") as get_ip,
    ):
        assert resolve_endpoint(
            docker_host=None,
            docker_client=client,
            container_id="cid",
            expected_cluster_name="pytest-pg-test",
            fallback_host=LOCALHOST,
            fallback_port=54321,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=PASSWORD,
            container_port=PG_PORT,
        ) == (LOCALHOST, 54321)
    get_ip.assert_not_called()


@pytest.mark.parametrize("docker_host", ["tcp://remote:2375", "ssh://user@remote"])
def test_resolve_endpoint_skips_container_ip_for_remote_docker_host(docker_host: str) -> None:
    client = mock.Mock()
    with (
        mock.patch("pytest_pg.utils.is_wsl", return_value=True),
        mock.patch("pytest_pg.utils.container_ip") as get_ip,
    ):
        assert resolve_endpoint(
            docker_host=docker_host,
            docker_client=client,
            container_id="cid",
            expected_cluster_name="pytest-pg-test",
            fallback_host=LOCALHOST,
            fallback_port=54321,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=PASSWORD,
            container_port=PG_PORT,
        ) == (LOCALHOST, 54321)
    get_ip.assert_not_called()


def test_resolve_endpoint_falls_back_when_container_ip_is_none() -> None:
    client = mock.Mock()
    with (
        mock.patch("pytest_pg.utils.is_wsl", return_value=True),
        mock.patch("pytest_pg.utils.container_ip", return_value=None),
        mock.patch("pytest_pg.utils.is_tcp_reachable") as tcp_reachable,
        mock.patch("pytest_pg.utils.is_pg_ready") as ready,
    ):
        assert resolve_endpoint(
            docker_host=None,
            docker_client=client,
            container_id="cid",
            expected_cluster_name="pytest-pg-test",
            fallback_host=LOCALHOST,
            fallback_port=54321,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=PASSWORD,
            container_port=PG_PORT,
        ) == (LOCALHOST, 54321)
    tcp_reachable.assert_not_called()
    ready.assert_not_called()


@pytest.mark.parametrize(
    "error",
    [docker.errors.DockerException("boom"), OSError("socket broken")],
)
def test_resolve_endpoint_falls_back_on_container_ip_error(error: Exception) -> None:
    client = mock.Mock()
    with (
        mock.patch("pytest_pg.utils.is_wsl", return_value=True),
        mock.patch("pytest_pg.utils.container_ip", side_effect=error),
        mock.patch("pytest_pg.utils.is_tcp_reachable") as tcp_reachable,
        mock.patch("pytest_pg.utils.is_pg_ready") as ready,
    ):
        assert resolve_endpoint(
            docker_host=None,
            docker_client=client,
            container_id="cid",
            expected_cluster_name="pytest-pg-test",
            fallback_host=LOCALHOST,
            fallback_port=54321,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=PASSWORD,
            container_port=PG_PORT,
        ) == (LOCALHOST, 54321)
    tcp_reachable.assert_not_called()
    ready.assert_not_called()


def test_resolve_endpoint_falls_back_when_container_ip_unreachable() -> None:
    client = mock.Mock()
    with (
        mock.patch("pytest_pg.utils.is_wsl", return_value=True),
        mock.patch("pytest_pg.utils.container_ip", return_value="172.17.0.2"),
        mock.patch("pytest_pg.utils.is_tcp_reachable", return_value=False),
        mock.patch("pytest_pg.utils.is_pg_ready") as ready,
    ):
        assert resolve_endpoint(
            docker_host=None,
            docker_client=client,
            container_id="cid",
            expected_cluster_name="pytest-pg-test",
            fallback_host=LOCALHOST,
            fallback_port=54321,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=PASSWORD,
            container_port=PG_PORT,
        ) == (LOCALHOST, 54321)
    ready.assert_not_called()


def test_resolve_endpoint_falls_back_when_pg_not_ready_on_container_ip() -> None:
    client = mock.Mock()
    with (
        mock.patch("pytest_pg.utils.is_wsl", return_value=True),
        mock.patch("pytest_pg.utils.container_ip", return_value="172.17.0.2"),
        mock.patch("pytest_pg.utils.is_tcp_reachable", return_value=True),
        mock.patch("pytest_pg.utils.is_pg_ready", return_value=False),
    ):
        assert resolve_endpoint(
            docker_host=None,
            docker_client=client,
            container_id="cid",
            expected_cluster_name="pytest-pg-test",
            fallback_host=LOCALHOST,
            fallback_port=54321,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=PASSWORD,
            container_port=PG_PORT,
        ) == (LOCALHOST, 54321)


def test_run_pg_hands_out_the_resolved_endpoint() -> None:
    client = mock.Mock()
    client.create_container.return_value = {"Id": "cid-123"}

    with (
        mock.patch("pytest_pg.fixtures.resolve_docker_host", return_value="unix:///var/run/docker.sock"),
        mock.patch("pytest_pg.fixtures.docker.APIClient", return_value=client),
        mock.patch("pytest_pg.fixtures.colima_vm_address", return_value=None),
        mock.patch("pytest_pg.fixtures.published_port", return_value=54321),
        mock.patch("pytest_pg.fixtures.is_pg_ready", return_value=True),
        mock.patch("pytest_pg.fixtures.resolve_endpoint", return_value=("172.17.0.2", PG_PORT)) as mock_resolve,
        run_pg("postgres:17") as pg_instance,
    ):
        create_kwargs = client.create_container.call_args.kwargs
        password = create_kwargs["environment"]["POSTGRES_PASSWORD"]
        assert pg_instance == PG(
            host="172.17.0.2",
            port=PG_PORT,
            user=DEFAULT_PG_USER,
            password=password,
            database=DEFAULT_PG_DATABASE,
        )

    container_name = create_kwargs["name"]
    assert container_name.startswith("pytest-pg-")
    assert f"-c cluster_name={container_name}" in create_kwargs["command"]
    mock_resolve.assert_called_once_with(
        docker_host="unix:///var/run/docker.sock",
        docker_client=client,
        container_id="cid-123",
        expected_cluster_name=container_name,
        fallback_host=LOCALHOST,
        fallback_port=54321,
        database=DEFAULT_PG_DATABASE,
        user=DEFAULT_PG_USER,
        password=password,
        vm_address=None,
        container_port=PG_PORT,
    )
    client.remove_container.assert_called_once_with("cid-123", v=True, force=True)


def test_run_pg_does_not_need_the_local_port_when_the_direct_address_answers() -> None:
    client = mock.Mock()
    client.create_container.return_value = {"Id": "cid-123"}

    with (
        mock.patch("pytest_pg.fixtures.resolve_docker_host", return_value="unix:///colima/default/docker.sock"),
        mock.patch("pytest_pg.fixtures.docker.APIClient", return_value=client),
        mock.patch("pytest_pg.fixtures.colima_vm_address", return_value=VM_ADDRESS),
        mock.patch("pytest_pg.fixtures.published_port", return_value=54321),
        mock.patch("pytest_pg.fixtures.is_pg_ready", return_value=False),
        mock.patch(
            "pytest_pg.fixtures.resolve_endpoint",
            side_effect=[(LOCALHOST, 54321), (VM_ADDRESS, 54322)],
        ),
        run_pg("postgres:17", ready_timeout=5) as pg,
    ):
        assert (pg.host, pg.port) == (VM_ADDRESS, 54322)


@pytest.fixture
def colima_socket(tmp_path: pathlib.Path) -> Generator[str, None, None]:
    profile_dir = tmp_path / "work"
    profile_dir.mkdir()
    (profile_dir / "colima.yaml").touch()
    colima_vm_address.cache_clear()
    with mock.patch("pytest_pg.utils.sys.platform", "darwin"):
        yield f"unix://{profile_dir}/docker.sock"
    colima_vm_address.cache_clear()


def _colima_list(stdout: str) -> Any:
    completed = subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")
    return mock.patch("pytest_pg.utils.subprocess.run", return_value=completed)


def test_colima_vm_address_asks_colima_once_about_the_profile_of_the_socket(colima_socket: str) -> None:
    with _colima_list(f'{{"name":"work","status":"Running","address":"{VM_ADDRESS}"}}\n') as run:
        assert colima_vm_address(colima_socket) == VM_ADDRESS
        assert colima_vm_address(colima_socket) == VM_ADDRESS
    run.assert_called_once()
    assert run.call_args.args[0] == ["colima", "list", "work", "--json"]


def test_colima_vm_address_follows_a_symlink_to_the_socket(colima_socket: str, tmp_path: pathlib.Path) -> None:
    link = tmp_path / "docker.sock"
    link.symlink_to(colima_socket.removeprefix("unix://"))
    with _colima_list(f'{{"address":"{VM_ADDRESS}"}}'):
        assert colima_vm_address(f"unix://{link}") == VM_ADDRESS


@pytest.mark.parametrize("stdout", ['{"name":"work","status":"Running"}', "", "not json"])
def test_colima_vm_address_is_none_when_colima_reports_none(colima_socket: str, stdout: str) -> None:
    with _colima_list(stdout):
        assert colima_vm_address(colima_socket) is None


@pytest.mark.parametrize(
    "error",
    [
        FileNotFoundError("colima"),
        subprocess.CalledProcessError(returncode=1, cmd=["colima"]),
        subprocess.TimeoutExpired(cmd=["colima"], timeout=5),
    ],
)
def test_colima_vm_address_is_none_when_colima_fails(colima_socket: str, error: Exception) -> None:
    with mock.patch("pytest_pg.utils.subprocess.run", side_effect=error):
        assert colima_vm_address(colima_socket) is None


@pytest.mark.parametrize("docker_host", [None, "tcp://remote:2375", "unix:///var/run/docker.sock"])
def test_colima_vm_address_does_not_ask_colima_about_other_daemons(colima_socket: str, docker_host: str | None) -> None:
    with mock.patch("pytest_pg.utils.subprocess.run") as run:
        assert colima_vm_address(docker_host) is None
    run.assert_not_called()


def test_colima_vm_address_does_not_ask_colima_outside_macos(colima_socket: str) -> None:
    with (
        mock.patch("pytest_pg.utils.sys.platform", "linux"),
        mock.patch("pytest_pg.utils.subprocess.run") as run,
    ):
        assert colima_vm_address(colima_socket) is None
    run.assert_not_called()


@pytest.mark.parametrize(
    ("tcp_reachable", "pg_ready", "expected"),
    [
        (True, True, (VM_ADDRESS, 54322)),
        (True, False, (LOCALHOST, 54321)),
        (False, True, (LOCALHOST, 54321)),
    ],
)
def test_resolve_endpoint_uses_the_vm_address_only_when_verified(
    tcp_reachable: bool, pg_ready: bool, expected: tuple[str, int]
) -> None:
    client = mock.Mock()
    client.inspect_container.return_value = {
        "NetworkSettings": {"Ports": {"5432/tcp": [{"HostIp": VM_ADDRESS, "HostPort": "54322"}]}}
    }
    with (
        mock.patch("pytest_pg.utils.is_tcp_reachable", return_value=tcp_reachable),
        mock.patch("pytest_pg.utils.is_pg_ready", return_value=pg_ready) as is_ready,
    ):
        assert (
            resolve_endpoint(
                docker_host="unix:///Users/me/.colima/default/docker.sock",
                docker_client=client,
                container_id="cid",
                expected_cluster_name="pytest-pg-test",
                fallback_host=LOCALHOST,
                fallback_port=54321,
                database=DEFAULT_PG_DATABASE,
                user=DEFAULT_PG_USER,
                password=PASSWORD,
                vm_address=VM_ADDRESS,
                container_port=PG_PORT,
            )
            == expected
        )
    if tcp_reachable:
        assert is_ready.call_args.kwargs["expected_cluster_name"] == "pytest-pg-test"


def test_run_pg_starts_again_without_a_vm_address_docker_cannot_bind() -> None:
    client = mock.Mock()
    client.create_container.side_effect = [{"Id": "cid-1"}, {"Id": "cid-2"}]
    client.start.side_effect = [docker.errors.APIError("cannot assign requested address"), None]
    client.inspect_container.return_value = {
        "NetworkSettings": {"Ports": {"5432/tcp": [{"HostIp": LOCALHOST, "HostPort": "54321"}]}}
    }

    with (
        mock.patch("pytest_pg.fixtures.resolve_docker_host", return_value="unix:///colima/default/docker.sock"),
        mock.patch("pytest_pg.fixtures.docker.APIClient", return_value=client),
        mock.patch("pytest_pg.fixtures.colima_vm_address", return_value=VM_ADDRESS),
        mock.patch("pytest_pg.fixtures.is_pg_ready", return_value=True),
        run_pg("postgres:17") as pg_instance,
    ):
        assert (pg_instance.host, pg_instance.port) == (LOCALHOST, 54321)
        client.remove_container.assert_called_once_with("cid-1", v=True, force=True)

    assert [call.kwargs["port_bindings"] for call in client.create_host_config.call_args_list] == [
        {PG_PORT: [(LOCALHOST, None), (VM_ADDRESS, None)]},
        {PG_PORT: [(LOCALHOST, None)]},
    ]
    assert client.remove_container.call_args_list[1:] == [mock.call("cid-2", v=True, force=True)]


def test_run_pg_connects_through_the_colima_vm() -> None:
    vm_address = colima_vm_address(resolve_docker_host())
    if vm_address is None:
        pytest.skip("needs colima with `network.address: true`")
    with run_pg("postgres:17") as pg:
        assert pg.host == vm_address
        assert is_pg_ready(
            host=pg.host,
            port=pg.port,
            database=pg.database,
            user=pg.user,
            password=pg.password,
        )


@pytest.mark.skipif(sys.platform != "linux", reason="needs a second loopback address")
def test_run_pg_connects_through_a_second_address() -> None:
    # Stands in for the address of a colima VM, which CI does not have.
    with mock.patch("pytest_pg.fixtures.colima_vm_address", return_value="127.0.0.2"), run_pg("postgres:17") as pg:
        assert pg.host == "127.0.0.2"
        assert is_pg_ready(
            host=pg.host,
            port=pg.port,
            database=pg.database,
            user=pg.user,
            password=pg.password,
        )


def test_run_pg_falls_back_when_docker_cannot_bind_the_vm_address() -> None:
    unassigned_address = "192.0.2.1"
    with (
        mock.patch("pytest_pg.fixtures.colima_vm_address", return_value=unassigned_address),
        run_pg("postgres:17") as pg,
    ):
        assert pg.host == LOCALHOST
        assert is_pg_ready(
            host=pg.host,
            port=pg.port,
            database=pg.database,
            user=pg.user,
            password=pg.password,
        )
