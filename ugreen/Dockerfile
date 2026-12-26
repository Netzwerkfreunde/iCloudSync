# iCloud Sync for UGREEN NAS (and any other Docker host), amd64 and arm64.
# Build from the repository root: docker build -f ugreen/Dockerfile .
# Python 3.12: upstream's api.cgi needs the cgi module, removed in 3.13.
FROM python:3.12-slim-trixie

# HEIC converter: Debian's, which gets security updates, instead of the old one
# upstream bundles for DSM. openssl creates the certificate for HTTPS
# upgrade: fixes that are newer than the base image. pip is not needed here
RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends libheif-examples libheif-plugin-libde265 openssl \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall -y --root-user-action=ignore pip \
    && rm -rf /usr/local/lib/python3.12/ensurepip

COPY spk/icloudsync/src /app/pkg
COPY spk/icloudsync/Makefile /tmp/spk.mk
COPY ugreen/server.py ugreen/ugos.py ugreen/photos_albums.py ugreen/entrypoint.sh /app/ugreen/
COPY ugreen/web /app/ugreen/web
COPY LICENSE /app/LICENSE
COPY licenses /app/licenses

# - HEIC converter: where upstream's code looks for it first
# - INFO: where upstream's code looks for the package version
RUN set -eu; \
    chmod -R a+rX /app; \
    chmod 755 /app/ugreen/entrypoint.sh; \
    ln -s "$(command -v heif-convert)" /app/pkg/bin/heif-convert; \
    mkdir -p /var/packages/iCloudSync /config; \
    version="$(sed -n 's/^SPK_VERS *= *//p' /tmp/spk.mk)"; test -n "$version"; \
    echo "version=\"$version\"" > /var/packages/iCloudSync/INFO; \
    rm /tmp/spk.mk; \
    python -m compileall -q /app/pkg/lib; \
    heif-convert --list-decoders | grep -qi libde265

ENV ICS_PKG_DIR=/app/pkg SYNOPKG_PKGVAR=/config LANG=C.UTF-8 PYTHONUNBUFFERED=1
VOLUME /config
EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s CMD ["python", "-c", \
    "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % (os.environ.get('ICS_PORT') or 8080), timeout=4)"]
ENTRYPOINT ["/app/ugreen/entrypoint.sh"]
