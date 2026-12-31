from importlib.metadata import version as _get_version

import pytest

from . import settings
from .fixtures import PG, pg, pg_14, pg_15, pg_16, pg_17, pg_18, run_pg

__all__: tuple[str, ...] = (
    "PG",
    "run_pg",
    "pg",
    "pg_14",
    "pg_15",
    "pg_16",
    "pg_17",
    "pg_18",
)

__version__ = _get_version("pytest_pg")


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addini(
        "pg_docker_image_name",
        help="Base PostgreSQL image (registry and name, without tag); the version tag is appended.",
        default="postgres",
    )
    parser.addini(
        "pg_version",
        help="PostgreSQL version of the `pg` fixture: any tag of the image, such as 18 or 18-alpine.",
        default="latest",
    )
    parser.addini(
        "pg_direct_connection",
        type="bool",
        help="Where 127.0.0.1 is slow (Linux, colima), connect to PostgreSQL past the port forwarding.",
        default=True,
    )


# First, so that a project calling `run_pg` in its own `pytest_configure` gets the option too.
@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    settings.direct_connection = bool(config.getini("pg_direct_connection"))
