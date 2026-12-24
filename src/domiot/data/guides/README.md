# What each part is for, and its C++ example

One entry per part type, in files by category. `src/domiot/guides.py` reads them; the
studio shows them in the settings of a part, and its "Insérer le code" button puts the
example in the project's `main.cpp`. They are in French, like the studio.

These examples end up in people's own projects: this folder is under the Apache License,
Version 2.0 (see `examples/LICENSE`), not domIOT's AGPL-3.0.

```yaml
bh1750:
  use: What it is for, in two sentences.
  wiring: What to know to wire it.
  bridged: c3          # the emulator reads it on the ESP32-C3 only (left out: every chip)
  code:                # left out: no example yet, or a part no program drives
    libraries: [claws/BH1750@^1.3.0]   # for lib_deps
    includes: [Wire.h, BH1750.h]
    globals: |         # before setup()
    setup: |           # at the end of setup()
    loop: |            # at the end of loop(); never delay(): several parts share it
  test:                # how CI runs it (tools/run_guides.py)
    part: {}           # the part's settings
    world: {light: 300 lx}
    events: [{at: 5s, do: essai.press, for: 1s}]
    serial: ["300 lx"] # regular expressions, each found in what the program prints
    output: "on"       # and in what the emulated part shows
```

`code` can be a list: the first item whose `when` matches the part's settings is used
(it can have its own `bridged`).

No `tone()` in an example yet: the emulator does not give back the LEDC's clock register, and
the core's `tone()` aborts on it.

In the code, `$id` and `$ID` are the part's name, `$pin` its GPIO, `$pin_red` the one of a
role, `$address`, `$count`… its settings (`${min_pulse*1e6}`: in microseconds), `$sda`,
`$scl`, `$sclk`, `$mosi`, `$miso` its bus, `$wire` the I2C port, `$mode` the `pinMode` of an
input, `$on` and `$off` its levels, active or not, `$rotation`, `$narrow` and `$wide` a screen's sides. `${pin_reset|-1}` has a default; without
one, a line about an optional pin that is not wired is left out. `$begin_bus` starts the bus,
once.
