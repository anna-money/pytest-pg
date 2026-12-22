import asyncio
import subprocess
import sys
import types
from typing import Any
from unittest import mock

import asyncpg.exceptions
import docker.errors
import pytest

import pytest_pg
from pytest_pg.fixtures import (
    DEFAULT_PG_DATABASE,
    DEFAULT_PG_PASSWORD,
    DEFAULT_PG_USER,
    LOCALHOST,
    PG,
    PG_PORT,
    pg,
    pg_14,
    pg_15,
    pg_16,
    pg_17,
    pg_18,
    run_pg,
)
from pytest_pg.utils import (
    _get_dummy_is_postgresql_ready,  # pyright: ignore[reportPrivateUsage]
    _try_get_is_postgres_ready_based_on_psycopg2,  # pyright: ignore[reportPrivateUsage]
    _try_get_is_postgres_ready_based_on_psycopg3,  # pyright: ignore[reportPrivateUsage]
    container_ip,
    is_pg_ready,
    is_tcp_reachable,
    published_port,
    resolve_docker_host,
    resolve_endpoint,
    resolve_image,
)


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

    assert published_port(client, "container-id") == 54321


def test_published_port_fails_loudly_when_nothing_was_bound() -> None:
    client = mock.Mock()
    client.inspect_container.return_value = {"NetworkSettings": {"Ports": {"5432/tcp": None}}}

    with pytest.raises(RuntimeError):
        published_port(client, "container-id")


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
            password=DEFAULT_PG_PASSWORD,
        )
        is True
    )
    assert (
        dummy(
            host="172.17.0.2",
            port=PG_PORT,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=DEFAULT_PG_PASSWORD,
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
                password=DEFAULT_PG_PASSWORD,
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
                password=DEFAULT_PG_PASSWORD,
                expected_cluster_name="pytest-pg-test",
            )
            is expected
        )
    connect.assert_awaited_once_with(
        host="172.17.0.2",
        port=PG_PORT,
        database=DEFAULT_PG_DATABASE,
        user=DEFAULT_PG_USER,
        password=DEFAULT_PG_PASSWORD,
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
                password=DEFAULT_PG_PASSWORD,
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
                password=DEFAULT_PG_PASSWORD,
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
            password=DEFAULT_PG_PASSWORD,
            expected_cluster_name="pytest-pg-test",
        )
        is expected
    )
    fake_psycopg2.connect.assert_called_once_with(
        host="172.17.0.2",
        port=PG_PORT,
        database=DEFAULT_PG_DATABASE,
        user=DEFAULT_PG_USER,
        password=DEFAULT_PG_PASSWORD,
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
            password=DEFAULT_PG_PASSWORD,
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
            password=DEFAULT_PG_PASSWORD,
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
            password=DEFAULT_PG_PASSWORD,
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
            password=DEFAULT_PG_PASSWORD,
            expected_cluster_name="pytest-pg-test",
        )
        is expected
    )
    fake_psycopg.connect.assert_called_once_with(
        host="172.17.0.2",
        port=PG_PORT,
        dbname=DEFAULT_PG_DATABASE,
        user=DEFAULT_PG_USER,
        password=DEFAULT_PG_PASSWORD,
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
            password=DEFAULT_PG_PASSWORD,
        )
        is True
    )
    fake_psycopg.connect.assert_called_once_with(
        host=LOCALHOST,
        port=54321,
        dbname=DEFAULT_PG_DATABASE,
        user=DEFAULT_PG_USER,
        password=DEFAULT_PG_PASSWORD,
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
            password=DEFAULT_PG_PASSWORD,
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
            password=DEFAULT_PG_PASSWORD,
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
        mock.patch("pytest_pg.utils.sys.platform", "linux"),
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
            password=DEFAULT_PG_PASSWORD,
            container_port=PG_PORT,
        ) == ("172.17.0.2", PG_PORT)
    get_ip.assert_called_once_with(client, "cid")
    tcp_reachable.assert_called_once_with("172.17.0.2", PG_PORT)
    pg_ready.assert_called_once_with(
        host="172.17.0.2",
        port=PG_PORT,
        database=DEFAULT_PG_DATABASE,
        user=DEFAULT_PG_USER,
        password=DEFAULT_PG_PASSWORD,
        expected_cluster_name="pytest-pg-test",
    )


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_resolve_endpoint_skips_container_ip_on_non_linux(platform: str) -> None:
    client = mock.Mock()
    with (
        mock.patch("pytest_pg.utils.sys.platform", platform),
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
            password=DEFAULT_PG_PASSWORD,
            container_port=PG_PORT,
        ) == (LOCALHOST, 54321)
    get_ip.assert_not_called()


@pytest.mark.parametrize("docker_host", ["tcp://remote:2375", "ssh://user@remote"])
def test_resolve_endpoint_skips_container_ip_for_remote_docker_host(docker_host: str) -> None:
    client = mock.Mock()
    with (
        mock.patch("pytest_pg.utils.sys.platform", "linux"),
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
            password=DEFAULT_PG_PASSWORD,
            container_port=PG_PORT,
        ) == (LOCALHOST, 54321)
    get_ip.assert_not_called()


