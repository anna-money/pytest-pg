import asyncio
import functools
import json
import logging
import os
import pathlib
import platform
import shutil
import socket
import subprocess
import sys
from typing import Any, Protocol

import docker
import docker.errors

logger = logging.getLogger(__name__)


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


def published_port(docker_client: docker.APIClient, container_id: str, host_ip: str, container_port: int = 5432) -> int:
    """The port Docker bound the container's port to on the given host address."""
    ports = docker_client.inspect_container(container_id)["NetworkSettings"]["Ports"]
    for binding in ports.get(f"{container_port}/tcp") or []:
        if binding["HostIp"] == host_ip:
            return int(binding["HostPort"])
    raise RuntimeError(f"Container {container_id} published no port on {host_ip} for {container_port}/tcp")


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


@functools.cache
def colima_vm_address(docker_host: str | None) -> str | None:
    """The address of the colima VM the Docker daemon runs in, if the Mac can reach it directly.

    A port published on 127.0.0.1 is forwarded into the VM over SSH, one on this address is not.
    """
    if sys.platform != "darwin" or docker_host is None or not docker_host.startswith("unix://"):
        return None
    # The socket lies in the directory of the colima profile, next to its config.
    profile_dir = pathlib.Path(docker_host.removeprefix("unix://")).resolve().parent
    if not (profile_dir / "colima.yaml").is_file():
        return None
    try:
        result = subprocess.run(
            ["colima", "list", profile_dir.name, "--json"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        address = json.loads(result.stdout).get("address")
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        logger.info("Cannot get the address of the colima VM: %s", error)
        return None
    if not address:
        logger.info("The colima VM has no address, set `network.address: true` in its config for faster connections")
        return None
    return address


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
    vm_address: str | None = None,
    container_port: int = 5432,
) -> tuple[str, int]:
    fallback = fallback_host, fallback_port
    is_local_daemon = docker_host is None or docker_host.strip().lower().startswith(("unix://", "http+unix://"))

    try:
        if vm_address is not None:
            host, port = vm_address, published_port(docker_client, container_id, vm_address, container_port)
        # docker-proxy is slow enough to matter only under WSL: on other Linux machines, CI included, going
        # around it saves a few percent of a test run, which is not worth handing out an unusual address.
        elif is_wsl() and is_local_daemon:
            host, port = container_ip(docker_client, container_id), container_port
        else:
            return fallback
    except (docker.errors.DockerException, OSError, RuntimeError) as error:
        logger.info("Connecting through %s:%s: %s", *fallback, error)
        return fallback

    if (
        host is not None
        and is_tcp_reachable(host, port)
        and is_pg_ready(
            host=host,
            port=port,
            database=database,
            user=user,
            password=password,
            expected_cluster_name=expected_cluster_name,
        )
    ):
        logger.info("Connecting directly to %s:%s", host, port)
        return host, port

    logger.info("Connecting through %s:%s, %s:%s does not answer", *fallback, host, port)
    return fallback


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
