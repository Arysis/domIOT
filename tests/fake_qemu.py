"""A stand-in for DomIOT-qemu, to test the orchestrator of ``domiot run`` without it.

It speaks just enough QMP (qmp_capabilities, qom-list, qom-get, qom-set, cont, quit,
and the STOP, DOMIOT_SERIAL and DOMIOT_WAKE events), connecting to domiot's QMP port
like DomIOT-qemu does, and models the mailbox firmware in virtual
time: each wake-up keeps the chip awake for 2 s, publishes one MQTT message to
192.168.4.2:1883 when a broker is there, and goes back to deep sleep for the next 6 h
report, or 10 min while a switch is still open. The time gate and pause-on-sleep
follow the real machine: the clock never passes the gate, and the machine pauses as
the chip falls asleep. Serial lines are DOMIOT_SERIAL events stamped with the
virtual clock, the last one of each wake-up in two parts.

It runs on every system: domiot starts a .py emulator with the current Python.

The network follows -nic like DomIOT-qemu's closed network: only the guestfwd
"redirect:" rules lead out (192.168.4.2:1883 for MQTT). At power-on the firmware sends
an NTP request to 192.168.4.2:123 and, at the next wake-up, prints the answer as
"[domiot] ntp=YYYY-MM-DDTHH:MM:SSZ" (the fake reads it then: QMP stays free meanwhile).

With "-object domiot-bridge" it speaks the bridge instead (ADR 0011): hello, setup,
run_until, pin_in, query and quit; serial, wake, power and stop messages.

Usage: the QEMU command line built by domiot.emulator.qemu_command; -qmp (or -chardev
and -object for the bridge) and -nic matter.
Environment: FAKE_QEMU_FAIL=text prints text and exits with code 1 at start-up;
FAKE_QEMU_CRASH=n exits with code 3 at the n-th wake-up; FAKE_QEMU_STALL=n stops the
clock at the n-th "cont" (QMP still answers, nothing runs); DOMIOT_WIFI_SSID is
printed at power-on, as the firmware would see the access point.
"""

import json
import os
import queue
import socket
import struct
import sys
import threading
import time

S = 10**9
AWAKE_NS = 2 * S
REPORT_NS = 6 * 3600 * S
RECHECK_NS = 600 * S
PINS = (3, 5)  # door, flap


EMIT = []  # the QMP channel or the bridge, set by main()
BRIDGE = []  # [True] when the fake speaks the bridge
REDIRECTS = {}  # ("tcp", 1883) -> host port, from -nic


def event(name, data=None):
    data = data or {}
    if not BRIDGE:
        EMIT[0]({"event": name, "data": data})
    elif name == "DOMIOT_SERIAL":
        EMIT[0]({"msg": "serial", "t": data["clock-ns"], "uart": data["uart"],
                 "line": data["line"], "eol": data["eol"]})  # fmt: skip
    elif name == "DOMIOT_WAKE":
        EMIT[0]({"msg": "wake", "t": data["clock-ns"], "cause": data["cause"],
                 "pins": data["pins"], "deep": data["deep"]})  # fmt: skip
    elif name == "POWER":
        EMIT[0]({"msg": "power", **data})


def redirects(nic):
    """guestfwd=tcp:192.168.4.2:1883-redirect:127.0.0.1:PORT -> {("tcp", 1883): PORT}"""
    out = {}
    for option in nic.split(","):
        if option.startswith("guestfwd=") and "-redirect:" in option:
            guest, host = option[len("guestfwd=") :].split("-redirect:")
            proto, addr, port = guest.split(":")
            if addr in ("", "192.168.4.2"):
                out[(proto or "tcp", int(port))] = int(host.rsplit(":", 1)[1])
    return out


def _packet(kind, body):
    """An MQTT packet: its type byte, the remaining length (varint), the body."""
    length, n = b"", len(body)
    while True:
        n, digit = divmod(n, 128)
        length += bytes([digit | (0x80 if n else 0)])
        if not n:
            return bytes([kind]) + length + body


