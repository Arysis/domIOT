# domIOT's studio on a server (a VPS): see docs/en/vps.md.
# Build from the repository's root: docker compose -f deploy/compose.yaml build
# Ubuntu 24.04: Python 3.12, and the system the CI tests the emulator's Linux build on
FROM ubuntu:24.04

# docker.io: the Docker client, for the runs' Mosquitto and Home Assistant (the host's
# Docker daemon, through its socket). The libraries: what the emulator's Linux build links.
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      python3 python3-venv docker.io git libglib2.0-0t64 libpixman-1-0 libgcrypt20 libsdl2-2.0-0 \
      ca-certificates \
 && rm -rf /var/lib/apt/lists/*

ENV VIRTUAL_ENV=/opt/venv PATH=/opt/venv/bin:$PATH
RUN python3 -m venv /opt/venv
COPY . /src
# ESPHome and PlatformIO build the firmware in this container, not in Docker
RUN pip install --no-cache-dir /src "esphome==2026.11.3" platformio

# The emulator this domiot was tested with, in the image (not in a volume)
ENV DOMIOT_HOME=/opt/domiot
RUN domiot emulator install

# The projects: mounted at the SAME path as on the host, since Docker (the host's)
# mounts project folders for some builds
ENV DOMIOT_PROJECTS=/srv/domiot/projects
EXPOSE 8765
CMD ["sh", "-c", "exec domiot studio \"$DOMIOT_PROJECTS\" --port 8765 --no-browser --public-url \"$DOMIOT_PUBLIC_URL\""]
