/* An Arduino that waits for a program: its real bootloader, on simavr, at real speed. For
 * tests/e2e/studio_send.py, which writes on it from the studio's page.
 *
 *     bootloader atmega328p optiboot_atmega328.hex flash.bin
 *
 * The serial port is on the standard input and output. SIGUSR1 is the reset that DTR makes;
 * at the end of the input, the flash is written to the file. */

#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "avr_uart.h"
#include "sim_avr.h"

enum { MCUSR = 0x54, EXTRF = 2, HZ = 16000000, STEP = HZ / 1000 };

static volatile sig_atomic_t pushed;
static int ready = 1;

static void push(int signal) { pushed = 1; }
static void on_ready(struct avr_irq_t *irq, uint32_t value, void *param) { ready = 1; }
static void on_full(struct avr_irq_t *irq, uint32_t value, void *param) { ready = 0; }

static void on_output(struct avr_irq_t *irq, uint32_t value, void *param)
{
	uint8_t byte = value;
	if (write(1, &byte, 1) != 1)
		exit(1);
}

static uint32_t load(avr_t *avr, const char *path)
{
	FILE *file = fopen(path, "r");
	char line[600];
	uint32_t base = 0, first = avr->flashend + 1;
	while (file && fgets(line, sizeof line, file)) {
		unsigned size, at, kind, byte;
		if (sscanf(line, ":%2x%4x%2x", &size, &at, &kind) != 3)
			continue;
		if (kind == 2 && sscanf(line + 9, "%4x", &base) == 1)
			base <<= 4;
		for (unsigned i = 0; kind == 0 && i < size; i++) {
			uint32_t where = base + at + i;
			if (sscanf(line + 9 + 2 * i, "%2x", &byte) != 1 || where > avr->flashend)
				exit(2);
			avr->flash[where] = byte;
			if (where < first)
				first = where;
		}
	}
	if (file)
		fclose(file);
	return first;
}

static double now(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec + t.tv_nsec / 1e9;
}

int main(int argc, char **argv)
{
	avr_t *avr = argc == 4 ? avr_make_mcu_by_name(argv[1]) : NULL;
	if (!avr)
		return 2;
	avr_init(avr);
	avr->frequency = HZ;
	avr->log = LOG_ERROR;
	memset(avr->flash, 0xff, avr->flashend + 1);
	avr->reset_pc = load(avr, argv[2]);
	avr->codeend = avr->flashend;
	uint32_t flags = 0;
	avr_ioctl(avr, AVR_IOCTL_UART_GET_FLAGS('0'), &flags);
	flags &= ~(AVR_UART_FLAG_STDIO | AVR_UART_FLAG_POLL_SLEEP);
	avr_ioctl(avr, AVR_IOCTL_UART_SET_FLAGS('0'), &flags);
	avr_irq_t *uart = avr_io_getirq(avr, AVR_IOCTL_UART_GETIRQ('0'), 0);
	avr_irq_register_notify(uart + UART_IRQ_OUTPUT, on_output, NULL);
	avr_irq_register_notify(uart + UART_IRQ_OUT_XON, on_ready, NULL);
	avr_irq_register_notify(uart + UART_IRQ_OUT_XOFF, on_full, NULL);
	signal(SIGUSR1, push);
	fcntl(0, F_SETFL, O_NONBLOCK);

	pushed = 1;
	uint8_t waiting[4096];
	ssize_t got = 0, sent = 0;
	double start = now();
	for (avr_cycle_count_t next = 0;; next += STEP) {
		if (pushed) {
			pushed = 0;
			avr_reset(avr);
			avr->data[MCUSR] = EXTRF;
		}
		avr_cycle_count_t end = avr->cycle + STEP;
		while (avr->cycle < end) {
			if (ready && sent < got)
				avr_raise_irq(uart + UART_IRQ_INPUT, waiting[sent++]);
			/* No program yet, and nobody called: the chip is lost until a reset */
			if (avr->state == cpu_Done || avr->state == cpu_Crashed) {
				avr->cycle = end;
				break;
			}
			avr_run(avr);
		}
		if (sent == got) {
			sent = 0;
			got = read(0, waiting, sizeof waiting);
			if (got == 0)
				break;
			if (got < 0)
				got = 0;
		}
		double ahead = start + (double)next / HZ - now();
		if (ahead > 0)
			usleep(ahead * 1e6);
	}
	FILE *out = fopen(argv[3], "wb");
	return out && fwrite(avr->flash, 1, avr->flashend + 1, out) == avr->flashend + 1
		&& !fclose(out) ? 0 : 1;
}
