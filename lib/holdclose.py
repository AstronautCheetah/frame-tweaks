"""Hold ✕ to close, shared by Arrow Pad and Screen snip's Narrate panel: a press aimed past a VR
panel, at the dashboard's menu behind it, closed it at once. ✕ now fills with red, left to right,
while it's held, and the panel closes when it's full; let go sooner and a hint says to hold it.

The fill is a gradient in the button's own style sheet, in STEPS steps rather than a smooth
animation: a VR panel is a picture SteamVR reloads at each change (a few times a second at most),
so steps no finer than that are what shows there anyway, and each one is a known picture (the
programs compare a signature or the pixels before reloading).

Installed beside i18n.py (lib/common.sh install_i18n), for the programs tweaks install."""
from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtWidgets import QToolTip

HOLD_MS = 800                   # long enough not to be a click, short enough not to feel stuck
STEPS = 10                      # (80 ms each: about as often as a VR panel redraws)
FILL = "#c0392b"                # Arrow Pad's red for "on" (the mic recording)


def tooltip(button, text):
    """The hint on the desktop: a tooltip under the button (a VR panel has none: its own note)."""
    QToolTip.showText(button.mapToGlobal(button.rect().bottomLeft()), text, button)


def fill_style(base, step, steps, rest, fill=FILL):
    """The button's style sheet with step/steps of it filled: base (its own, maybe empty) plus a
    background. A widget's own style sheet wins over its parent's, hover and pressed included, so
    the fill shows whatever the laser or mouse does meanwhile. Nothing filled: base unchanged."""
    if step <= 0:
        return base
    if step >= steps:
        bg = fill
    else:
        f = step / steps
        # (two stops at nearly the same place: a sharp edge, not a blend across the button)
        bg = (f"qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {fill}, stop:{f:.3f} {fill}, "
              f"stop:{f + 0.001:.3f} {rest}, stop:1 {rest})")
    if "{" in base:                                   # (rules with selectors: one more rule)
        return f"{base} QPushButton {{ background: {bg}; }}"
    base = base.strip()
    if base and not base.endswith(";"):
        base += ";"
    return f"{base} background: {bg};".strip()


class HoldToClose(QObject):
    """Makes button close only when held HOLD_MS: on_close() then. Let go sooner (or slid off it),
    nothing closes and hint(text()) says how; hint defaults to a tooltip. rest() is the button's
    own background colour, for the part not filled yet (a function: a theme can change it).
    `changed` fires at each step, for a VR panel to redraw; `step` is how far it is (0: not held)."""
    changed = pyqtSignal(int)

    def __init__(self, button, on_close, text, rest, hint=None, ms=HOLD_MS, steps=STEPS):
        super().__init__(button)
        self.button, self.on_close, self.text, self.rest = button, on_close, text, rest
        self.hint = hint or (lambda t: tooltip(button, t))
        self.steps, self.step, self.base = steps, 0, None
        self.timer = QTimer(self, interval=max(1, ms // steps), timeout=self.tick)
        button.pressed.connect(self.press)
        button.released.connect(self.release)

    @property
    def held(self):
        return self.step > 0

    def press(self):
        if self.base is None:
            self.base = self.button.styleSheet()      # (its own, put back afterwards)
        self.set_step(1)
        self.timer.start()

    def tick(self):
        """One step more while ✕ is held down; full, it closes. Let go off it, Qt says nothing (no
        "released" for a release with no move off the button first, as a VR panel's taken-back
        presses are), so each step checks it's still down."""
        if not self.button.isDown():
            return self.reset()
        if self.step + 1 < self.steps:
            return self.set_step(self.step + 1)
        self.reset()                    # (its look back first: a desktop pad may stay hidden, not gone)
        self.on_close()

    def release(self):
        """Let go before it's full: nothing closes, and the hint says to hold it."""
        if not self.held:
            return
        self.reset()
        self.hint(self.text())

    def reset(self):
        self.timer.stop()
        self.set_step(0)

    def set_step(self, step):
        if step == self.step:
            return
        self.step = step
        base = self.base or ""
        self.button.setStyleSheet(fill_style(base, step, self.steps, self.rest()))
        if step == 0:
            self.base = None
        self.changed.emit(step)
