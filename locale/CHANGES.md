# English text changes to translate

`dev/i18n.py extract` adds to this each time it refreshes the template: each text that's new, or
whose English changed, with where it is (as of that change) and, for a changed one, what it was.
An entry goes by itself once every language has its text translated (`dev/i18n.py update`,
`import`): what's here is the translation work waiting for the next release (`dev/i18n.py todo`).
`dev/i18n.py export` hands translators what a changed text was, and its old translation, to
adjust. Texts are JSON strings (`\n` is a new line). Don't edit by hand.

## 2026-12-30
- New in `lib/common.sh:307`
  - now: "Arch Linux ARM's mirrors didn't answer for %s (no network, or it dropped for a moment): try again"
- New in `packs/core/snip/frame-snip:1517`
  - now: "Hold ✕ to close Narrate"
