"""A stand-in for DomIOT-qemu, to test the orchestrator of ``domiot run`` without it.

It speaks just enough QMP (qmp_capabilities, qom-list, qom-get, qom-set, cont, quit,
and the STOP, DOMIOT_SERIAL and DOMIOT_WAKE events), connecting to domiot's QMP port
like DomIOT-qemu does, and models the mailbox firmware in virtual
time: each wake-up keeps the chip awake for 2 s, publishes one MQTT message to
127.0.0.1:1883 when a broker is there, and goes back to deep sleep for the next 6 h
report, or 10 min while a switch is still open. The time gate and pause-on-sleep
follow the real machine: the clock never passes the gate, and the machine pauses as
the chip falls asleep. Serial lines are DOMIOT_SERIAL events stamped with the
virtual clock, the last one of each wake-up in two parts.

It runs on every system: domiot starts a .py emulator with the current Python.

Usage: the QEMU command line built by domiot.emulator.qemu_command; only -qmp matters.
Environment: FAKE_QEMU_FAIL=text prints text and exits with code 1 at start-up;
FAKE_QEMU_CRASH=n exits with code 3 at the n-th wake-up; FAKE_QEMU_STALL=n stops the
clock at the n-th "cont" (QMP still answers, nothing runs); DOMIOT_WIFI_SSID is
printed at power-on, as the firmware would see the access point.
"""

import json
import os
import socket
import struct
import sys

S = 10**9
AWAKE_NS = 2 * S
REPORT_NS = 6 * 3600 * S
RECHECK_NS = 600 * S
PINS = (3, 5)  # door, flap


EMIT = []  # the QMP channel, set by main()


def event(name, data=None):
    EMIT[0]({"event": name, "data": data or {}})


def publish(payload):
    try:
        with socket.create_connection(("127.0.0.1", 1883), timeout=2) as s:
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            client = b"fake"
            body = b"\x00\x04MQTT\x04\x02\x00\x3c" + struct.pack("!H", len(client)) + client
            s.sendall(bytes([0x10, len(body)]) + body)
            s.recv(4)  # CONNACK
            topic = b"domiot/fake"
            body = struct.pack("!H", len(topic)) + topic + payload.encode()
            s.sendall(bytes([0x31, len(body)]) + body)  # retained, QoS 0
            # PINGREQ, and wait for the answer: the broker has handed the message
            # over by then, so the tests do not depend on its thread's timing
            s.sendall(b"\xc0\x00")
            s.recv(2)
            s.sendall(b"\xe0\x00")
        return True
    except OSError:
        return False


