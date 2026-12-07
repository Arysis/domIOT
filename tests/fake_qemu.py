"""A stand-in for DomIOT-qemu, to test the orchestrator of ``domiot run`` without it.

It speaks just enough QMP (qmp_capabilities, qom-get, qom-set, cont, quit and the
STOP event) and models the mailbox firmware in virtual time: each wake-up keeps the
chip awake for 2 s, publishes one MQTT message to 127.0.0.1:1883 when a broker is
there, and goes back to deep sleep for the next 6 h report, or 10 min while a
switch is still open. The time gate and pause-on-sleep follow the real machine:
the clock never passes the gate, and the machine pauses as the chip falls asleep.

Usage: the QEMU command line built by domiot.emulator.qemu_command; only -qmp and -S
matter.
"""

import json
import socket
import struct
import sys

S = 10**9
AWAKE_NS = 2 * S
REPORT_NS = 6 * 3600 * S
RECHECK_NS = 600 * S
PINS = (3, 5)  # door, flap


def say(line):
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def publish(payload):
    try:
        with socket.create_connection(("127.0.0.1", 1883), timeout=2) as s:
            client = b"fake"
            body = b"\x00\x04MQTT\x04\x02\x00\x3c" + struct.pack("!H", len(client)) + client
            s.sendall(bytes([0x10, len(body)]) + body)
            s.recv(4)  # CONNACK
            topic = b"domiot/fake"
            body = struct.pack("!H", len(topic)) + topic + payload.encode()
            s.sendall(bytes([0x31, len(body)]) + body)  # retained, QoS 0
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

    # The firmware, once its 2 s of work are done
    def finish_wake(self):
        self.wakes += 1
        say(f"[domiot] wake={self.cause}")
        ok = publish(json.dumps({"evenement": self.cause, "reveils": self.wakes}))
        say(f"[domiot] mqtt={'ok' if ok else 'echec broker'}")
        if self.now + 60 * S >= self.next_report:
            self.next_report = self.now + REPORT_NS
        self.mask = sum(1 << p for p in PINS if not self.pins[p])
        wait = self.next_report - self.now
        if any(self.pins[p] for p in PINS):
            wait = min(wait, RECHECK_NS)
        say(f"[domiot] sleep={wait // S} gpio_mask=0x{self.mask:02x}")
        say("[domiot] deep sleep")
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
                self.asleep, self.cause, self.work_left = False, "minuterie", AWAKE_NS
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
            self.asleep, self.cause, self.work_left = False, "gpio", AWAKE_NS

    def get(self, path, prop):
        values = {
            ("/machine/timegate", "clock-ns"): self.now,
            ("/machine/timegate", "fired"): self.fired,
            ("/machine/timegate", "deadline-ns"): self.gate,
            ("/machine/rtccntl", "sleep-state"): "deep-sleep" if self.asleep else "awake",
            ("/machine/rtccntl", "wake-deadline-ns"): self.deadline if self.asleep else -1,
            ("/machine/rtccntl", "wake-gpio-high"): self.mask if self.asleep else 0,
            ("/machine/rtccntl", "wake-gpio-low"): 0,
        }
        return values[(path, prop)]

    def set(self, path, prop, value):
        if (path, prop) == ("/machine/timegate", "deadline-ns"):
            if value >= 0 and value <= self.now:
                raise ValueError(f"deadline {value} ns is not after the virtual clock")
            self.gate = value
        elif path == "/machine/gpio" and prop.startswith("gpio"):
            self.set_pin(int(prop[4:]), bool(value))
        else:
            raise ValueError(f"no property {prop} on {path}")


def main():
    args = sys.argv[1:]
    port = int(args[args.index("-qmp") + 1].split(":")[2].split(",")[0])
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", port))
    server.listen(1)
    conn, _ = server.accept()
    f = conn.makefile("rw")

    def send(obj):
        f.write(json.dumps(obj) + "\n")
        f.flush()

    send({"QMP": {"version": {}, "capabilities": []}})
    fake = Fake()
    for line in f:
        cmd = json.loads(line)
        execute, arguments = cmd["execute"], cmd.get("arguments", {})
        try:
            if execute == "qom-get":
                send({"return": fake.get(arguments["path"], arguments["property"])})
            elif execute == "qom-set":
                fake.set(arguments["path"], arguments["property"], arguments["value"])
                send({"return": {}})
            elif execute == "cont":
                send({"return": {}})
                if fake.run():
                    send({"event": "STOP", "data": {}})
            elif execute == "quit":
                send({"return": {}})
                break
            else:
                send({"return": {}})
        except (KeyError, ValueError) as exc:
            send({"error": {"class": "GenericError", "desc": str(exc)}})


if __name__ == "__main__":
    main()
