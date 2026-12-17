# NFA-01: Image des Home-Assistant-Add-ons (aarch64 auf dem Raspberry Pi, amd64 zum Ausprobieren).
# Baukontext: von tools/addon_bauen.sh zusammengestellt (App unter app/, dazu die Skripte dieses Ordners).
ARG BUILD_FROM
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=Europe/Zurich PIP_DISABLE_PIP_VERSION_CHECK=1 \
    IV_DATA_DIR=/data

# WeasyPrint (Pango, Schrift DejaVu wie in den PDF-Vorlagen), tini, Tailscale (Paketquelle von Tailscale),
# rclone (aktuelle Version, Proton-Drive-Backend erst ab 1.64; Debian liefert 1.60)
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl gnupg unzip tini tzdata \
      libpango-1.0-0 libpangoft2-1.0-0 fonts-dejavu-core \
 && curl -fsSL https://pkgs.tailscale.com/stable/debian/bookworm.noarmor.gpg \
      -o /usr/share/keyrings/tailscale-archive-keyring.gpg \
 && curl -fsSL https://pkgs.tailscale.com/stable/debian/bookworm.tailscale-keyring.list \
      -o /etc/apt/sources.list.d/tailscale.list \
 && apt-get update && apt-get install -y --no-install-recommends tailscale \
 && curl -fsSL -o /tmp/rclone.zip "https://downloads.rclone.org/rclone-current-linux-$(dpkg --print-architecture).zip" \
 && unzip -j /tmp/rclone.zip '*/rclone' -d /usr/local/bin && chmod 755 /usr/local/bin/rclone && rm /tmp/rclone.zip \
 && apt-get purge -y gnupg unzip && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY app/ /app/
RUN pip install --no-cache-dir -e /app && python -m compileall -q /app/src
COPY run.sh tasks.sh backup.sh options.py /addon/
RUN chmod 755 /addon/*.sh

EXPOSE 8000
# -g: Stopp-Signal an die ganze Prozessgruppe (Gunicorn, tailscaled, Zeitplan)
ENTRYPOINT ["/usr/bin/tini", "-g", "--"]
CMD ["/addon/run.sh"]

# NFA-06: von tools/addon_bauen.sh gesetzt
ENV IV_GIT_COMMIT=2c08745
