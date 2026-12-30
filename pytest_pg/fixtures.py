import contextlib
import dataclasses
import logging
import time
import uuid
from collections.abc import Generator

import docker
import docker.errors
import pytest

from . import settings
from .utils import (
    colima_vm_address,
    is_pg_ready,
    published_port,
    resolve_docker_host,
    resolve_endpoint,
    resolve_image,
)

logger = logging.getLogger(__name__)

LOCALHOST = "127.0.0.1"
PG_PORT = 5432
DEFAULT_PG_USER = "postgres"
DEFAULT_PG_DATABASE = "postgres"


@dataclasses.dataclass(frozen=True)
class PG:
    host: str
    port: int
    user: str
    password: str
    database: str


def _start_container(docker_client: docker.APIClient, image: str, name: str, password: str, host_ips: list[str]) -> str:
    postgresql_data_path = "/var/lib/postgresql/data"

    container_id = docker_client.create_container(
        image=image,
        name=name,
        ports=[PG_PORT],
        detach=True,
        host_config=docker_client.create_host_config(
            # No port of our own choosing: Docker picks one and binds it in the same breath. Choosing
            # it here would mean naming a port that is free *now* and asking Docker to take it a
            # moment later — and under `pytest -n auto` the moment is long enough for another worker
            # to be handed the same number, which fails the start with "address already in use".
            port_bindings={PG_PORT: [(host_ip, None) for host_ip in host_ips]},
            tmpfs=[postgresql_data_path],
        ),
        environment={
            "POSTGRES_PASSWORD": password,
            # Not scram-sha-256: it is slow by design and makes every connect take about twice as long.
            "POSTGRES_HOST_AUTH_METHOD": "md5",
            "PGDATA": postgresql_data_path,
            "POSTGRES_INITDB_ARGS": "--no-sync --auth-host=md5",
        },
        command=(
            "-c fsync=off -c full_page_writes=off -c synchronous_commit=off "
            f"-c bgwriter_lru_maxpages=0 -c jit=off -c cluster_name={name}"
        ),
    )["Id"]
    try:
        docker_client.start(container=container_id)
    except BaseException:
        _remove_container(docker_client, container_id)
        raise
    return container_id


def _remove_container(docker_client: docker.APIClient, container_id: str) -> None:
    # Force, and one call: a container that never started cannot be killed, and a teardown that
    # raises on that hides whatever went wrong with the start.
    docker_client.remove_container(container_id, v=True, force=True)


@contextlib.contextmanager
def run_pg(image: str, ready_timeout: float = 30.0) -> Generator[PG, None, None]:
    docker_host = resolve_docker_host()
    docker_client = docker.APIClient(base_url=docker_host, version="auto")
    try:
        docker_client.inspect_image(image)
    except docker.errors.ImageNotFound:
        docker_client.pull(image)

    container_name = f"pytest-pg-{uuid.uuid4()}"
    password = str(uuid.uuid4())

    vm_address = colima_vm_address(docker_host) if settings.direct_connection else None
    if vm_address is None:
        container_id = _start_container(docker_client, image, container_name, password, [LOCALHOST])
    else:
        try:
            container_id = _start_container(docker_client, image, container_name, password, [LOCALHOST, vm_address])
        except docker.errors.APIError as error:
            # Docker refuses to start a container on an address the VM does not have.
            logger.info("Cannot use the address of the colima VM: %s", error)
            vm_address = None
            container_id = _start_container(docker_client, image, container_name, password, [LOCALHOST])

    try:
        port = published_port(docker_client, container_id, LOCALHOST, PG_PORT)

        started_at = time.monotonic()

        while time.monotonic() - started_at < ready_timeout:
            is_local_port_ready = is_pg_ready(
                host=LOCALHOST,
                port=port,
                database=DEFAULT_PG_DATABASE,
                user=DEFAULT_PG_USER,
                password=password,
            )

            host, target_port = LOCALHOST, port
            # In every round: colima sometimes fails to forward a port of 127.0.0.1 and does not try again.
            if settings.direct_connection:
                host, target_port = resolve_endpoint(
                    docker_host=docker_host,
                    docker_client=docker_client,
                    container_id=container_id,
                    expected_cluster_name=container_name,
                    fallback_host=LOCALHOST,
                    fallback_port=port,
                    database=DEFAULT_PG_DATABASE,
                    user=DEFAULT_PG_USER,
                    password=password,
                    vm_address=vm_address,
                    container_port=PG_PORT,
                )

            if is_local_port_ready or host != LOCALHOST:
                break

            time.sleep(0.05)
        else:
            container_logs = docker_client.logs(container_id).decode()
            pytest.fail(f"Failed to start postgres using {image} in {ready_timeout} seconds: {container_logs}")

        # The password protects a throwaway database, so it is fine to show it for debugging.
        logger.info(
            "PostgreSQL is ready: postgresql://%s:%s@%s:%s/%s",
            DEFAULT_PG_USER,
            password,
            host,
            target_port,
            DEFAULT_PG_DATABASE,
        )

        yield PG(
            host=host,
            port=target_port,
            user=DEFAULT_PG_USER,
            password=password,
            database=DEFAULT_PG_DATABASE,
        )
    finally:
        _remove_container(docker_client, container_id)


@pytest.fixture(scope="session")
def pg(pytestconfig: pytest.Config) -> Generator[PG, None, None]:
    image = resolve_image(str(pytestconfig.getini("pg_docker_image_name")), str(pytestconfig.getini("pg_version")))
    with run_pg(image) as pg:
        yield pg


@pytest.fixture(scope="session")
def pg_14(pytestconfig: pytest.Config) -> Generator[PG, None, None]:
    with run_pg(resolve_image(str(pytestconfig.getini("pg_docker_image_name")), "14")) as pg:
        yield pg


@pytest.fixture(scope="session")
def pg_15(pytestconfig: pytest.Config) -> Generator[PG, None, None]:
    with run_pg(resolve_image(str(pytestconfig.getini("pg_docker_image_name")), "15")) as pg:
        yield pg


@pytest.fixture(scope="session")
def pg_16(pytestconfig: pytest.Config) -> Generator[PG, None, None]:
    with run_pg(resolve_image(str(pytestconfig.getini("pg_docker_image_name")), "16")) as pg:
        yield pg


@pytest.fixture(scope="session")
def pg_17(pytestconfig: pytest.Config) -> Generator[PG, None, None]:
    with run_pg(resolve_image(str(pytestconfig.getini("pg_docker_image_name")), "17")) as pg:
        yield pg


@pytest.fixture(scope="session")
def pg_18(pytestconfig: pytest.Config) -> Generator[PG, None, None]:
    with run_pg(resolve_image(str(pytestconfig.getini("pg_docker_image_name")), "18")) as pg:
        yield pg
