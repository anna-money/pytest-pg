# The official PostgreSQL image without what tests do not need: JIT, which pytest-pg turns off, Perl, systemd,
# translations and everything that installs packages.
FROM postgres:18 AS slim

RUN set -eux; \
	apt-get purge -y postgresql-18-jit; \
	apt-get autoremove -y --purge; \
# Other packages formally depend on these, so apt would remove them as well. Delete only the files.
# psql and others in /usr/bin are Perl wrappers from postgresql-client-common, the real ones are in PATH too.
	dpkg-query -W -f '${binary:Package}\n' \
		perl perl-base 'perl-modules-*' 'libperl*' postgresql-common postgresql-client-common \
		systemd libsystemd-shared \
		gnupg gpg gpgsm gpgconf gpg-agent dirmngr 'libgnutls*' 'libidn2*' 'libunistring*' \
		apt 'libapt-pkg*' sqv dpkg debconf \
	| xargs dpkg-query -L | while read -r file; do [ -d "$file" ] || rm -f "$file"; done; \
	rm -rf /usr/share/doc /usr/share/i18n /usr/share/locale /usr/share/man /var/cache/* /var/lib/apt /var/lib/dpkg /var/log/*

# Files deleted in a new layer are still downloaded with the old ones, so copy what is left into a single layer.
FROM scratch

COPY --from=slim / /

# Only files are copied. The settings below repeat the official image, CI checks that they are the same.
ARG GOSU_VERSION
ARG PG_VERSION
ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/usr/lib/postgresql/18/bin \
	LANG=en_US.utf8 \
	GOSU_VERSION=$GOSU_VERSION \
	PG_MAJOR=18 \
	PG_VERSION=$PG_VERSION \
	PGDATA=/var/lib/postgresql/18/docker
VOLUME /var/lib/postgresql
ENTRYPOINT ["docker-entrypoint.sh"]
STOPSIGNAL SIGINT
EXPOSE 5432
CMD ["postgres"]
