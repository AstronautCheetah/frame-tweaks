# English text changes to translate

`dev/i18n.py extract` adds to this each time it refreshes the template: each text that's new, or
whose English changed, with where it is (as of that change) and, for a changed one, what it was.
An entry goes by itself once every language has its text translated (`dev/i18n.py update`,
`import`): what's here is the translation work waiting for the next release (`dev/i18n.py todo`).
`dev/i18n.py export` hands translators what a changed text was, and its old translation, to
adjust. Texts are JSON strings (`\n` is a new line). Don't edit by hand.

## 2026-12-04
- New in `packs/bugfixes/stuck-buttons/README.md`
  - now: "A Bluetooth keyboard or mouse that loses a release keeps that key or button down for every app. On a Frame, a mouse button held that way sent clicks to desktop mode or the dashboard instead of the window being used, desktop mode took all input, and windows looked frozen until Unstick or a restart."
- New in `packs/bugfixes/stuck-buttons/README.md`
  - now: "A small background service watches Bluetooth keyboards and mice. When one keeps a key or button down for 15 seconds without sending anything else, the release got lost on the way: it lets go of it, as Arrow Pad's Unstick does on a tap, and gives back the input desktop mode took meanwhile."
- New in `packs/bugfixes/stuck-buttons/README.md`
  - now: "Lets go of a key or mouse button a Bluetooth keyboard or mouse still holds after losing its release"
- New in `packs/bugfixes/stuck-buttons/README.md`
  - now: "Release stuck Bluetooth keys"
- New in `packs/bugfixes/stuck-buttons/frame-tweaks-stuck-buttons:263`
  - now: "Stuck key released"
- New in `packs/bugfixes/stuck-buttons/frame-tweaks-stuck-buttons:272`
  - now: "{what} stayed held down after its release got lost, so clicks and typing went to the wrong window: released."
- New in `packs/bugfixes/stuck-buttons/frame-tweaks-stuck-buttons:291`
  - now: "Desktop mode has taken all input, so other windows don't get it: tap Unstick in Arrow Pad, or Right Ctrl on a keyboard."
- New in `packs/bugfixes/stuck-buttons/frame-tweaks-stuck-buttons:302`
  - now: "watching: no Bluetooth keyboard or mouse connected"
- New in `packs/bugfixes/stuck-buttons/frame-tweaks-stuck-buttons:304`
  - now: "watching {devices}"
- New in `packs/bugfixes/stuck-buttons/install.sh:14`
  - now: "Stuck Bluetooth keys and buttons are now released by themselves: %s"
