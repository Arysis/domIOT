# The studio for visitors (docs/en/online.md). From the repository's root:
#   docker build -f deploy/online/Dockerfile --target visitor -t domiot-visitor .
#   docker build -f deploy/online/Dockerfile --target server -t domiot-online .
FROM ubuntu:24.04 AS base
ENV VIRTUAL_ENV=/opt/venv PATH=/opt/venv/bin:$PATH DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv ca-certificates \
 && rm -rf /var/lib/apt/lists/*
RUN python3 -m venv /opt/venv

# --- One visitor's container: the tools, and nothing of the server's
FROM base AS visitor
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      git libglib2.0-0t64 libpixman-1-0 libgcrypt20 libsdl2-2.0-0 libusb-1.0-0 \
 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir platformio==6.2.0
COPY . /src
RUN pip install --no-cache-dir /src
ENV DOMIOT_HOME=/opt/tools/domiot PLATFORMIO_CORE_DIR=/opt/tools/platformio
RUN domiot emulator install
# The compilers, the Arduino core compiled for each chip, and the examples' libraries:
# a visitor's container has no network to get them. no: a smaller image, for the tests
ARG TOOLS=yes
RUN if [ "$TOOLS" = yes ]; then \
      set -e; \
      python3 -m domiot.libraries /opt/tools/libraries; \
      rm -rf /opt/tools/platformio/.cache; \
    fi
# At the path the visitors' builds use (visitor.py's home): what is compiled is found again
# only when its commands are the same, folders included
RUN if [ "$TOOLS" = yes ]; then \
      set -e; \
      mkdir -p /visitor/tools; \
      ln -s /opt/tools/platformio /visitor/tools/platformio; \
      export PLATFORMIO_CORE_DIR=/visitor/tools/platformio; \
      for chip in c3 s3 esp32 uno nano mega pico esp8266; do domiot prepare arduino --chip $chip; done; \
      rm -rf /opt/tools/platformio/.cache; \
    fi
RUN chmod -R a+rX /opt/tools && useradd --uid 10001 --no-create-home visitor && mkdir -p /visitor
ENV HOME=/visitor
USER 10001:10001
WORKDIR /visitor
CMD ["domiot", "visitor", "/visitor/projects", "--tools", "/opt/tools"]

# --- The server: the page, and Docker's client to start the visitors' containers
FROM base AS server
RUN apt-get update \
 && apt-get install -y --no-install-recommends docker.io \
 && rm -rf /var/lib/apt/lists/*
COPY . /src
RUN pip install --no-cache-dir /src
EXPOSE 8765
CMD ["sh", "-c", "exec domiot online --port 8765 --public-url \"$DOMIOT_PUBLIC_URL\" --visitors \"${DOMIOT_VISITORS:-4}\" --runtime \"$DOMIOT_RUNTIME\" ${DOMIOT_ACCOUNTS:+--accounts \"$DOMIOT_ACCOUNTS\"}"]