# FAKE_QEMU_MAILBOX=1: the messages of the example's real firmware, for Home
# Assistant (its MQTT discovery and the number of letters waiting)
MAILBOX = os.environ.get("FAKE_QEMU_MAILBOX") == "1"
STATE_TOPIC = "domiot/boite_aux_lettres/etat"
DISCOVERY = (
    "homeassistant/sensor/domiot_bal/courriers/config",
    json.dumps(
        {
            "name": "Courriers",
            "uniq_id": "domiot_bal_courriers",
            "stat_t": STATE_TOPIC,
            "val_tpl": "{{ value_json.courriers }}",
            "dev": {"ids": ["domiot_bal"], "name": "Boîte aux lettres", "mdl": "ESP32-C3"},
        }
    ),
)


def publish(payload, messages=None):
    """Publish payload on domiot/fake, or the (topic, payload) messages, retained."""
    messages = messages or [("domiot/fake", payload)]
    if ("tcp", 1883) not in REDIRECTS:
        return False  # a closed network: nothing to connect to
    try:
        with socket.create_connection(("127.0.0.1", REDIRECTS[("tcp", 1883)]), timeout=2) as s:
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            client = b"fake"
            body = b"\x00\x04MQTT\x04\x02\x00\x3c" + struct.pack("!H", len(client)) + client
            s.sendall(_packet(0x10, body))
            s.recv(4)  # CONNACK
            for topic, text in messages:
                topic = topic.encode()
                body = struct.pack("!H", len(topic)) + topic + text.encode()
                s.sendall(_packet(0x31, body))  # retained, QoS 0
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
        self.ntp = None  # the socket of the NTP request, until its answer is read
        self.letters = 0
        self.adc = {}  # ADC1 channel -> raw, over the bridge
        self.i2c = {}  # (bus, address) -> its i2c_dev message
        self.drew = False
        self.wrote = False
        self.wire = {}  # (gpio, rom) -> its wire_dev message
        self.drove = False
        self.raw_uarts: list[int] = []
        self.paged = False
        self.typed = b""

    def say(self, line, eol=True):
        if self.serial_events:
            event("DOMIOT_SERIAL", {"uart": 0, "clock-ns": self.now, "line": line, "eol": eol})

    def wake(self, cause, pins=0):
        """The RTC wakes the chip: DOMIOT_WAKE, then 2 s of work."""
        self.asleep, self.work_left = False, AWAKE_NS
        self.cause = "minuterie" if cause == "timer" else "gpio"
        self.wake_cause = cause
        event("DOMIOT_WAKE", {"cause": cause, "pins": pins, "deep": True, "clock-ns": self.now})
        event("POWER", {"t": self.now, "cpu": "run", "radio": "off"})

    # The firmware, once its 2 s of work are done
    def finish_wake(self):
        if not self.said_ssid:
            self.said_ssid = True
            self.say(f"[domiot] ssid={os.environ.get('DOMIOT_WIFI_SSID', 'Espressif')}")
            self.ask_ntp()
        else:
            self.read_ntp()
        self.wakes += 1
        if self.wakes == self.crash_at:
            sys.stderr.write("fake QEMU: guest crash\n")
            sys.stderr.flush()
            os._exit(3)
        self.say(f"[domiot] wake={self.cause}")
        if 4 in self.adc:  # the battery on GPIO4 behind 2 x 1 Mohm, as the chip reads it
            from domiot.energy import raw_to_mv

            self.say(f"Batterie {raw_to_mv(self.adc[4]) * 2 / 1000:.2f} V")
        if ("tcp", 1883) in REDIRECTS:
            self.net_time = self.now  # the packets leave now, before the broker has them
        if MAILBOX:
            if self.pins[5] and self.wake_cause == "gpio":  # the flap: a letter
                self.letters += 1
            if self.pins[3] and self.wake_cause == "gpio":  # the door: collected
                self.letters = 0
            state = json.dumps({"courriers": self.letters, "evenement": self.cause})
            messages = ([DISCOVERY] if self.wakes == 1 else []) + [(STATE_TOPIC, state)]
            ok = publish("", messages)
        else:
            ok = publish(json.dumps({"evenement": self.cause, "reveils": self.wakes}))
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
        event("POWER", {"t": self.now, "cpu": "sleep", "radio": "off"})

    def ask_ntp(self):
        if ("udp", 123) not in REDIRECTS:
            return
        self.ntp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.ntp.sendto(b"\x23" + bytes(47), ("127.0.0.1", REDIRECTS[("udp", 123)]))
        self.net_time = self.now

    def read_ntp(self):
        if self.ntp is None:
            return
        self.ntp.settimeout(5)
        try:
            answer = self.ntp.recv(512)
            seconds = struct.unpack_from("!I", answer, 40)[0] - 2_208_988_800
            stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))
        except OSError:
            stamp = "echec"
        self.ntp.close()
        self.ntp = None
        self.say(f"[domiot] ntp={stamp}")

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


