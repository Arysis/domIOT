# Changelog

All notable changes to domIOT. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[Semantic Versioning](https://semver.org/) (before 1.0, a minor version may break
project files or the API, and says so here).

## [Unreleased]

### Added

- "Send to my board" in the studio (ADR 0028): the program is built, then written over USB from
  the browser on an ESP32, ESP32-S3, ESP32-C3, ESP8266 or Arduino; a Pico gets its `.uf2` file. A
  connected project asks for the real Wi-Fi and builds a copy: its files do not change.
- The ESP8266 (NodeMCU v2, WEMOS D1 mini), in C++, built and sent to the real board but not
  simulated: `domiot new --firmware arduino --chip esp8266`.
- Arduino Uno, Nano, Pro Mini and Mega 2560, played by an emulator of ours, `domiot-avr`
  (ADR 0025): in the studio, `domiot new --firmware arduino --chip uno|nano|mega`, and
  Wokwi's diagrams. The parts' C++ examples adapt to them.
- The Raspberry Pi Pico, in an emulator of ours, `domiot-rp2040` (ADR 0027): in the studio,
  `domiot new --firmware arduino --chip pico`, and Wokwi's diagrams, with every C++ example.
- Ten more boards: NodeMCU-32S, WEMOS D1 mini ESP32, LILYGO T-Display, Waveshare ESP32-S3-Zero
  and ESP32-C3-Zero, Adafruit QT Py ESP32-C3, and with the Pico's chip the Pico W (without its
  Wi-Fi), XIAO RP2040, Waveshare RP2040-Zero and Arduino Nano RP2040 Connect.
- Linux on ARM64 (a Raspberry Pi with a 64-bit system) and Macs, Intel and Apple Silicon.
  `domiot emulator install` installs the emulators that exist for the computer and names the
  others.
- C++ examples for the 13 parts that had none: GPS, infrared and 433 MHz remotes, MP3
  player, speaker, microphone, battery gauge, energy meter, e-paper, Nextion and Minitel.
- Optional accounts in the online studio (ADR 0026): a name and a password, without an e-mail
  address, keep the projects from one device to the next. `domiot online --accounts FILE`.
- The MAX17048 battery gauge answers on I2C, from the run's battery.
- The studio's cables go where you put them: drag a stretch or a point of one, double-click to
  add or remove a point, choose its colour, or bring the automatic path back. The supply
  cables too. It is kept in `editor.json`; `domiot.yaml` does not change. A cable is also
  made in clicks: a pin, a click for each point, the other pin.
- Seventeen more parts, 117 in all, most with a C++ example: 74HC595 shift register, MCP23017 and PCF8574
  expanders, PCA9685 and ADS1115, transistors and resistors to place yourself (ADR 0029),
  7-segment display, DS3231, SHT40, BME680, VL53L0X, LD2410 presence radar, fingerprint reader,
  Linky meter, LM2596 and MT3608 converters. `through` now chains parts, and a button or a
  potentiometer can be read by an expander: `through: extension.a0`.
- Seven more, 124 in all, that the emulators play by themselves (ADR 0030): HC-SR04 ultrasonic
  sensor, HX711 scale, 4x4 keypad, TM1637 display, YF-S201 flow meter, SCT-013 current clamp, and
  a microSD card, whose files are in the run's folder at the end.
- The world has a `distance`, which the VL53L0X and the HC-SR04 measure, a `weight` and a `flow`.
- In the studio: redo (Ctrl+Y), duplicate a part (Ctrl+D), move it with the arrows, and a "?"
  button that sums up how to use the plan. The cables of the selected part stand out from
  the others, and the settings no longer cover the part they are about.

