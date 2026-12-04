---
title: Release stuck Bluetooth keys
emoji: 🖱️
category: Hardware
tier: core
summary: Lets go of a key or mouse button a Bluetooth keyboard or mouse still holds after losing its release
what: >-
  A small background service watches Bluetooth keyboards and mice. When one keeps a key or button
  down for 15 seconds without sending anything else, the release got lost on the way: it lets go
  of it, as Arrow Pad's Unstick does on a tap, and gives back the input desktop mode took
  meanwhile.
why: >-
  A Bluetooth keyboard or mouse that loses a release keeps that key or button down for every app.
  On a Frame, a mouse button held that way sent clicks to desktop mode or the dashboard instead of
  the window being used, desktop mode took all input, and windows looked frozen until Unstick or
  a restart.
author: Frame Tweaks
icon: {theme: input-mouse}
changes: >-
  `~/.local/bin/frame-tweaks-stuck-buttons`, user service `frame-tweaks-stuck-buttons`
access: >-
  Reads Bluetooth keyboards and mice (only whether something was sent, not what), and writes a
  key's release to the one that holds it (the input group, as Arrow Pad's Unstick does)
survives_updates: Yes (everything is in your home folder)
undo: "`./install.sh uninstall stuck-buttons`"
test: {offline: true}
processes: [~/.local/bin/frame-tweaks-stuck-buttons]
---
# Release stuck Bluetooth keys

<!-- generated:intro (dev/gen-docs.py, from each tweak's README front matter) -->
A small background service watches Bluetooth keyboards and mice. When one keeps a key or button down for 15 seconds without sending anything else, the release got lost on the way: it lets go of it, as Arrow Pad's Unstick does on a tap, and gives back the input desktop mode took meanwhile.

**Why on a Steam Frame:** A Bluetooth keyboard or mouse that loses a release keeps that key or button down for every app. On a Frame, a mouse button held that way sent clicks to desktop mode or the dashboard instead of the window being used, desktop mode took all input, and windows looked frozen until Unstick or a restart.
<!-- /generated:intro -->

## Install

Tick it in the Frame Tweaks window, or:

```sh
./install.sh install stuck-buttons
```

It starts at once and with every login after.

## Use

Nothing to do. When it lets go of something, a notification says what, and the Unstick log
(`~/.local/state/frame-tweaks/logs/unstick.log`) has a line for it. Its status line names the
Bluetooth keyboards and mice it watches.

## How it works

- **Only Bluetooth devices,** whose radio link is where releases get lost. A USB or built-in device
  is left alone.
- **Stuck means silent.** A key really held down repeats (the kernel sends an event every few tens
  of milliseconds), and a mouse moved with a button held sends motion. A key or button that has
  stayed down 15 seconds with nothing at all from its device lost its release. The one case it
  gets wrong: a mouse button held down with the mouse dead still for 15 seconds, which then ends
  early.
- **Letting go** writes the release to the device's own input node, so every app gets it as if
  the device had sent it: the same as Arrow Pad's Unstick. It never touches Right Ctrl, which in
  desktop mode turns its input grab on and off.
- **Desktop mode's input grab:** if desktop mode's window says it has taken all input ("Press
  right control to ungrab input", in its language) once something was let go of, it taps Right
  Ctrl to give it back and checks that it did, as Unstick does.

## Good to know

- Arrow Pad's **Unstick** still covers what this doesn't: a modifier stuck inside SteamVR's
  compositor, which no key event clears
  ([docs/research/stuck-modifiers.md](../../../docs/research/stuck-modifiers.md)).

<!-- generated:changes (dev/gen-docs.py, from each tweak's README front matter) -->
## What it changes

- **Survives SteamOS updates:** Yes (everything is in your home folder)
- **Changes:** `~/.local/bin/frame-tweaks-stuck-buttons`, user service `frame-tweaks-stuck-buttons`
- **Unusual access:** Reads Bluetooth keyboards and mice (only whether something was sent, not what), and writes a key's release to the one that holds it (the input group, as Arrow Pad's Unstick does)
- **Undo:** `./install.sh uninstall stuck-buttons`
<!-- /generated:changes -->

---
Check: `./install.sh status stuck-buttons` · Remove: `./install.sh uninstall stuck-buttons`
