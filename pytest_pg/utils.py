import asyncio
import os
import platform
import shutil
import socket
import subprocess
from typing import Any, Protocol

import docker
import docker.errors


class IsReadyFunc(Protocol):
    def __call__(
        self,
        *,
        host: str,
        port: int,
        database: str,
        user: str,
        password: str,
        expected_cluster_name: str | None = None,
    ) -> bool: ...


def _try_get_is_postgres_ready_based_on_psycopg2() -> IsReadyFunc | None:
    try:
        # noinspection PyPackageRequirements
        import psycopg2

        def _is_postgres_ready(*, expected_cluster_name: str | None = None, **params: Any) -> bool:
            try:
                connection = psycopg2.connect(**params, connect_timeout=5)
                try:
                    if expected_cluster_name is not None:
                        with connection.cursor() as cursor:
                            cursor.execute("SHOW cluster_name")
                            row = cursor.fetchone()
                            return bool(row and row[0] == expected_cluster_name)
                    return True
                finally:
                    connection.close()
            except psycopg2.Error:
                return False

        return _is_postgres_ready
    except ImportError:
        return None


def _try_get_is_postgres_ready_based_on_psycopg3() -> IsReadyFunc | None:
    try:
        import psycopg  # pyright: ignore[reportMissingImports]

        def _is_postgres_ready(*, expected_cluster_name: str | None = None, **params: Any) -> bool:
            try:
                params["dbname"] = params.pop("database")
                with psycopg.connect(**params, connect_timeout=5) as connection:
                    if expected_cluster_name is not None:
                        row = connection.execute("SHOW cluster_name").fetchone()
                        return bool(row and row[0] == expected_cluster_name)
                    return True
            except psycopg.Error:
                return False

        return _is_postgres_ready
    except ImportError:
        return None


def _try_get_is_postgres_ready_based_on_asyncpg() -> IsReadyFunc | None:
    try:
        # noinspection PyPackageRequirements
        import asyncpg  # pyright: ignore[reportMissingImports]

        def _is_postgres_ready(*, expected_cluster_name: str | None = None, **params: Any) -> bool:
            async def _is_postgres_ready_async() -> bool:
                try:
                    connection = await asyncpg.connect(**params, timeout=5, command_timeout=5)
                    try:
                        if expected_cluster_name is not None:
                            cluster_name = await connection.fetchval("SHOW cluster_name")
                            return cluster_name == expected_cluster_name
                        return True
                    finally:
                        await connection.close(timeout=5)
                except (
                    asyncpg.exceptions.PostgresError,
                    asyncpg.exceptions.InterfaceError,
                    asyncpg.exceptions.InternalClientError,
                    OSError,
                    asyncio.TimeoutError,
                ):
                    return False

            return asyncio.run(_is_postgres_ready_async())

        return _is_postgres_ready

    except ImportError:
        return None


def _get_dummy_is_postgresql_ready() -> IsReadyFunc:
    def _is_postgres_ready(*, expected_cluster_name: str | None = None, **_: Any) -> bool:
        return expected_cluster_name is None

    return _is_postgres_ready


is_pg_ready = (
    _try_get_is_postgres_ready_based_on_asyncpg()
    or _try_get_is_postgres_ready_based_on_psycopg2()
    or _try_get_is_postgres_ready_based_on_psycopg3()
    or _get_dummy_is_postgresql_ready()
)


def published_port(docker_client: docker.APIClient, container_id: str, container_port: int = 5432) -> int:
    """The host port Docker bound the container's port to."""
    ports = docker_client.inspect_container(container_id)["NetworkSettings"]["Ports"]
    bindings = ports.get(f"{container_port}/tcp") or []
    if not bindings:
        raise RuntimeError(f"Container {container_id} published no host port for {container_port}/tcp")
    return int(bindings[0]["HostPort"])


def container_ip(docker_client: docker.APIClient, container_id: str) -> str | None:
    """The container's bridge IP address, if Docker assigned one."""
    network_settings = docker_client.inspect_container(container_id).get("NetworkSettings")
    if not isinstance(network_settings, dict):
        return None
    ip_address = network_settings.get("IPAddress")
    if isinstance(ip_address, str) and ip_address:
        return ip_address
    networks = network_settings.get("Networks")
    if not isinstance(networks, dict):
        return None
    for network in networks.values():
        if not isinstance(network, dict):
            continue
        net_ip = network.get("IPAddress")
        if isinstance(net_ip, str) and net_ip:
            return net_ip
    return None


def is_tcp_reachable(host: str, port: int, timeout: float = 0.1) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def is_wsl() -> bool:
    # Microsoft names its kernels like "6.6.87.2-microsoft-standard-WSL2".
    return "microsoft" in platform.release().lower()


def resolve_endpoint(
    *,
    docker_host: str | None,
    docker_client: docker.APIClient,
    container_id: str,
    expected_cluster_name: str,
    fallback_host: str,
    fallback_port: int,
    database: str,
    user: str,
    password: str,
    container_port: int = 5432,
) -> tuple[str, int]:
    # docker-proxy is slow enough to matter only under WSL: on other Linux machines, CI included, going
    # around it saves a few percent of a test run, which is not worth handing out an unusual address.
    if not is_wsl() or (
        docker_host is not None and not docker_host.strip().lower().startswith(("unix://", "http+unix://"))
    ):
        return fallback_host, fallback_port

    try:
        ip = container_ip(docker_client, container_id)
    except (docker.errors.DockerException, OSError):
        return fallback_host, fallback_port

    if (
        ip is not None
        and is_tcp_reachable(ip, container_port)
        and is_pg_ready(
            host=ip,
            port=container_port,
            database=database,
            user=user,
            password=password,
            expected_cluster_name=expected_cluster_name,
        )
    ):
        return ip, container_port

    return fallback_host, fallback_port


def resolve_docker_host() -> str | None:
    # The `docker` Python SDK doesn't read `docker context` like the CLI does.
    # Hand DOCKER_HOST to it from the active context so non-default setups
    # (Colima, custom contexts) work without the user exporting it manually.
    # No-op when the docker CLI is missing or DOCKER_HOST is already set.
    host = os.environ.get("DOCKER_HOST")
    if host:
        return host
    if shutil.which("docker") is None:
        return None
    try:
        result = subprocess.run(
            ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() or None


def resolve_image(name: str, version: str) -> str:
    return f"{name}:{version}"