- In the studio, several parts at once: draw a frame around them with Shift held (or with the
  toolbar's button), or Shift and click each one. They move, are duplicated and are deleted
  together, with their breadboard or from hole to hole. Ctrl+A takes everything.
- A cable's end is pulled to another pin: a GPIO, another part, a hole of the breadboard, or
  another GND or 3V3 of the board for a supply. The cable keeps its colour, and `domiot.yaml`
  follows.

### Changed

- **License: AGPL-3.0** instead of Apache-2.0 (ADR 0021). The examples and the files of a
  new project stay under Apache-2.0: your projects are yours. What was published before
  stays under Apache-2.0. The web pages link to the source code.
- The studio and the editor have a new page, in French: the code on the left, the plan on
  the right, a + button with the parts by category and a search. The boards and the 59
  parts are drawn as they look (16 drawings from Wokwi Elements, MIT; the others are
  domIOT's, `tools/part_art.py`). Bus parts wire to the board's pins like the others; the
  supply wires are drawn by themselves; Ctrl+Z undoes. During a run the LEDs light up,
  the screens show their picture, a click presses the drawn button and the log is at the
  bottom. ▶ plays at once, in real time unless told otherwise. Parts placed with the
  older editor are placed again (their places were for plain boxes). The command line
  stays in English.
- The run's page (`domiot run --ui`) is in French or in English, like the studio, and the
  comments of a new ESPHome project are in French, like those of a C++ one.
- The three regulators and the TP4056 are drawn with their real cases and pins.
- Saving the plan writes only the lines of `domiot.yaml` that changed: its comments, blank
  lines and order stay.
- Building is quicker. A run whose firmware did not change starts without asking the build
  tool; the PlatformIO projects share the objects they compile (`platformio-objects` in
  domIOT's data folder, 3 GB at most), so a new project does not compile the Arduino core
  again; ESPHome in Docker compiles in its volume instead of the project's folder, which is
  slow on Windows. `domiot build` always builds.
- While it builds, the studio says what is going on (tools, libraries, files compiled), for how
  long, and how long it usually takes, with a progress bar.
- The studio builds a project ahead, in the background, when it is opened and after each save:
  ▶ then starts at once, and the program's mistakes show on their lines before a run. It does
  so for the projects created or run on this computer, once the tools are installed;
  `--no-build-ahead` turns it off. `domiot build --if-changed` is what it calls.
- A run started from the studio, of a project without `services`, uses domIOT's own MQTT broker
  instead of waiting for Mosquitto in Docker (`--run-args "--broker mosquitto"` to keep it).
- The studio's page reconnects by itself when the connection is cut, and keeps what was not
  saved. Its files are compressed, and sent again only when they change. Ctrl+Enter also stops
  the simulation.

### Fixed

- A push button in the studio follows the mouse, as a real one follows the finger: pressed while
  the left button is down, released when it is let go, without opening its settings (a click on
  its name does). A quick click was lost: it pressed and released between two looks of the
  program, so the button now stays pressed for 100 simulated milliseconds at least, and released
  as long before the next press: two clicks in a row are two clicks. The panel's
  "Press" is held the same way, and "Release" is gone. The same goes for a limit switch, a
  touch sensor, a joystick and an encoder's button.
- The code review of December 2026. In the studio: what is drawn while the plan is being saved
  is still marked as to save. Online: a container that stops reading holds up nobody else, what
  changed just before a page closed goes to the account, a saving that failed is tried again,
  a stranger's wrong passwords no longer shut an account's owner out, and an erased account's
  number is never given to another one. A WebSocket message in endless empty pieces is refused,
  and so is a speed that is not finite. Two projects built at the same time take turns: they
  could fail on the objects they share.
- About one new ESPHome project in 200 was built again at each run: its random key read like a
  path outside the project.
- A `domiot.yaml` whose parts, buses or power are not lists or mappings opens as text with the
  line to correct. The studio failed on it or, for `parts: {...}`, showed an empty plan without
  an error, and saving erased the file. `domiot check` no longer fails on a bus that is not a
  mapping.
- Two pages on one project, or a text editor beside the studio: saving over a version that the
  page has not read asks which one to keep, instead of erasing the other.

### Added

- The studio online, without an account (`domiot online`, `deploy/online/`, ADR 0024): each
  visitor gets a container without network, and nothing is saved, which the page says.
- A project can be downloaded as a .zip and opened again, from the studio's first page.
- The studio in English: a button goes from one language to the other, and a browser that is not
  in French starts in English. The parts' explanations are translated; the C++ examples and the
  new project's program keep their French comments.
- The studio's first page: three steps for a first project, the last saved projects first with
  their board, and a menu to rename, copy or delete one. A deleted project goes to a trash
  (`.trash` in the studio's folder), from where it comes back. A new project is named as you
  type it, and can start with a thermometer, a light or motion sensor, a screen or a servo,
  its example already in the program.
- `domiot prepare [arduino] [esphome]`, and a button on the studio's first page: the emulator
  and the build tools (about 4 GB) are downloaded before the first project, not during its
  first run.
- Wires between parts (ADR 0023): the board drives a relay, a relay board, a MOSFET or a solid
  state relay, and that switch feeds a pump, a valve, a motor or a lamp (`through: relais.no`).
  In the studio, pull the wire from the pump to the relay's NO or NC; the pump's C++ example
  then drives the relay's pin.
- A breadboard on the studio's plan, in the + button's "Montage": the legs of a part dropped on
  it go in the holes, and wires go from hole to hole, to the board or to a part. What the holes
  join becomes the pins of `domiot.yaml`; a short circuit is said at once.
- 24 parts that act, and what they do: water and peristaltic pumps, heater, Peltier module,
  fan, humidifier, 12 V LED strip, MOSFET module, solid state relay, board of 1 to 8 relays,
  latching and motorised valves, electric strike, magnetic lock, roller shutter motor with its
  limit switches, linear actuator, continuous servo, DRV8833 with two motors, drone motor,
  brushless motor with its ESC (it must be armed), siren, warning light; and two contacts,
  the limit switch and the float switch. Each has its drawing, its explanation and a C++
  example that CI runs on the three chips.
- The parts act on the simulated world (ADR 0022): a pump wets the soil, a heater warms the
  air, a fan and a Peltier module cool it, a humidifier raises the humidity, and the sensors
  of the project read it, so a program that waters until the soil is wet can be tried whole.
  `effect` sets how much a minute, 0 turns it off; a `solenoid_valve` has it too, off unless
  set. A value set by hand in the studio wins.
- 17 parts: slide switch, 8-way DIP switch, rotary encoder (KY-040), rotary and slide
  potentiometers, joystick, bar of ten LEDs, two-pole relay, photoresistor, NTC thermistor,
  BMP180, MPU-6050, DS1307 clock, FT6206 touch panel, and the Nokia 5110, MAX7219 and SH1107
  screens. Each has its drawing, its explanation and a C++ example that CI runs on the three
  chips. In the studio a click turns, slides or tilts them. New scenario actions: `set_40`
  for a potentiometer, `turn_right`, `on_3` (a DIP switch), `tilt_left`, `touch_120_160`.
- 14 boards: ESP32 DevKit V1, ESP32-CAM, ESP32-2432S028R (the "Cheap Yellow Display"),
  LOLIN32 Lite, MCH2022 Badge, ESP32-C3-DevKit-RUST-1, XIAO ESP32C3 and ESP32S3, ESP32-C3
  SuperMini, Arduino Nano ESP32, ESP32-S3-BOX and BOX-3, M5Stack CoreS3 and Deneyap Kart v2,
  with their own pins and drawing. A pin that the board uses (its screen, its LED) says so.
  What such a board carries is simulated once you add it as a part on those pins.
- `domiot import-wokwi` knows these parts and boards, and the SPI bus (ILI9341, ST7789,
  Nokia 5110, MAX7219, RC522).
- The parts work on the three chips: the sensors (I2C, SPI, one wire, analog), the screens,
  the LED strips, the motors, the buzzer and the remotes that reached the program on the
  ESP32-C3 only now do on the ESP32-S3 and the classic ESP32 too (emulator v9.2.2-domiot.15:
  run `domiot emulator install` again). An analog part gives the program its voltage with each
  chip's own calibration. CI runs the C++ examples on each chip.
- What each part is for and how to wire it, in the studio's settings of the part.
  Most have a C++ example: "Insérer le code" puts it in `main.cpp` with the pins,
  address and settings of the drawing, and its libraries in `platformio.ini`. CI builds and
  runs every one of them in the emulator (`tools/run_guides.py`). They are under Apache-2.0,
  like the files of a new project.
- Projects in C++: `domiot new --firmware arduino` (ESP32-C3, ESP32-S3 or classic ESP32)
  writes the usual Arduino project, `firmware/src/main.cpp` and `platformio.ini`, with no
  scenario and no Home Assistant. It is what the studio proposes first.
- The studio has a real code editor (CodeMirror 6, MIT, bundled by `tools/codemirror`):
  colours, search and replace, folding, undo per file, Arduino's functions proposed and
  explained. The compiler's errors and the project's problems are shown on their lines.
- The studio's serial monitor (all that the program prints) and the build's output, as it
  comes. Ctrl+Enter runs; the code can be saved during a run, for the next one.
- A scenario is optional: `domiot run --free`, or a project without any, runs the firmware
  and leaves the parts to you.
- The control API's `set`: a quantity of the world (temperature, light…) by hand during a
  run, `null` to follow the scenario again; the state has `world`, the log a `world`
  event. The studio's sliders use it.
- `domiot studio [DIR]`: a small server that stays open on a folder of projects. The
  page lists them (a system's devices too), creates a new one from `domiot new`'s
  template, opens one in the wiring editor, and edits its text files in a Code tab:
  the firmware (ESPHome YAML, Arduino or ESP-IDF code), the scenarios (a new one from
  a template), Home Assistant's configuration, `domiot.yaml` itself (the drawing
  follows it). The Run button is the editor's. Only the project's text files are
  reachable, never `.domiot/`, the build folders or a link out of the folder.
  `domiot edit` gets the Code tab too. Systems too: a new one (its devices from the
  template), a device more, `system.yaml` in the page, and a run of all the devices
  with their console lines.
- The studio on a server: `--public-url https://…` (behind an HTTPS proxy; the studio
  still listens on 127.0.0.1) and a password (`DOMIOT_STUDIO_PASSWORD` or
  `--password-file`) instead of the link's token, with 30-day sessions and wrong
  passwords slowed down then refused. `deploy/`: a Dockerfile and a Docker Compose
  with Caddy for HTTPS. Guides: `docs/fr/vps.md`, `docs/en/vps.md`.

### Fixed

- A Wokwi diagram for the ESP32-S3-DevKitC-1 was refused, and a diagram that lists a part
  like `board-ssd1306` before its board too.
- A RGB LED driven by `analogWrite(pin, 255)` shows 255, not 256.
- Arduino's `tone()` and `ledcReadFreq()` no longer crash the emulated ESP32-C3
  (emulator v9.2.2-domiot.14: run `domiot emulator install` again).
- `pip install -e .` in a clone where an example was built with ESPHome failed on Windows
  (`WinError 1920`): it copied the example's build. The wheel no longer takes what git
  ignores, nor a `secrets.yaml`.
- The studio with two pages open (a PC and a phone): each page saves to the project it
  opened, no longer to the last one opened anywhere. A run goes on when another page
  opens another project, and a page reloaded during a run finds its Stop button again.
- A `domiot.yaml` or `system.yaml` that is not valid YAML no longer locks the studio:
  the project opens in Code, with the error, and the drawing cannot overwrite it.
- The studio refuses the password that `deploy/env.example` used to hold; the example is
  now empty.
- Stopping a system's run, or the studio with `docker stop`, removes the run's Mosquitto
  and Home Assistant containers and stops its emulators.
- A system's run ends when Home Assistant stops answering, instead of waiting forever.
- Wrong passwords only block the address they come from, and connections that never log
  in are limited to 50.
- The first build of an ESPHome project with Docker took more than 15 minutes on Windows,
  and the studio gave up: ESP-IDF and the toolchains are now in a Docker volume,
  `domiot-esphome-cache`, shared by all the projects, and the studio waits up to an hour.
- The editor sends nothing to a run before it is ready (the actions and the sliders wait),
  and says that the firmware is being built.
- The editor checks the project again when any file is saved in Code, not only
  `domiot.yaml`: a corrected firmware no longer keeps its old error.

## [0.3.0] - 2026-12-23

Milestones M7 to M17 (phases 2 and 3 of ADR 0015 and the phase 3 plan): ESPHome and
Home Assistant, sensors and outputs, the Minitel, the voice assistant, the
drag-and-drop editor, the parts of lots A and B, several devices on one clock. There
is no 0.2.0 release: phase 2 was never tagged, its changes are in this one. Like
0.1.0, it is on GitHub only (not on PyPI), and the Windows emulator is not signed
(decision of 2026-12-22). The emulator it installs is DomIOT-qemu v9.2.2-domiot.13
(Linux and Windows; no macOS build of it yet).

### Added

- Several devices on one clock (M17): `domiot run` on a folder with a `system.yaml`
  plays its projects together, each on its own emulator, with one Mosquitto and one
  Home Assistant (each ESPHome device with its own MAC). A check may wait for another
  device's action (`after detecteur/pir.motion`). `examples/maison`: a motion
  detector and, on a second ESP32-C3, the light that follows it through Home
  Assistant.
- `domiot new DIR [--chip c3|s3]` (M13): a small ESPHome project that runs at once and
  passes `domiot check --strict` (a push button toggles a LED, Home Assistant sees
  both), to add one's parts to. Guides: `docs/en/new-project.md` and, step by step,
  `docs/fr/creer-un-projet.md`, whose project the tests check.
- The `tft` part (M13): a colour screen on SPI (ILI9341, ILI9342C, ST7789). The web UI
  and the run's folder get its picture as a PNG, at most once per simulated second.
- `domiot edit [DIR]` (M14): the project's wiring, drawn with the mouse in the browser.
  Parts are dragged from the catalogue onto the sheet and wired to the board's pins, to
  a bus or to each other's power connectors; a form sets them up; `domiot check` runs
  as one draws. Saving writes `domiot.yaml` (only its top comments are kept) and
  `editor.json`, where the parts sit on the sheet.
- Running from the editor (M15): Run saves the drawing and plays a scenario of the
  project (`domiot run --ui` underneath); the parts show their state on the drawing
  (switches, outputs, sensors, the battery), pin wires turn green when high, the form
  of a part offers its actions (post a letter by hand), the run's events scroll by.
  Play, Pause, speed and Stop as in the run's page. `domiot edit --run-args` passes
  arguments to these runs (`--qemu`, `--flash`, `--days`...).
- Import Wokwi in the editor (M15): a `diagram.json`'s board and wiring replace the
  drawing's, for review before saving; the firmware and services stay.
- The voice assistant example shows what Assist heard and answered on the BOX-3's
  screen, and its button (BOOT, GPIO0) is read by interrupt: the ESP32-S3's GPIO
  interrupts and GPSPI2 are emulated (DomIOT-qemu).
- Parts, batch A (M16). Inputs the scenario drives: `vibration_sensor` (SW-420,
  `shake`/`still`), `touch_sensor` (TTP223, `touch`/`release`), `flame_sensor`
  (`flame`/`no_flame`, active low), `tilt_switch` (`tilt`/`level`), `sound_sensor`
  (KY-038, `noise`/`quiet`); a module's `active: low` turns its output around.
  Analog sensors on an ADC pin, which follow the world: `soil_moisture`, `rain_sensor`,
  `mq2` (gas) and `mq135` (CO2). The `scd40` on I2C (CO2, temperature, humidity) and
  the `solenoid_valve`. The world gets `soil_moisture`, `rain`, `co2` and `gas`, and
  `follows world.<quantity>` checks read them. `examples/serre-connectee`: a greenhouse
  in ESPHome that waters itself, played over a week.
- Parts on a UART (M17): `pzem004t` (a mains meter, Modbus RTU, which reads the
  world's new `power`), `gps` (GGA and RMC sentences once a second), `dfplayer` (the
  track, volume and play state it was told) and `nextion` (the page and the
  components' texts and values; `display of ... shows` reads it). The emulator
  answers them by itself from tables domIOT sends (DomIOT-qemu's `uart_dev`), so a
  Modbus request gets its reply in time. `examples/atelier`: a workshop meter on an
  ESP32-S3, a PZEM on UART1 and a Nextion on UART2.
- Motors and remote controls (M17): `stepper_a4988` (step and dir), `stepper_uln2003`
  (a 28BYJ-48's four coils), `dc_motor` (a L298N channel: ENA's PWM, IN1 and IN2);
  `ir_transmitter` and `rf_transmitter` on the RMT, which decode the NEC and RC Switch
  codes the firmware sends and count them. `examples/salon`: two buttons send an
  infrared and a 433 MHz code, start a fan and turn a curtain's stepper.
- An RFID reader (M17): `rc522` on SPI, with the cards of the project (`cards:`, a
  name and a 4-byte UID each). The scenario's `present_<card>` holds a card to it and
  `remove` takes it away; the emulator answers the firmware's reads by itself
  (DomIOT-qemu's `spi_dev`). `examples/badge`: Alice's card opens a door's strike.
- Remote control receivers (M17): `ir_receiver` (NEC codes) and `rf_receiver` (RC
  Switch protocol 1), with the codes of the project (`codes:`). The scenario's
  `receive_<code>` sends one; the emulator's RMT records it for the firmware
  (DomIOT-qemu's `rmt_in`). `examples/telecommande`: a TV remote toggles a lamp and
  a 433 MHz wall button a LED.

- `domiot import-wokwi diagram.json [dir]` (M12): a `domiot.yaml` from a Wokwi circuit,
  following the wires (and resistors) from each part to the board's GPIO.
- A GitHub Action (M12, `action.yml` at the root): `uses: Arysis/domIOT@<tag>` installs
  domiot and its emulator, builds the firmware, plays a scenario, fails the job when a
  check fails, uploads the logs and writes the checks to the job summary.
- Plain ESP-IDF firmware (M12): `firmware: {idf: <project folder>}` is built with
  `idf.py build` (yours, else the pinned `espressif/idf:v5.5.7` image) and the images of
  `build/flasher_args.json` are merged. `firmware: {binary: <flash image>}` boots a
  ready image. `examples/veilleuse-idf`. `firmware: {arduino: ...}` is refused by
  `domiot check` until domiot builds sketches.
- ESPHome firmware (M7): `firmware: {esphome: ...}` in `domiot.yaml`, built with
  `esphome compile` (the command or its Docker image). The device reaches the run's
  Home Assistant through the native API (`api: outgoing_connection`), without MQTT.
- The `ha_state within W after part.action` check.
- `examples/boite-aux-lettres-esphome`: the mailbox in ESPHome.
- I2C parts (M8, ADR 0016): BME280, AHT20, SHT31, BH1750, INA219 and the SSD1306
  screen, played by the emulator from tables domIOT sends (needs DomIOT-qemu with the
  bridge's `i2c` feature). The part contract v1: a description and a model module.
- The scenario's `world:` (temperature, humidity, pressure, light) and the
  `<entity> follows world.<quantity> within <value> <unit>` check. Units °C, lx, hPa.
- The web UI shows the sensors' values and the screens; a run saves each screen as
  `display-<id>.png`.
- `examples/station-meteo`: a weather station in ESPHome.
- Outputs (M9, ADR 0017): LED (on a pin or PWM), RGB LED (`pins: {red, green, blue}`),
  WS2812 strip, relay, servo, buzzer, and the LCD 16 x 2 / 20 x 4 on I2C (PCF8574). The
  emulator reports the LEDC's PWM and the RMT's transmissions (needs DomIOT-qemu with
  the bridge's `pwm` and `rmt` features). A run logs each change as an `output` event;
  the web UI shows them; the energy model counts what they draw on the 3.3 V and 5 V
  rails.
- The PIR motion sensor, a scenario input: `pir.motion`, `pir.still`.
- The `output [of <part>] within W after part.action` check.
- `examples/veilleuse`: a night light in ESPHome (PIR, WS2812, relay, LED, LCD).
- DS18B20 (1-Wire, several on one pin), DHT22 and DHT11, played by the emulator from
  the virtual clock (needs DomIOT-qemu with the bridge's `wire` feature).
  `examples/station-meteo` reads a DS18B20 and a DHT22. The run's header line `i2c`
  is now `sensors`.
- SPI buses (`{type: spi, mosi, sclk}`) and the `epaper` screen (SSD1680/SSD1681, black
  and white), saved as `display-<id>.png` and shown in the web UI (needs DomIOT-qemu
  with the bridge's `spi` feature). Parts on several pins may leave some out
  (`pins: {cs, dc}`).
- The classic ESP32 (M10, ADR 0018): the `esp32-devkitc-v4` board, run in
  `qemu-system-xtensa` (needs DomIOT-qemu with the ESP32's sleep and bridge). `domiot
  emulator install` installs it too, when the pinned release has it.
- The Minitel part, on a UART: its Vidéotex screen in the run's log, the web UI and
  `display-<id>.txt`; its keys as scenario actions (`minitel.envoi`); `domiot ctl type`
  and the web page's keyboard to type on it (needs the bridge's `uart` feature).
- The `display of <part> shows "TEXT" at end | within W after part.action` check.
- `services.home_assistant.watch`: entities whose changes count for `ha_state` checks.
- `examples/minitel`: a Minitel showing Home Assistant's states over MQTT.
- The ESP32-S3 (M11, ADR 0019): the `esp32-s3-devkitc-1` board, run in
  `qemu-system-xtensa` on the emulated Ethernet (ESPHome's `ethernet: type: OPENETH`).
- I2S audio: the `microphone` part plays the project's WAV files (`sounds:`, the
  scenario's `say_<name>`), the `speaker` part saves what the firmware plays as
  `speaker-<id>.wav` (needs DomIOT-qemu with the bridge's `i2s` feature).
- `services.home_assistant.assist`: Whisper and Piper in Docker for Home Assistant's
  Assist, in the project's language.
- The `ha_state of <entity> within W after part.action` check.
- `examples/assistant-vocal`: a voice assistant in ESPHome that turns a lamp on.

## [0.1.0]

The first release: the MVP of [ADR 0003](docs/adr/0003-mvp.md), milestones M1 to M6.
Install it from this release's wheel (see the README's quick start); it is not on PyPI.

### What it does

- **`domiot run`** plays a scenario on the real firmware of an ESP32-C3 (Arduino 2, 3
  or 4, PlatformIO) in [DomIOT-qemu](https://github.com/Arysis/DomIOT-qemu), on a
  simulated clock: deep sleeps are skipped, wake-ups on a timer or a GPIO, the
  scenario's actions at their time. A week of the mailbox example takes 1.5 minutes
  in the CI, under 4 on a Windows PC with Docker Desktop (M1).
- **A closed network** for each run: its own Mosquitto in Docker (or a built-in broker),
  NTP with the simulated date, nothing else reachable (M2a).
- **Home Assistant** in Docker on the simulated clock, with the project's configuration
  and its MQTT integration; its notifications in the run's log (M2b).
- **The sensor bridge** between domiot and the emulator: pins, power states, ADC (M3a).
- **The energy model**: an 18650 cell, the board's currents per power state, the
  regulator, dividers and pull resistors, a solar panel with PVGIS sunshine and the
  scenario's weather; the firmware reads the battery on its ADC; `energy.csv` and
  battery checks. "Not calibrated" until the board is measured on the bench (M3b).
- **The control API** (WebSocket on 127.0.0.1, a token per run) and `domiot ctl`:
  pause, resume, run until, speed, act on a part, state, events (M4).
- **The web UI**, `domiot run --ui`: play, pause, speed, the parts to click, the
  battery curve, the timeline, the serial console, the checks; more days after the
  scenario's end (M5).
- **`domiot check`**, **`domiot compare-runs`**, **`domiot build`**,
  **`domiot emulator install`** (the tested emulator, checked against its SHA-256),
  **`domiot example`** (copies the mailbox example) (M6).

### Known limits

- One board is emulated: the ESP32-C3. Open Wi-Fi networks only.
- The example's board currents come from datasheets ("not calibrated").
- With Home Assistant, a week takes 3 to 4 minutes under Windows (its clock is most of
  it).
- The Arduino 4 firmware sometimes misses one MQTT send in a week
  ([compatibility](docs/compatibility.md)).
- The Windows emulator (`qemu-system-xtensa.exe`) is not code-signed. `domiot emulator
  install` downloads it with Python, checks its SHA-256 and keeps it out of the browser,
  so SmartScreen does not show; a signature may come after the MVP.