def connect(chardev):
    """Connect like QEMU's socket chardev: domiot listens."""
    address, *options = chardev.split(",")
    conn = socket.create_connection(("127.0.0.1", int(address.rsplit(":", 1)[1])))
    if "nodelay=on" in options:
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    f = conn.makefile("rw")

    lock = threading.Lock()

    def send(obj):
        with lock:
            f.write(json.dumps(obj) + "\n")
            f.flush()

    return f, send


def stop_message(fake):
    return {
        "msg": "stop",
        "t": fake.now,
        "gate": fake.fired,
        "sleep": fake.get("/machine/rtccntl", "sleep-state"),
        "wake_at": fake.get("/machine/rtccntl", "wake-deadline-ns"),
        "gpio_high": fake.get("/machine/rtccntl", "wake-gpio-high"),
        "gpio_low": 0,
    }


OUTPUTS = bool(os.environ.get("FAKE_QEMU_OUTPUTS"))


def lcd_bytes(text):
    """What a PCF8574 backpack is sent to start an HD44780 in 4-bit mode and write text."""
    out = []

    def nibble(n, rs=0):
        out.extend([(n << 4) | rs | 0x08 | 0x04, (n << 4) | rs | 0x08])

    for n in (3, 3, 3, 2):
        nibble(n)
    for cmd in (0x28, 0x0C, 0x01, 0x06):
        nibble(cmd >> 4)
        nibble(cmd & 15)
    for c in text.encode():
        nibble(c >> 4, 1)
        nibble(c & 15, 1)
    return bytes(out).hex()


def ws2812_words(colors):
    """The RMT RAM words of a WS2812 frame at 50 ns ticks: 0.8/0.45 us a 1, 0.4/0.85 us a 0."""
    words = []
    for r, g, b in colors:
        for bit in f"{(g << 16) | (r << 8) | b:024b}":
            d0, d1 = (16, 9) if bit == "1" else (8, 17)
            words.append((1 << 15) | d0 | (d1 << 16))
    words.append(0)
    return b"".join(w.to_bytes(4, "little") for w in words).hex()


# Vidéotex: clear, title in double size, the lamp's row; then the row with the lamp on
MINITEL_PAGE = (b"\x0c\x1f\x42\x42\x1b\x4fDOMOTIQUE\x1b\x4c"
                b"\x1f\x46\x42Lampe du salon : \x19\x42eteinte").hex()  # fmt: skip
MINITEL_ON = b"\x1f\x46\x42\x18Lampe du salon : allum\x19\x42ee".hex()


