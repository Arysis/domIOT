/*
 * domiot-avr: what simavr calls and this program does not have, its debugger's server
 * and its trace files. License: GPL-3.0-or-later, see domiot.h.
 */

#include "sim_avr.h"
#include "sim_gdb.h"
#include "sim_vcd_file.h"

int avr_gdb_init(avr_t *avr) { return -1; }
void avr_deinit_gdb(avr_t *avr) { }
int avr_gdb_processor(avr_t *avr, int sleep) { return 0; }
void avr_gdb_handle_watchpoints(avr_t *avr, uint16_t addr, enum avr_gdb_watch_type type) { }
void avr_gdb_handle_break(avr_t *avr) { }
void avr_vcd_close(avr_vcd_t *vcd) { }
int avr_vcd_start(avr_vcd_t *vcd) { return -1; }
int avr_vcd_stop(avr_vcd_t *vcd) { return -1; }
