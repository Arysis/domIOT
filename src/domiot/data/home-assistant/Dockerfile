# domIOT's Home Assistant image (ADR 0014): the official image, unchanged, plus
# libfaketime for its C library (musl, Alpine) and the domiot_clock component.
# domiot builds it on the first run that needs it (services.py, HA_IMAGE).
ARG HA_IMAGE
FROM ${HA_IMAGE}
RUN apk add --no-cache libfaketime
COPY domiot-ha /usr/local/bin/domiot-ha
COPY custom_components /domiot/custom_components
ENTRYPOINT ["/usr/local/bin/domiot-ha"]
