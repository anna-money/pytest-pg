## v0.0.33 (2026-12-31)

* On Linux, CI included, connect to the container directly, past the slow `docker-proxy`: `PG.host` is then the address of the container instead of `127.0.0.1`, as it already was under WSL 2 (`pg_direct_connection = false` to opt out)


## v0.0.32 (2026-12-29)

* `pg_version` ini option: the PostgreSQL version of the `pg` fixture, `latest` by default
* `anna-money/pytest-pg/prefetch` GitHub action: pull the image of the `pg` fixture in the background while the job installs the dependencies


## v0.0.31 (2026-12-23)

* On macOS with colima (`network.address: true`) and under WSL 2, connect past the slow port forwarding: `PG.host` is then the address of the VM or the container instead of `127.0.0.1` (`pg_direct_connection = false` to opt out)
* A random password for every container: connecting without `PG.password` no longer works


## v0.0.30 (2026-09-14)

* Let Docker choose the published port, so parallel workers cannot be handed the same one


## v0.0.29 (2026-06-02)

* Configurable base image via the `pg_docker_image_name` ini option (set in `pyproject.toml`)
* Removed `pg_11`, `pg_12`, `pg_13` fixtures — PostgreSQL 11/12/13 are end-of-life


## v0.0.28 (2026-05-06)

* [Reduce PostgreSQL container startup time](https://github.com/anna-money/pytest-pg/pull/230)


## v0.0.27 (2026-05-01)

* [Resolve DOCKER_HOST from docker context](https://github.com/anna-money/pytest-pg/pull/228)


## v0.0.26 (2026-02-23)

* [Time calculation fix](https://github.com/anna-money/pytest-pg/pull/225)
* [Add `pg_18` fixture](https://github.com/anna-money/pytest-pg/pull/226)
* [Updated README, dropped python 3.9 support, added python 3.14 support](https://github.com/anna-money/pytest-pg/pull/227)

## v0.0.25 (2025-05-18)

* Add `pg_17` fixture


## v0.0.24 (2025-05-11)

* [Downgrade pytest](https://github.com/anna-money/pytest-pg/pull/224)


## v0.0.23 (2025-04-11)

* [Do not pull if we have an image locally](https://github.com/anna-money/pytest-pg/pull/223)


## v0.0.22 (2025-04-03)

* Override docker host with env variable


## v0.0.17 (2024-04-03)

* Override docker host with env variable


## v0.0.15 (2023-05-04)

* Pin version of `urllib3` ([see for more details](https://github.com/docker/docker-py/issues/3113))
* Add `pg_15` fixture


## v0.0.14 (2022-09-19)

* Disable jit by default
* Set bgwriter_lru_maxpages


## v0.0.12 (2022-01-18)

* Ditch logging because it seems to be useless


## v0.0.11 (2022-01-09)

* Move volume to tmpfs


## v0.0.10 (2022-01-08)

* Volumes used to remain after running test consuming disk space


## v0.0.9 (2021-12-28)

* Disable fsync, full_page_writes, synchronous_commit to speedup the tests


## v0.0.8 (2021-12-26)

* Add typing marker, mypy. Run tests in CI


## v0.0.7 (2021-12-25)

* Fix is_ready based on psycopg2


## v0.0.6 (2021-12-25)

* Add all recent major versions of PG


## v0.0.4 (2021-12-10)

* Fix is_postgres_ready usage

## v0.0.3 (2021-12-10)

* Fix uuid generation

## v0.0.2 (2021-12-10)

* Follow pytest guide for plugins

## v0.0.1 (2021-12-10)

* A first version
