# domiot-rp2040: the emulator of the boards with an RP2040. See README.md.
#
#   make                                      for this computer
#   make CC=x86_64-w64-mingw32-gcc EXE=.exe   for Windows, from Linux

VERSION = 2

BUILD = build
OBJ = $(BUILD)/$(if $(EXE),windows,native)
PROGRAM = $(OBJ)/domiot-rp2040$(EXE)

CC = gcc
CFLAGS = -O2 -g0 -std=gnu11
WARN = -Wall -Wextra -Wno-unused-parameter -Wno-missing-field-initializers -Werror
CPPFLAGS = -Isrc -I../common -DDOMIOT_RP2040_VERSION='"$(VERSION)"'
# macOS has no static C library
LDFLAGS = $(if $(filter Darwin,$(if $(EXE),,$(shell uname))),,-static -s)
LDLIBS = -lm $(if $(EXE),-lws2_32)

OURS = main bus cpu rom sio pins pio dma serial timers usb
SHARED = json link memory signals wire spi i2c uart logic sdcard
OBJECTS = $(OURS:%=$(OBJ)/%.o) $(SHARED:%=$(OBJ)/common/%.o)

all: $(PROGRAM)

$(PROGRAM): $(OBJECTS)
	$(CC) $(LDFLAGS) -o $@ $^ $(LDLIBS)

$(OBJ)/common/%.o: ../common/%.c ../common/domiot.h Makefile
	@mkdir -p $(@D)
	$(CC) -I../common $(CFLAGS) $(WARN) -c -o $@ $<

$(OBJ)/%.o: src/%.c src/rp2040.h ../common/domiot.h Makefile
	@mkdir -p $(@D)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARN) -c -o $@ $<

# Nothing to fetch: the published sources are whole
sources:

# The test again, on a build that stops at the first read or write out of bounds
CHECKED = $(BUILD)/checked
checked: | $(BUILD)
	$(MAKE) BUILD=$(CHECKED) LDFLAGS="-fsanitize=address,undefined" \
		CFLAGS="-O1 -g -std=gnu11 -fsanitize=address,undefined -fno-sanitize-recover=all"
	python3 test/test.py $(CHECKED)/native/domiot-rp2040

$(BUILD):
	@mkdir -p $@

clean:
	rm -rf $(BUILD)

.PHONY: all sources checked clean