class Fake:
    def __init__(self):
        self.now = 0
        self.gate = -1
        self.fired = 0
        self.pins = {p: False for p in range(22)}
        self.asleep = False
        self.deadline = -1
        self.mask = 0
        self.work_left = AWAKE_NS
        self.cause = "demarrage"
        self.next_report = REPORT_NS
        self.wakes = 0
        self.net_time = -1
        self.serial_events = False
        self.crash_at = int(os.environ.get("FAKE_QEMU_CRASH", "0"))
        self.stall_at = int(os.environ.get("FAKE_QEMU_STALL", "0"))
        self.conts = 0
        self.wake_cause = "none"
        self.said_ssid = False

    def say(self, line, eol=True):
        if self.serial_events:
            event("DOMIOT_SERIAL", {"uart": 0, "clock-ns": self.now, "line": line, "eol": eol})

    def wake(self, cause, pins=0):
        """The RTC wakes the chip: DOMIOT_WAKE, then 2 s of work."""
        self.asleep, self.work_left = False, AWAKE_NS
        self.cause = "minuterie" if cause == "timer" else "gpio"
        self.wake_cause = cause
        event("DOMIOT_WAKE", {"cause": cause, "pins": pins, "deep": True, "clock-ns": self.now})

    # The firmware, once its 2 s of work are done
    def finish_wake(self):
        if not self.said_ssid:
            self.said_ssid = True
            self.say(f"[domiot] ssid={os.environ.get('DOMIOT_WIFI_SSID', 'Espressif')}")
        self.wakes += 1
        if self.wakes == self.crash_at:
            sys.stderr.write("fake QEMU: guest crash\n")
            sys.stderr.flush()
            os._exit(3)
        self.say(f"[domiot] wake={self.cause}")
        ok = publish(json.dumps({"evenement": self.cause, "reveils": self.wakes}))
        if ok:
            self.net_time = self.now
        self.say(f"[domiot] mqtt={'ok' if ok else 'echec broker'}")
        if self.now + 60 * S >= self.next_report:
            self.next_report = self.now + REPORT_NS
        self.mask = sum(1 << p for p in PINS if not self.pins[p])
        wait = self.next_report - self.now
        if any(self.pins[p] for p in PINS):
            wait = min(wait, RECHECK_NS)
        self.say(f"[domiot] sleep={wait // S} gpio_mask=0x{self.mask:02x}")
        self.say("[domiot] deep ", eol=False)
        self.say("sleep")
        self.asleep = True
        self.deadline = self.now + wait

    def run(self):
        """Run until the next pause; return True when paused."""
        while True:
            if self.asleep:
                if self.gate >= 0 and self.gate <= self.deadline:
                    self.now = self.gate
                    return self.fire()
                self.now = self.deadline
                self.wake("timer")
                continue
            if self.gate >= 0 and self.now + self.work_left > self.gate:
                self.work_left -= self.gate - self.now
                self.now = self.gate
                return self.fire()
            self.now += self.work_left
            self.work_left = 0
            self.finish_wake()
            return True  # pause-on-sleep

    def fire(self):
        self.gate = -1
        self.fired += 1
        return True

    def set_pin(self, pin, level):
        self.pins[pin] = level
        if self.asleep and level and self.mask >> pin & 1:
            self.wake("gpio", 1 << pin)

    def get(self, path, prop):
        values = {
            ("/machine/timegate", "clock-ns"): self.now,
            ("/machine/timegate", "fired"): self.fired,
            ("/machine/timegate", "deadline-ns"): self.gate,
            ("/machine/timegate", "net-activity-ns"): self.net_time,
            ("/machine/timegate", "serial-events"): self.serial_events,
            ("/machine/rtccntl", "sleep-state"): "deep-sleep" if self.asleep else "awake",
            ("/machine/rtccntl", "wake-deadline-ns"): self.deadline if self.asleep else -1,
            ("/machine/rtccntl", "wake-gpio-high"): self.mask if self.asleep else 0,
            ("/machine/rtccntl", "wake-gpio-low"): 0,
            ("/machine/rtccntl", "wake-cause"): self.wake_cause,
        }
        return values[(path, prop)]

    def set(self, path, prop, value):
        if (path, prop) == ("/machine/timegate", "deadline-ns"):
            if value >= 0 and value <= self.now:
                raise ValueError(f"deadline {value} ns is not after the virtual clock")
            self.gate = value
        elif path == "/machine/gpio" and prop.startswith("gpio"):
            self.set_pin(int(prop[4:]), bool(value))
        elif (path, prop) == ("/machine/timegate", "serial-events"):
            self.serial_events = bool(value)
        elif (path, prop) == ("/machine/timegate", "fast-idle"):
            pass  # idle time is always skipped here
        else:
            raise ValueError(f"no property {prop} on {path}")


PROPERTIES = {
    "/machine/timegate": [
        "deadline-ns",
        "fired",
        "clock-ns",
        "fast-idle",
        "net-quiet-ms",
        "net-activity-ns",
        "serial-events",
    ],
    "/machine/rtccntl": [
        "sleep-state",
        "wake-deadline-ns",
        "wake-gpio-high",
        "wake-gpio-low",
        "wake-cause",
    ],
    "/machine/gpio": [f"gpio{i}" for i in range(22)],
}


def main():
    if failure := os.environ.get("FAKE_QEMU_FAIL"):
        sys.stderr.write(failure + "\n")
        sys.exit(1)
    args = sys.argv[1:]
    qmp = args[args.index("-qmp") + 1]  # tcp:127.0.0.1:PORT, QEMU connects to domiot
    if "server" in qmp:
        sys.exit(f"fake QEMU: domiot must listen for QMP, got -qmp {qmp}")
    address, *options = qmp.split(",")
    conn = socket.create_connection(("127.0.0.1", int(address.split(":")[2])))
    if "nodelay=on" in options:  # as QEMU's socket chardev does
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    f = conn.makefile("rw")

    def send(obj):
        f.write(json.dumps(obj) + "\n")
        f.flush()

    send({"QMP": {"version": {}, "capabilities": []}})
    EMIT.append(send)
    fake = Fake()
    for line in f:
        cmd = json.loads(line)
        execute, arguments = cmd["execute"], cmd.get("arguments", {})
        ident = {"id": cmd["id"]} if "id" in cmd else {}

        def reply(value, ident=ident):
            send({"return": value, **ident})

        try:
            if execute == "qom-list":
                reply([{"name": n, "type": "int"} for n in PROPERTIES[arguments["path"]]])
            elif execute == "qom-get":
                reply(fake.get(arguments["path"], arguments["property"]))
            elif execute == "qom-set":
                fake.set(arguments["path"], arguments["property"], arguments["value"])
                reply({})
            elif execute == "cont":
                reply({})
                fake.conts += 1
                if fake.conts == fake.stall_at:
                    continue  # stuck: the clock stays, no STOP ever comes
                if fake.run():
                    send({"event": "STOP", "data": {}})
            elif execute == "quit":
                reply({})
                break
            else:
                reply({})
        except (KeyError, ValueError) as exc:
            desc = f"{type(exc).__name__}: {exc}"
            send({"error": {"class": "GenericError", "desc": desc}, **ident})


if __name__ == "__main__":
    main()
