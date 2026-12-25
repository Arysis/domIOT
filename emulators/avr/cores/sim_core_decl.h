/* The chips domiot-avr builds simavr with (simavr's Makefile generates this file) */
#include "sim_core_config.h"

extern avr_kind_t mega328, mega2560;

avr_kind_t *avr_kind[] = { &mega328, &mega2560, NULL };