def bridge(args):
    """The bridge: -chardev socket,id=domiot,host=127.0.0.1,port=P and -object."""
    chardev = next(a for a in args if a.startswith("socket,id=domiot,"))
    options = dict(o.split("=", 1) for o in chardev.split(",")[1:] if "=" in o)
    f, send = connect(f"tcp:127.0.0.1:{options['port']},nodelay={options.get('nodelay', 'off')}")
    BRIDGE.append(True)
    EMIT.append(send)
    send({"msg": "hello", "bridge": "domiot", "version": 1, "machine": "esp32c3-picsimlab",
          "features": ["run_until", "sleep", "pins", "serial", "power", "adc", "i2c",
                       "pwm", "rmt", "wire", "uart"]})  # fmt: skip
    fake = Fake()
    queries = {"clock": lambda: fake.now, "net_time": lambda: fake.net_time,
               "fired": lambda: fake.fired}  # fmt: skip
    # Like QEMU's main loop, queries are answered while the machine runs (the NTP
    # server asks for net_time while the firmware waits for its answer)
    inbox = queue.Queue()

    def read():
        for line in f:
            msg = json.loads(line)
            if msg.get("msg") == "query":
                value = queries.get(msg.get("what"), lambda: None)()
                send({"msg": "reply", "id": msg["id"], "value": value})
            else:
                inbox.put(msg)
        inbox.put({"msg": "quit"})

    threading.Thread(target=read, daemon=True).start()
    while True:
        msg = inbox.get()
        kind = msg.get("msg")
        error = None
        try:
            if kind == "setup":
                fake.serial_events = True
                fake.raw_uarts = list(msg.get("raw_uarts") or [])
            elif kind == "uart_in":
                # A Minitel firmware: Envoi (SEP A) after "1" turns the lamp on
                keys = bytes.fromhex(msg["data"])
                fake.typed += keys
                if fake.typed.endswith(b"1\x13A"):
                    send({"msg": "uart", "t": fake.now, "uart": int(msg["uart"]),
                          "data": MINITEL_ON})  # fmt: skip
            elif kind == "pin_in":
                fake.set_pin(int(msg["gpio"]), bool(msg["level"]))
            elif kind == "run_until":
                if msg.get("t") is not None:
                    fake.set("/machine/timegate", "deadline-ns", msg["t"])
                fake.conts += 1
                if fake.conts == fake.stall_at:
                    continue  # stuck: the clock stays, no stop ever comes
                if (0, 0x3C) in fake.i2c and not fake.drew:
                    # A firmware with an SSD1306: it lights the screen, draws a line
                    fake.drew = True
                    for data in ("00af", "0021007f", "00220007", "40" + "01" * 128):
                        send({"msg": "i2c", "t": fake.now, "bus": 0, "addr": 0x3C,
                              "data": data})  # fmt: skip
                if (0, 0x27) in fake.i2c and not fake.wrote:
                    fake.wrote = True  # a firmware with an LCD1602 writes "Hi"
                    send({"msg": "i2c", "t": fake.now, "bus": 0, "addr": 0x27,
                          "data": lcd_bytes("Hi")})  # fmt: skip
                if fake.raw_uarts and not fake.paged:
                    fake.paged = True  # a Minitel firmware draws its page
                    send({"msg": "uart", "t": fake.now, "uart": fake.raw_uarts[0],
                          "data": MINITEL_PAGE})  # fmt: skip
                if OUTPUTS and not fake.drove:
                    # A firmware that lights a LED on GPIO10, dims GPIO1 to 25 % and
                    # sends two WS2812 colours (red, then blue) on GPIO0
                    fake.drove = True
                    send({"msg": "pin", "t": fake.now, "gpio": 10, "level": 1})
                    send({"msg": "pwm", "t": fake.now, "channel": 0, "gpios": 1 << 1,
                          "duty": 25.0, "freq": 5000.0})  # fmt: skip
                    send(
                        {
                            "msg": "rmt",
                            "t": fake.now,
                            "channel": 0,
                            "gpios": 1 << 0,
                            "tick_ns": 50,
                            "symbols": ws2812_words([(255, 0, 0), (0, 0, 255)]),
                        }
                    )
                if fake.run():
                    send(stop_message(fake))
            elif kind == "quit":
                break
            elif kind == "adc_in":
                fake.adc[int(msg["channel"])] = int(msg["raw"])
            elif kind == "i2c_dev":
                fake.i2c[(int(msg.get("bus", 0)), int(msg["addr"]))] = msg
            elif kind == "wire_dev":
                fake.wire[(int(msg["gpio"]), msg.get("rom"))] = msg
            elif kind != "hello":
                error = f'unknown message "{kind}"'
        except (KeyError, ValueError) as exc:
            error = f"{type(exc).__name__}: {exc}"
        if error is not None:
            send({"msg": "error", "text": error})


def main():
    if failure := os.environ.get("FAKE_QEMU_FAIL"):
        sys.stderr.write(failure + "\n")
        sys.exit(1)
    args = sys.argv[1:]
    if "-nic" in args:
        REDIRECTS.update(redirects(args[args.index("-nic") + 1]))
    if "domiot-bridge,id=bridge,chardev=domiot" in args:
        bridge(args)
        return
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
