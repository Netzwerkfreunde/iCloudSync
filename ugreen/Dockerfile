# iCloud Sync for UGREEN NAS (and any other Docker host), amd64 and arm64.
# Build from the repository root: docker build -f ugreen/Dockerfile .
# Python 3.12: upstream's api.cgi needs the cgi module, removed in 3.13.
FROM python:3.12-slim-bookworm

# Libraries of the bundled HEIC converter that DSM ships and Debian slim does
# not; openssl creates the certificate for HTTPS
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpng16-16 libwebp7 openssl \
    && rm -rf /var/lib/apt/lists/*

COPY spk/icloudsync/src /app/pkg
COPY spk/icloudsync/Makefile /tmp/spk.mk
COPY ugreen/server.py ugreen/ugos.py ugreen/entrypoint.sh /app/ugreen/
COPY ugreen/web /app/ugreen/web
COPY LICENSE /app/LICENSE

# - bundled HEIC converter: keep this architecture only, make it executable
# - INFO: where upstream's code looks for the package version
RUN set -eu; \
    case "$(uname -m)" in x86_64) keep=x86_64 ;; aarch64) keep=aarch64 ;; *) echo "unsupported architecture"; exit 1 ;; esac; \
    find /app/pkg/bin/heif -mindepth 1 -maxdepth 1 ! -name "$keep" -exec rm -r {} +; \
    chmod -R a+rX /app; \
    chmod 755 "/app/pkg/bin/heif/$keep/heif-convert" /app/ugreen/entrypoint.sh; \
    mkdir -p /var/packages/iCloudSync /config; \
    version="$(sed -n 's/^SPK_VERS *= *//p' /tmp/spk.mk)"; test -n "$version"; \
    echo "version=\"$version\"" > /var/packages/iCloudSync/INFO; \
    rm /tmp/spk.mk; \
    python -m compileall -q /app/pkg/lib; \
    LD_LIBRARY_PATH="/app/pkg/bin/heif/$keep/lib" ldd "/app/pkg/bin/heif/$keep/heif-convert" | tee /tmp/ldd; \
    if grep -q "not found" /tmp/ldd; then echo "HEIC converter: library missing"; exit 1; fi; \
    rm /tmp/ldd

ENV ICS_PKG_DIR=/app/pkg SYNOPKG_PKGVAR=/config LANG=C.UTF-8 PYTHONUNBUFFERED=1
VOLUME /config
EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s CMD ["python", "-c", \
    "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % (os.environ.get('ICS_PORT') or 8080), timeout=4)"]
ENTRYPOINT ["/app/ugreen/entrypoint.sh"]
