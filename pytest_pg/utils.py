import asyncio
import os
import shutil
import socket
import subprocess
import sys
from typing import Any, Protocol

import docker


class IsReadyFunc(Protocol):
    def __call__(
        self,
        *,
        host: str,
        port: int,
        database: str,
        user: str,
        password: str,
    ) -> bool: ...


def _try_get_is_postgres_ready_based_on_psycopg2() -> IsReadyFunc | None:
    try:
        # noinspection PyPackageRequirements
        import psycopg2

        def _is_postgres_ready(**params: Any) -> bool:
            try:
                with psycopg2.connect(**params, connect_timeout=5):
                    return True
            except psycopg2.OperationalError:
                return False

        return _is_postgres_ready
    except ImportError:
        return None


def _try_get_is_postgres_ready_based_on_psycopg3() -> IsReadyFunc | None:
    try:
        import psycopg  # pyright: ignore[reportMissingImports]

        def _is_postgres_ready(**params: Any) -> bool:
            try:
                params.pop("database")
                with psycopg.connect(**params, connect_timeout=5):
                    return True
            except psycopg.OperationalError:
                return False

        return _is_postgres_ready
    except ImportError:
        return None


def _try_get_is_postgres_ready_based_on_asyncpg() -> IsReadyFunc | None:
    try:
        # noinspection PyPackageRequirements
        import asyncpg  # pyright: ignore[reportMissingImports]

        def _is_postgres_ready(**params: Any) -> bool:
            async def _is_postgres_ready_async() -> bool:
                try:
                    connection = await asyncpg.connect(**params, timeout=5.0)
                    await connection.close()
                    return True
                except (asyncpg.exceptions.PostgresError, OSError):
                    return False

            return asyncio.run(_is_postgres_ready_async())

        return _is_postgres_ready

    except ImportError:
        return None


def _get_dummy_is_postgresql_ready() -> IsReadyFunc:
    def _is_postgres_ready(**_: Any) -> bool:
        return True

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
    network_settings = docker_client.inspect_container(container_id).get("NetworkSettings") or {}
    ip_address = network_settings.get("IPAddress")
    if isinstance(ip_address, str) and ip_address:
        return ip_address
    networks = network_settings.get("Networks") or {}
    for network in networks.values():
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


def resolve_endpoint(
    *,
    docker_host: str | None,
    docker_client: docker.APIClient,
    container_id: str,
    fallback_host: str,
    fallback_port: int,
    database: str,
    user: str,
    password: str,
    container_port: int = 5432,
) -> tuple[str, int]:
    # Bridge container IPs are only directly routable from the host on Linux
    # (on macOS/Windows Docker runs inside a VM), and only for a local daemon.
    if sys.platform != "linux" or (docker_host is not None and not docker_host.startswith("unix://")):
        return fallback_host, fallback_port

    ip = container_ip(docker_client, container_id)
    if (
        ip is not None
        and is_tcp_reachable(ip, container_port)
        and is_pg_ready(
            host=ip,
            port=container_port,
            database=database,
            user=user,
            password=password,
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
