# domiot-avr: the emulator of the AVR Arduino boards. See README.md.
#
#   make                                      for this computer
#   make CC=x86_64-w64-mingw32-gcc EXE=.exe   for Windows, from Linux

VERSION = 3
SIMAVR_COMMIT = 56ceb63de7a9529f24eddd3f5114c6a38fb3a1ae
SIMAVR_URL = https://github.com/buserror/simavr

BUILD = build
SIMAVR = $(BUILD)/simavr
OBJ = $(BUILD)/$(if $(EXE),windows,native)
PROGRAM = $(OBJ)/domiot-avr$(EXE)

CC = gcc
CFLAGS = -O2 -g0 -std=gnu11
WARN = -Wall -Wextra -Wno-unused-parameter -Wno-missing-field-initializers -Werror
CPPFLAGS = -Isrc -I../common -Icores -I$(SIMAVR)/simavr/sim -I$(SIMAVR)/simavr/cores \
	-DDOMIOT_AVR_VERSION='"$(VERSION)"' -DSIMAVR_COMMIT='"$(SIMAVR_COMMIT)"'
# macOS has no static C library
LDFLAGS = $(if $(filter Darwin,$(if $(EXE),,$(shell uname))),,-static -s)
LDLIBS = -lm $(if $(EXE),-lws2_32)

OURS = main board pins buses stubs
SHARED = json link memory signals wire spi i2c uart logic sdcard
# simavr without what this program does not use: its ELF loader, debugger and traces
THEIRS = sim_avr sim_cmds sim_core sim_cycle_timers sim_interrupts sim_io sim_irq \
	sim_utils avr_acomp avr_adc avr_bitbang avr_eeprom avr_extint avr_flash avr_ioport \
	avr_lin avr_spi avr_timer avr_twi avr_uart avr_watchdog
OBJECTS = $(OURS:%=$(OBJ)/%.o) $(SHARED:%=$(OBJ)/common/%.o) $(THEIRS:%=$(OBJ)/simavr/%.o) $(OBJ)/simavr/sim_mega328.o $(OBJ)/simavr/sim_megax8.o \
	$(OBJ)/simavr/sim_mega2560.o

all: $(PROGRAM)

$(PROGRAM): $(OBJECTS)
	$(CC) $(LDFLAGS) -o $@ $^ $(LDLIBS)

$(OBJ)/common/%.o: ../common/%.c ../common/domiot.h Makefile
	@mkdir -p $(@D)
	$(CC) -I../common $(CFLAGS) $(WARN) -c -o $@ $<

$(OBJ)/%.o: src/%.c src/avr.h ../common/domiot.h Makefile | $(SIMAVR)
	@mkdir -p $(@D)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARN) -c -o $@ $<

$(OBJ)/simavr/%.o: | $(SIMAVR)
	@mkdir -p $(@D)
	$(CC) $(CPPFLAGS) $(CFLAGS) -w -c -o $@ $(firstword \
		$(wildcard $(SIMAVR)/simavr/sim/$*.c) $(SIMAVR)/simavr/cores/$*.c)

# The tested commit of simavr, whole: its sources go with the published program
$(SIMAVR):
	@mkdir -p $@.part
	git -C $@.part init -q
	git -C $@.part fetch -q --depth 1 $(SIMAVR_URL) $(SIMAVR_COMMIT)
	git -C $@.part checkout -q FETCH_HEAD
	mv $@.part $@

sources: $(SIMAVR)

# The test again, on a build that stops at the first read or write out of bounds
CHECKED = $(BUILD)/checked
checked: | $(BUILD) $(SIMAVR)
	$(MAKE) BUILD=$(CHECKED) SIMAVR=$(SIMAVR) LDFLAGS="-fsanitize=address,undefined" \
		CFLAGS="-O1 -g -std=gnu11 -fsanitize=address,undefined -fno-sanitize-recover=all"
	python3 test/test.py $(CHECKED)/native/domiot-avr

# A board with its bootloader, for tests/e2e/studio_send.py
bootloader: $(BUILD)/bootloader
$(BUILD)/bootloader: test/bootloader.c $(PROGRAM)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARN) -o $@ $< $(OBJ)/stubs.o $(filter $(OBJ)/simavr/%,$(OBJECTS)) -lm

$(BUILD):
	@mkdir -p $@

clean:
	rm -rf $(BUILD)/native $(BUILD)/windows

.PHONY: all bootloader sources checked clean
