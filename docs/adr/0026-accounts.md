# 0026. Optional accounts in the online studio

- Status: Accepted
- Date: 2026-12-25

## Context

The online studio (ADR 0024) keeps nothing: a visitor's projects go with their container.
Who wants to come back needs their projects kept, on this device or another. Nobody must
be asked for an account to try domIOT.

## Decision

- **A name, a password, the projects, and nothing else.** No e-mail address: the server
  would have to send mail, and to protect the addresses. Instead, a recovery code is shown
  once when the account is made; it gives a new password, and a new code. Without the
  password and the code, the account is lost, and the page says so.
- **One SQLite file** (`domiot online --accounts FILE`). Passwords and recovery codes are
  kept as scrypt digests with a salt each, sessions as SHA-256 of random tokens. Without
  the option, the studio has no accounts and shows none.
- **The same containers.** A member's projects are copied into their container when it
  starts, and from it a moment after each change. A member has one container, shared by
  all of their pages, so two devices see the same projects and do not write over each
  other.
- **A project is a zip that the server does not open.** It comes from the member's
  container and goes back to containers of the same member. What a container answers is
  checked (names, digests, sizes) and can only change its own member's projects.
- **What was made before the account goes into it**, under another name if that one is
  taken.
- **Guessing is slowed down**: ten wrong passwords in ten minutes from one address, a
  hundred on one account, and five new accounts a day from one address.
- **Erasing is immediate**: the account, its sessions and its projects leave the file, whose
  free pages are rewritten. Its number is never given to another account.

## Consequences

- A project from someone else runs with the member's other projects in reach, as a program
  does on one's own computer: it could change or delete them.
- A stranger alone cannot shut an owner out: that takes a hundred wrong passwords, from ten
  addresses, and lasts ten minutes.
- The operator keeps people's data: the file needs backups, and a word on the site about
  who runs it. Backups keep an erased account until they are thrown away.
- `online.py` holds more than before, so the accounts are apart: `accounts.py` (the file)
  and `members.py` (the projects' way in and out).
