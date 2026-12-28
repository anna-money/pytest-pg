# pytest-pg

A pytest plugin that provides session-scoped fixtures for running PostgreSQL inside Docker containers.
It automatically spins up a container, waits for PostgreSQL to become ready, exposes connection details
(`host`, `port`, `user`, `password`, `database`) via a `PG` dataclass, and tears the container down after
the test session. Pre-built fixtures are available for PostgreSQL versions 14 through 18 as well as `latest`.

Readiness checks work with any of the common drivers — asyncpg, psycopg2, or psycopg3.

To speed up tests, pytest-pg does the following tweaks:

1. fsync=off
2. full_page_writes=off
3. synchronous_commit=off
4. jit=off
5. bgwriter_lru_maxpages=0
6. data directory is mounted to a tmpfs
7. where the usual `127.0.0.1` is slow, connects around it, see [Faster connections](#faster-connections)


# How to use?

You can use the following fixtures:

* `pg` – the latest PostgreSQL image available
* `pg_14` – PostgreSQL 14
* `pg_15` – PostgreSQL 15
* `pg_16` – PostgreSQL 16
* `pg_17` – PostgreSQL 17
* `pg_18` – PostgreSQL 18

```python
import asyncpg


async def test_asyncpg_query(pg):
    conn = await asyncpg.connect(
        user=pg.user,
        password=pg.password,
        database=pg.database,
        host=pg.host,
        port=pg.port,
    )

    await conn.execute("CREATE TABLE test_table (id serial PRIMARY KEY, value text);")
    await conn.execute("INSERT INTO test_table (value) VALUES ($1)", "hello")
    row = await conn.fetchrow("SELECT value FROM test_table WHERE id = $1", 1)

    assert row["value"] == "hello"

    await conn.close()
```


Also `run_pg` context manager is available, you can use it to create your own fixture, using docker image you need:

```python
import os

import pytest
import pytest_pg


@pytest.fixture(scope='session', autouse=True)
def postgres_env_vars() -> Generator[None]:
    docker_image = 'postgres:18'
    with pytest_pg.run_pg(docker_image) as pg:
        os.environ['POSTGRES_USER'] = pg.user
        os.environ['POSTGRES_PASSWORD'] = pg.password
        os.environ['POSTGRES_HOST'] = pg.host
        os.environ['POSTGRES_PORT'] = str(pg.port)
        os.environ['POSTGRES_DBNAME'] = pg.database
        yield


# or like so:
@pytest.fixture(scope='session', autouse=True)
def postgres_env_vars(pg_18: pytest_pg.PG) -> Generator[None]:
    os.environ['POSTGRES_USER'] = pg_18.user
    os.environ['POSTGRES_PASSWORD'] = pg_18.password
    os.environ['POSTGRES_HOST'] = pg_18.host
    os.environ['POSTGRES_PORT'] = str(pg_18.port)
    os.environ['POSTGRES_DBNAME'] = pg_18.database
    yield
```


# Using a custom registry

By default the built-in fixtures pull `postgres:<version>` from Docker Hub. To pull from a mirror
instead (for example, to avoid Docker Hub rate limits), set the base image in `pyproject.toml`. The
fixtures append the version tag to it, so the mirror must carry the matching tags: `<base>:14` …
`<base>:18` for the versioned fixtures, and `<base>:latest` for the `pg` fixture. Mirrors of pinned
versions often omit `latest`; if yours does, use a versioned `pg_NN` fixture instead of `pg`.

```toml
[tool.pytest.ini_options]
pg_docker_image_name = "eu.gcr.io/anna-money/postgres"
```


# Smaller image

`<docker-hub-account>/pytest-pg` is the official `postgres:18` image without what tests do not need: JIT, which
`pytest-pg` turns off anyway, Perl, systemd, translations and package managers. The download is 57 MB instead of
169 MB. PostgreSQL itself, its extensions, the locale and the sort order are the same. To use it:

```toml
[tool.pytest.ini_options]
pg_docker_image_name = "<docker-hub-account>/pytest-pg"
```

The tags are `18` and the exact version, for example `18.7`, so only the `pg_18` fixture works with it. The image
is built for amd64 and arm64 and is updated weekly.

It is for tests only, do not run it in production. Nothing can be installed into it with `apt`: if you need PL/Perl
or extensions that are not a part of PostgreSQL, such as PostGIS, stay with the official image.


# Faster connections

A query to a port published on `127.0.0.1` passes through extra processes on its way to PostgreSQL. In
some setups they take longer than the query itself, so `PG.host` and `PG.port` point past them:

| Where | Connects to |
|---|---|
| macOS with colima and `network.address: true` | the address of the colima VM |
| WSL 2 | the container's own address |
| everywhere else | `127.0.0.1` |

This is on by default. `pytest-pg` first checks that the address answers and belongs to the
container it has just started, and uses `127.0.0.1` when it does not. The check needs asyncpg, psycopg2
or psycopg3 to be installed.

To turn this on in colima, set `network.address: true` in the profile's `colima.yaml` (`colima start --edit`)
and restart it. macOS also has to let your terminal or IDE into the local network: System Settings →
Privacy & Security → Local Network. Run pytest with `--log-cli-level=INFO` to see the URL of the database.

Use `PG.host` and `PG.port` together: a proxy or a port of your own on `127.0.0.1` is not at `PG.host`.

To always connect to `127.0.0.1`, for example with `pytest-socket`, turn it off for the project:

```toml
[tool.pytest.ini_options]
pg_direct_connection = false
```

or only on your machine: `export PYTEST_ADDOPTS="-o pg_direct_connection=false"`.