def test_resolve_endpoint_falls_back_when_container_ip_is_none() -> None:
    client = mock.Mock()
    with (
        mock.patch("pytest_pg.utils.sys.platform", "linux"),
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
            password=DEFAULT_PG_PASSWORD,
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
        mock.patch("pytest_pg.utils.sys.platform", "linux"),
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
            password=DEFAULT_PG_PASSWORD,
            container_port=PG_PORT,
        ) == (LOCALHOST, 54321)
    tcp_reachable.assert_not_called()
    ready.assert_not_called()


def test_resolve_endpoint_falls_back_when_container_ip_unreachable() -> None:
    client = mock.Mock()
    with (
        mock.patch("pytest_pg.utils.sys.platform", "linux"),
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
            password=DEFAULT_PG_PASSWORD,
            container_port=PG_PORT,
        ) == (LOCALHOST, 54321)
    ready.assert_not_called()


def test_resolve_endpoint_falls_back_when_pg_not_ready_on_container_ip() -> None:
    client = mock.Mock()
    with (
        mock.patch("pytest_pg.utils.sys.platform", "linux"),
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
            password=DEFAULT_PG_PASSWORD,
            container_port=PG_PORT,
        ) == (LOCALHOST, 54321)


def test_pytest_addoption_registers_pg_direct_container_ip() -> None:
    parser = mock.Mock()
    pytest_pg.pytest_addoption(parser)

    addini_calls = {call.args[0]: call.kwargs for call in parser.addini.call_args_list}
    assert "pg_direct_container_ip" in addini_calls
    assert addini_calls["pg_direct_container_ip"]["type"] == "bool"
    assert addini_calls["pg_direct_container_ip"]["default"] is True


def test_run_pg_calls_resolve_endpoint_when_direct_container_ip_enabled() -> None:
    client = mock.Mock()
    client.create_container.return_value = {"Id": "cid-123"}

    with (
        mock.patch("pytest_pg.fixtures.resolve_docker_host", return_value="unix:///var/run/docker.sock"),
        mock.patch("pytest_pg.fixtures.docker.APIClient", return_value=client),
        mock.patch("pytest_pg.fixtures.published_port", return_value=54321),
        mock.patch("pytest_pg.fixtures.is_pg_ready", return_value=True),
        mock.patch("pytest_pg.fixtures.resolve_endpoint", return_value=("172.17.0.2", PG_PORT)) as mock_resolve,
        run_pg("postgres:17", direct_container_ip=True) as pg_instance,
    ):
        assert pg_instance == PG(
            host="172.17.0.2",
            port=PG_PORT,
            user=DEFAULT_PG_USER,
            password=DEFAULT_PG_PASSWORD,
            database=DEFAULT_PG_DATABASE,
        )

    create_kwargs = client.create_container.call_args.kwargs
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
        password=DEFAULT_PG_PASSWORD,
        container_port=PG_PORT,
    )
    client.remove_container.assert_called_once_with("cid-123", v=True, force=True)


def test_run_pg_skips_resolve_endpoint_when_direct_container_ip_disabled() -> None:
    client = mock.Mock()
    client.create_container.return_value = {"Id": "cid-456"}

    with (
        mock.patch("pytest_pg.fixtures.resolve_docker_host", return_value="unix:///var/run/docker.sock"),
        mock.patch("pytest_pg.fixtures.docker.APIClient", return_value=client),
        mock.patch("pytest_pg.fixtures.published_port", return_value=54321),
        mock.patch("pytest_pg.fixtures.is_pg_ready", return_value=True),
        mock.patch("pytest_pg.fixtures.resolve_endpoint") as mock_resolve,
        run_pg("postgres:17", direct_container_ip=False) as pg_instance,
    ):
        assert pg_instance == PG(
            host=LOCALHOST,
            port=54321,
            user=DEFAULT_PG_USER,
            password=DEFAULT_PG_PASSWORD,
            database=DEFAULT_PG_DATABASE,
        )

    mock_resolve.assert_not_called()
    client.remove_container.assert_called_once_with("cid-456", v=True, force=True)


@pytest.mark.parametrize(
    ("fixture_def", "expected_tag"),
    [
        (pg, "latest"),
        (pg_14, "14"),
        (pg_15, "15"),
        (pg_16, "16"),
        (pg_17, "17"),
        (pg_18, "18"),
    ],
)
@pytest.mark.parametrize("direct_container_ip", [True, False])
def test_pg_fixtures_forward_direct_container_ip_ini(
    fixture_def: Any,
    expected_tag: str,
    direct_container_ip: bool,
) -> None:
    expected_pg = PG(
        host=LOCALHOST,
        port=54321,
        user=DEFAULT_PG_USER,
        password=DEFAULT_PG_PASSWORD,
        database=DEFAULT_PG_DATABASE,
    )
    pytestconfig = mock.Mock()
    pytestconfig.getini.side_effect = lambda name: (
        "postgres" if name == "pg_docker_image_name" else direct_container_ip
    )

    cm = mock.MagicMock()
    cm.__enter__.return_value = expected_pg
    with mock.patch("pytest_pg.fixtures.run_pg", return_value=cm) as mock_run_pg:
        gen = fixture_def.__wrapped__(pytestconfig)
        assert next(gen) == expected_pg
        with pytest.raises(StopIteration):
            next(gen)

    mock_run_pg.assert_called_once_with(f"postgres:{expected_tag}", direct_container_ip=direct_container_ip)
