# 0024. Visitors without an account

- Status: Accepted
- Date: 2026-12-24

## Context

The studio is to go online: anyone opens the site, makes a small project and leaves,
without an account; nothing is saved, and the page says so. An account, later and
optional, will save projects.

The studio of `domiot studio --public-url` cannot be that site. Building a project runs
its author's code (PlatformIO's `extra_scripts`, ESPHome's external components), with the
server's rights; that server has Docker's socket, so it is root; and all its pages see the
same projects.

## Decision

- **One container per visitor.** `domiot online` serves the page and runs no project. Each
  visitor gets a container that holds a whole studio (`domiot visitor`): the build, the
  emulator and the files.
- **No network in it** (`--network none`). A stranger's program cannot attack another
  machine, send mail or mine. So the image brings everything: the tools, the Arduino core
  already compiled, and the libraries of the parts' examples. Another library is refused,
  with the reason.
- **No rights**: a user without rights, no capability, `no-new-privileges`, a read-only
  image; memory, processors and processes are limited, and the files are in that memory.
- **No port and no shared folder.** The messages pass through `docker run`'s standard
  input and output. What a container writes is not trusted: it reaches its own visitor's
  pages only, and nonsense stops it.
- **Nothing kept.** Closing the page loses the project; the server removes the container 15
  minutes after the last page left (a network cut, a reload), after an hour without a
  message, or after four hours. The page offers the project as a file, which opens again.
- **C++ only** for now. ESPHome downloads components during its builds, and Home Assistant
  needs Docker.

## Consequences

- The server keeps Docker's socket, so a flaw in `online.py` itself would be serious. It
  is kept small: it parses the pages' JSON and passes lines on.
- A container shares the server's kernel. A flaw of the kernel could let a visitor out:
  use a server for this only, keep it updated, and add gVisor (`--runtime runsc`) for a
  second wall.
- Each place costs up to 2 GB of memory: the number of visitors at once is limited, and the
  page of the next one waits for a place.
- Accounts will need storage, and the same containers.
