import subprocess
from typing import Any
from unittest import mock

import pytest

from pytest_pg.fixtures import DEFAULT_PG_DATABASE, DEFAULT_PG_PASSWORD, DEFAULT_PG_USER, LOCALHOST, PG_PORT
from pytest_pg.utils import (
    container_ip,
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


def test_is_tcp_reachable_returns_true_on_connect() -> None:
    conn = mock.MagicMock()
    with mock.patch("pytest_pg.utils.socket.create_connection", return_value=conn) as create_conn:
        assert is_tcp_reachable("172.17.0.2", 5432, timeout=0.1) is True
    create_conn.assert_called_once_with(("172.17.0.2", 5432), timeout=0.1)


def test_is_tcp_reachable_returns_false_on_os_error() -> None:
    with mock.patch("pytest_pg.utils.socket.create_connection", side_effect=OSError("unreachable")):
        assert is_tcp_reachable("172.17.0.2", 5432, timeout=0.1) is False


@pytest.mark.parametrize("docker_host", [None, "unix:///var/run/docker.sock"])
def test_resolve_endpoint_prefers_reachable_container_ip(docker_host: str | None) -> None:
    client = mock.Mock()
    with (
        mock.patch("pytest_pg.utils.sys.platform", "linux"),
        mock.patch("pytest_pg.utils.container_ip", return_value="172.17.0.2"),
        mock.patch("pytest_pg.utils.is_tcp_reachable", return_value=True),
        mock.patch("pytest_pg.utils.is_pg_ready", return_value=True),
    ):
        assert resolve_endpoint(
            docker_host=docker_host,
            docker_client=client,
            container_id="cid",
            fallback_host=LOCALHOST,
            fallback_port=54321,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=DEFAULT_PG_PASSWORD,
            container_port=PG_PORT,
        ) == ("172.17.0.2", PG_PORT)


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
            fallback_host=LOCALHOST,
            fallback_port=54321,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=DEFAULT_PG_PASSWORD,
            container_port=PG_PORT,
        ) == (LOCALHOST, 54321)
    get_ip.assert_not_called()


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
            fallback_host=LOCALHOST,
            fallback_port=54321,
            database=DEFAULT_PG_DATABASE,
            user=DEFAULT_PG_USER,
            password=DEFAULT_PG_PASSWORD,
            container_port=PG_PORT,
        ) == (LOCALHOST, 54321)
