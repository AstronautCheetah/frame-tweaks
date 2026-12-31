"""Arrow Pad as a native SteamVR overlay (VR mode), the way Full Keyboard works.

A floating *window* takes keyboard focus when you click it in VR (gamescope ignores the
"don't focus me" hint and won't hand focus back), so its keys went to itself. An overlay never
takes focus: the pad is drawn off-screen, shown as an overlay texture, and the SteamVR laser's
mouse events are fed back into its buttons. Keys then reach the app you were using, and
haptics go to the controller that's pointing (an overlay being pointed at has input focus).

Like Full Keyboard: visible while the dashboard is, Reset puts it in front of you, +/- change
its width in 5 cm steps (0.30–2 m), drag the panel to move it, Pin stops that. While Steam's
keyboard shows, SteamVR hides where the controllers are from other programs (its keyboard
privacy), so a drag then slides the panel in its own plane after the laser instead, and a note
under the panel says so. With the VR environment helper, SteamVR's own grab bar shows under the
panel then (its panel-grab patch, vrkit.DashboardGrab), and moves it anywhere. Steam's keyboard
follows the laser's focus; the dashboard patch (vr-dashboard's panel-keyboard.js) hands it back
to the window it was typing into when it comes to the panel.
While desktop mode has taken all input (Right Ctrl), the same note says so too.
With the pad's Over VR apps setting on, it also stays up while a VR app runs with the dashboard
closed (Moonlight XR's theater, say), where it stays put. The lasers reach it there only while one
points at it (update_interactive): SteamVR gives an interactive overlay the controllers, which the
VR app then loses, so the pad asks for that only while it's being pointed at.
"""
import contextlib
import glob
import hashlib
import math
import os
import sys
import threading
import time

import ftconf  # noqa: E402  (beside i18n.py: arrowpad.py puts that folder on sys.path)
import openvr
import vrkit  # noqa: E402
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QApplication, QPushButton

try:
    from i18n import _                  # (beside ftconf: arrowpad.py puts that folder on sys.path)
except ImportError:
    def _(text):
        return text

KEY = "frame-tweaks.arrowpad"
# The picture goes to SteamVR as an OpenGL texture refilled in place (vrkit.Textures), else as a
# PNG file (SetOverlayFromFile), never SetOverlayRaw: on the Frame raw uploads never showed (an
# invisible panel that still caught the laser), and a 2.5 MB raw upload crashed vrcompositor
# (SIGBUS). Capped size and rate keep the compositor's work small.
MAX_TEX = (1024, 768)
MIN_RENDER_INTERVAL = 0.15           # at most ~7 texture updates a second
COVER_MS = 120                       # how long the cover hides a reload (the blink is shorter)
DEPTH_GAIN = 3.0                     # dragging: push/pull moves the pad 3x as far; up/down/sideways 1:1
DEPTH_MIN, DEPTH_MAX = 0.25, 3.5     # dragging: keep the pad this far from your head (m, horizontally)
POSE_EPSILON = 0.0015                # ignore anchor jitter below 1.5 mm (and ~0.1°)
TEX_DIR = f"/run/user/{os.getuid()}"


def private_file(path):
    """path, a file only you can read: made so before anything is written in it (an empty one if
    it wasn't there; what an older one holds is kept). Arrow Pad's input log and notes hold what
    you pressed and read: yours only, not only because of the folder they're in."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)


# The VR environment helper's patch that puts SteamVR's grab bar under the panel while Steam's
# keyboard is open (vrkit.DashboardGrab): the slide's note points to the bar only when it's there.
GRAB_PATCH = os.path.expanduser("~/.local/share/frame-tweaks/vr-dashboard/patches/panel-grab.js")
MAX_DISTANCE = 4.0       # metres from the headset; further than that, bring it back
WIDTH_DEFAULT, WIDTH_MIN, WIDTH_MAX, WIDTH_STEP = 0.55, 0.30, 2.0, 0.05
# Placement like Full Keyboard: anchored to Steam's dashboard (its main panel while visible, else
# the dashboard bar), top edge 6 cm below its bottom centre, 24 cm toward you, tilted back 50°.
# The pad keeps that offset *relative to the dashboard bar*, so it follows the dashboard around
# (recentering, moving it, a re-centred play space), as Full Keyboard does. It follows the bar,
# not the main panel: the main panel is hidden while the Desktop tab is showing, so following
# "main if visible, else bar" made the pad jump each time you switched between Steam and Desktop.
DASHBOARD_MAIN, DASHBOARD_BAR = "valve.steam.gamepadui.main", "valve.steam.gamepadui.bar"
FOLLOW = (DASHBOARD_BAR, DASHBOARD_MAIN)       # what the pad rides along with
PLACE = (DASHBOARD_MAIN, DASHBOARD_BAR)        # what Reset puts it beneath
GAP_BELOW, TOWARD_VIEWER, PITCH_DEG = 0.06, 0.24, 50
FORWARD, BELOW = 0.55, 0.30          # fallback without a dashboard: in front of the headset
# The note under the panel: why it only slides (Steam's keyboard open), and that desktop mode has
# taken all input. Its width, the gap above it, how long the slide's message stays after you let go
# (time to finish reading), and how often desktop mode's window title is looked at.
NOTE_WIDTH, NOTE_GAP, NOTE_LINGER_MS, GRAB_CHECK_S = 0.36, 0.02, 3000, 2.0
NOTE_ORDER = ("hint", "slide", "grab")     # its messages, top to bottom
NOTE_PX = vrkit.NOTE_PX                    # its picture's width (vrkit.note_image, Screen snip's too)
note_image = vrkit.note_image


def shows(dashboard, over_apps, scene_pid):
    """Is the pad up? With the dashboard, as Full Keyboard is; and with Over VR apps on, while a VR
    app (the scene: Moonlight XR's theater, a game) runs with the dashboard closed."""
    return bool(dashboard or (over_apps and scene_pid))


# Over a VR app, how long the pad stays clickable after the last laser on it (or press, or drag)
# left: the laser's own wobble at its edge shouldn't hand the controllers back and forth.
AIM_LINGER_S = 0.4


class OverlayHost:
    # Over VR apps (update_interactive): what it knows before its first look
    apps = aim = None
    _scene, interactive, aim_until = 0, False, 0.0
    def __init__(self, pad, config):
        self.pad = pad
        self.config = config            # dict persisted by the pad (pos/scale/pinned/...)
        openvr.init(openvr.VRApplication_Overlay)
        self.ov = openvr.VROverlay()
        self.system = openvr.VRSystem()
        # ONE overlay, set up once: input mode, sort order and flags never change afterwards.
        # (Two double-buffered overlays avoided reload flicker, but swapping them made SteamVR
        # deliver a held press again to the newly shown one, so taps counted twice; switching
        # their input modes on the fly crashed SteamVR's client inside PollNextOverlayEvent, and
        # a separate transparent input overlay got no laser input at all.) Flicker is kept down
        # by redrawing only when something really changes (see set_hover / mark_dirty), and the
        # reload that remains is hidden behind the cover overlay (see render).
        self.input_handle = self.ov.createOverlay(KEY, "Arrow Pad")
        self.handles = [self.input_handle]
        self.front = 0
        self.width_m = float(config.get("width_m", WIDTH_DEFAULT))
        self.ov.setOverlayInputMethod(self.input_handle, openvr.VROverlayInputMethod_Mouse)
        self.ov.setOverlaySortOrder(self.input_handle, 10)
        self.ov.setOverlayWidthInMeters(self.input_handle, self.width_m)
        # One pointer per laser, like Full Keyboard: hold a modifier with one hand and press a key
        # with the other. Events then say which laser (cursorIndex) they came from.
        self.ov.setOverlayFlag(self.input_handle, openvr.VROverlayFlags_MultiCursor, True)
        try:
            self.apps = openvr.VRApplications()     # which VR app is the scene (Over VR apps)
            self.aim = vrkit.LaserAim(openvr)       # whether a laser points at the pad (the same)
        except Exception:
            self.apps = self.aim = None
        self.input_size = (0, 0)        # widget pixels the mouse scale is set to
        # The cover: display only (no input method, so it never takes laser input), drawn above
        # the pad and holding the previous image. While the pad reloads a new image, which
        # blinks, the cover shows the old one on top; then it steps aside and loads the new one
        # out of sight, ready for the next change.
        try:
            self.cover = self.ov.createOverlay(KEY + ".cover", "Arrow Pad")
            self.ov.setOverlaySortOrder(self.cover, 11)
            self.ov.setOverlayWidthInMeters(self.cover, self.width_m)
        except Exception:
            self.cover = None
        self.cover_path = None          # image the cover holds (None until its first load)
        # The pad's pictures as textures: each file loaded stays in vrcompositor's memory until
        # SteamVR restarts (vrkit.Textures). Files still, if textures can't be had.
        self.textures = vrkit.Textures(openvr, log=self.log_input)
        self.last_button_time = {}             # event type -> time: drops a click seen twice
        self.image_hash = None          # last uploaded image, to skip identical uploads
        self.hover = None               # button under the laser
        self.pressed = {}               # laser (cursor index) -> button it's pressing
        self.hovered_devices = set()    # controllers whose laser is on the pad
        self.grip_drag = False          # the current drag is a grip squeeze (ends on release)
        try:
            self.grips = vrkit.GripReader(openvr)
        except Exception:
            self.grips = None
        self.drag = None                # (device, offset, controller start, depth axis) while dragging
        #                                 (offset None: sliding after the laser; start: the point grabbed)
        self.laser_at = {}              # controller -> where its laser last was on the pad (widget px)
        self.last_device = None         # controller behind the latest laser event
        self.last_render = 0.0
        self.ticks = 0
        self._dash = False
        self.tex_slot = 0
        self.dirty = True
        self.swapping = False
        self.offset = config.get("vr_offset")       # pose relative to the dashboard bar
        self.pose = None
        if self.offset and config.get("vr_anchor") != "bar":
            # Saved by an older version, relative to the main panel whenever it was showing.
            old = self.dashboard_anchor(PLACE)
            if old is not None:
                self.pose = vrkit.rigid_mul(old, self.offset)
                self.remember_offset()
                self.pose = None
        if not (self.offset and self.follow_dashboard()) or self.distance_from_head() > MAX_DISTANCE:
            self.reset_position()
        self.visible = False
        # SteamVR's grab bar under the pad while Steam's keyboard is open (the VR environment
        # helper's panel-grab patch): while it's held the pad hides, a picture of it moving instead.
        try:
            self.dash_grab = vrkit.DashboardGrab(KEY)
        except Exception:
            self.dash_grab = None
        self.dash_held = False
        # ~45 Hz event pump while the dashboard shows the pad; 5 Hz while it's closed (only to
        # notice it opening: nothing can be pressed or grabbed then)
        self.poll_error = 0.0
        self.timer = QTimer(pad, interval=self.FAST_MS, timeout=self.poll)
        self.timer.start()
        QTimer(pad, interval=100, timeout=self.mark_dirty).start()   # state changes (mic etc.)

    FAST_MS, IDLE_MS = 22, 200

    # ---- rendering ------------------------------------------------------
    def uncover(self, path):
        """The pad shows the new image now: hide the cover and load that image into it."""
        if getattr(self, "closed", False):
            return                  # (a timer due with the Close that disconnected: no SteamVR now)
        try:
            self.ov.hideOverlay(self.cover)
            self.ov.setOverlayFromFile(self.cover, path)
            self.cover_path = path
        except Exception:
            pass
        self.swapping = False

    def mark_dirty(self):
        """Periodic check: redraw only when something visible changed (mic colour, modifiers,
        layer, pin, language), so SteamVR doesn't reload the image for nothing."""
        if not getattr(self, "visible", True):
            return                  # (nothing shows: checked again within 0.1 s of the dashboard opening)
        p = self.pad
        sig = (p.layer, tuple(p.mod_state.values()), p.dictation_state(), p.pinned, p.lang, p.scale,
               p.click_swap.armed, p.settings_page.isVisible(), p.haptic_level, p.cfg.get("theme"), p.collapsed,
               getattr(getattr(p, "close_hold", None), "step", 0))   # (✕ filling: each step shows)
        if sig != getattr(self, "_sig", None):
            self._sig = sig
            # Colour the buttons for this state *before* the redraw: the pad's own mic refresh
            # runs on a slower timer, and a redraw that beat it showed the previous colour (no
            # red on the first tap, yellow left behind after the text arrived).
            p.restyle()
            self.dirty = True

    @property
    def size(self):
        """Widget pixel size of the pad: the input overlay's mouse scale."""
        return self.input_size

    def set_input_size(self, w, h):
        """Mouse coordinates in widget pixels."""
        if (w, h) == self.input_size:
            return
        scale = openvr.HmdVector2_t()
        scale.v[0], scale.v[1] = w, h
        self.ov.setOverlayMouseScale(self.input_handle, scale)
        self.input_size = (w, h)

    def render(self):
        now = time.monotonic()
        if now - self.last_render < MIN_RENDER_INTERVAL or self.swapping:
            return                                   # stays dirty; drawn on a later tick
        self.dirty = False
        img = self.pad.grab().toImage()
        digest = hashlib.blake2b(img.constBits().asstring(img.sizeInBytes()), digest_size=16).digest()
        if digest == self.image_hash:
            return                                   # looks the same: nothing to upload
        self.image_hash = digest
        self.last_render = now
        w, h = img.width(), img.height()       # widget pixels: laser coordinates use these
        resized = self.fit_size(w, h)
        if img.width() > MAX_TEX[0] or img.height() > MAX_TEX[1]:
            img = img.scaled(MAX_TEX[0], MAX_TEX[1], Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        # A new file name for every image: SteamVR caches overlay images by path, so reusing a
        # name (this used to alternate between two fixed names) could keep showing an image an
        # older pad wrote there, even after reinstalling. Older files are deleted.
        self.tex_slot += 1
        path = f"{TEX_DIR}/arrowpad-overlay-{os.getpid()}-{self.tex_slot}.png"
        # Normal compression (~35 KB): SteamVR loads a small file faster, so the panel's blink on
        # reload is shorter; our ~15 ms to encode is the cheaper side. (A direct GPU texture, as
        # Full Keyboard uses, needs an OpenGL context, which here only exists through Gamescope's
        # WSI layer.)
        # (the file too: SteamVR's grab bar shows it while it carries the pad, vrkit.DashboardGrab)
        img.save(path, "PNG")
        if self.textures.set(self.ov, self.input_handle, img):
            self.set_input_size(w, h)                # (refilled in place: no blink, nothing to cover)
        else:
            covered = self.cover is not None and self.cover_path is not None and not resized   # (old size: no cover)
            if covered:
                self.ov.showOverlay(self.cover)      # old image on top while the pad reloads
                self.swapping = True
            self.ov.setOverlayFromFile(self.input_handle, path)
            self.set_input_size(w, h)
            if self.cover is not None:
                QTimer.singleShot(COVER_MS if covered else 0, lambda: self.uncover(path))
        for old in glob.glob(f"{TEX_DIR}/arrowpad-overlay-*.png"):
            if old not in (path, getattr(self, "_last_path", None), self.cover_path):
                try:
                    os.remove(old)
                except OSError:
                    pass
        self._last_path = path

    def fit_size(self, w, h):
        """The panel's width follows the picture's (Collapse shows just the chevron): metres per
        pixel as the expanded pad has them. On Collapse / Expand the chevron's point stays where
        it was, under the laser (as Screen snip's panel does). True if the size changed."""
        k = self.width_m / (self.pad.expanded_size.width() or w)
        last = getattr(self, "last_px", None)
        if abs(w * k - getattr(self, "shown_width", self.width_m)) > 1e-4:
            self.shown_width = w * k
            self.ov.setOverlayWidthInMeters(self.input_handle, self.shown_width)
            if self.cover is not None:
                self.ov.setOverlayWidthInMeters(self.cover, self.shown_width)
        old_pv, pv = getattr(self, "last_pivot", None), self.pad.pivot()
        resized = last is not None and last != (w, h)
        if resized and self.pad.toggled and self.pose and old_pv is not None:
            old_w, old_h = last
            a = (old_pv.x() - old_w / 2 - (pv.x() - w / 2)) * k     # along the panel's x
            b = (old_pv.y() - old_h / 2 - (pv.y() - h / 2)) * k     # pixels down = -y
            self.pose = [[c[0], c[1], c[2], c[3] + c[0] * a - c[1] * b] for c in self.pose]
            self.log_input(f"fold: {last} -> {(w, h)}, chevron {old_pv.x()},{old_pv.y()} -> {pv.x()},{pv.y()} px, "
                           f"panel moved {a:+.3f} m across, {-b:+.3f} m up")
            self.apply_pose()
            self.remember_offset()
            self.save()
        self.pad.toggled = False
        self.last_px, self.last_pivot = (w, h), pv
        return resized

    # ---- placement --------------------------------------------------------
    def device_matrix(self, index):
        poses = self.system.getDeviceToAbsoluteTrackingPose(openvr.TrackingUniverseStanding, 0,
                                                            openvr.k_unMaxTrackedDeviceCount)
        if index is None or index >= len(poses) or not poses[index].bPoseIsValid:
            return None
        m = poses[index].mDeviceToAbsoluteTracking.m
        return [[m[r][c] for c in range(4)] for r in range(3)]

    def dashboard_anchor(self, keys=FOLLOW):
        """Bottom centre of the first available dashboard part in keys (the main panel counts
        only while visible) as a rigid 3x4 transform with its scale removed; None if none is."""
        for key in keys:
            try:
                h = self.ov.findOverlay(key)
                if key.endswith(".main") and not self.ov.isOverlayVisible(h):
                    continue      # hidden main panel keeps a stale transform (Full Keyboard's note)
                scale = self.ov.getOverlayMouseScale(h)
                at = openvr.HmdVector2_t()
                at.v[0], at.v[1] = scale.v[0] / 2, 0.0          # bottom centre (origin bottom-left)
                r = self.ov.getTransformForOverlayCoordinates(h, openvr.TrackingUniverseStanding, at)
                m = (r.m if hasattr(r, "m") else r[-1].m)
                rows = [[m[i][j] for j in range(4)] for i in range(3)]
                for c in range(3):                               # normalise the scaled basis
                    n = math.sqrt(sum(rows[i][c] ** 2 for i in range(3))) or 1.0
                    for i in range(3):
                        rows[i][c] /= n
                return rows
            except Exception:
                continue
        return None

    def follow_dashboard(self):
        """Pose = dashboard anchor x stored offset. False if there's no anchor."""
        anchor = self.dashboard_anchor()
        if anchor is None or not self.offset:
            return False
        pose = vrkit.rigid_mul(anchor, self.offset)
        # The anchor's reported pose wobbles slightly; moving on every wobble looked like shimmer.
        if not self.pose or max(abs(a - b) for ra, rb in zip(pose, self.pose) for a, b in zip(ra, rb)) > POSE_EPSILON:
            self.pose = pose
            self.apply_pose()
        return True

    def remember_offset(self):
        anchor = self.dashboard_anchor()
        if anchor is not None and self.pose:
            self.offset = vrkit.relative(anchor, self.pose)

    def distance_from_head(self):
        head = self.device_matrix(openvr.k_unTrackedDeviceIndex_Hmd)
        if head is None or not self.pose:
            return 0.0
        return math.dist([head[r][3] for r in range(3)], [self.pose[r][3] for r in range(3)])

    def apply_pose(self):
        m = vrkit.hmd34(openvr, self.pose)
        self.ov.setOverlayTransformAbsolute(self.input_handle, openvr.TrackingUniverseStanding, m)
        if getattr(self, "cover", None) is not None:
            self.ov.setOverlayTransformAbsolute(self.cover, openvr.TrackingUniverseStanding, m)
        if getattr(self, "note_shown", False):
            self.place_note()

    # ---- the note under the panel ---------------------------------------------------------------
    def note_message(self, reason):
        if reason == "hint":
            return getattr(self, "hint_text", "")
        if reason == "slide":
            if os.path.exists(GRAB_PATCH):
                return _("While Steam's keyboard is open, Arrow Pad only slides when you drag it. To move it "
                         "closer, further away or turn it, use the bar under it.")
            return _("While Steam's keyboard is open, Arrow Pad can only slide. Close the keyboard to move "
                     "it closer, further away or turn it.")
        return _("Desktop mode has taken all input, so what you type goes to the desktop, not to other "
                 "windows. Tap Unstick (under Tools) to give it back.")

    def set_note(self, reason, on):
        """One of the note's messages on or off. One note shows them all, one under the other in
        NOTE_ORDER, so two never cover each other; with none left, it goes."""
        shown = getattr(self, "note_reasons", ())
        want = tuple(r for r in NOTE_ORDER if (on and r == reason) or (r != reason and r in shown))
        if want == shown and bool(want) == getattr(self, "note_shown", False):
            return
        if not want:
            self.hide_note()
            return
        self.note_reasons = want
        self.show_note("\n\n".join(self.note_message(r) for r in want))

    def show_hint(self, text):
        """A short hint under the panel (Hold ✕ to close), for NOTE_LINGER_MS; another resets it."""
        self.hint_text = text
        self.hint_shown = getattr(self, "hint_shown", 0) + 1
        mine = self.hint_shown
        self.set_note("hint", True)
        QTimer.singleShot(NOTE_LINGER_MS, lambda: mine == self.hint_shown and self.set_note("hint", False))

    def end_slide_note(self):
        """A few seconds after a slide: its message goes, unless it's sliding again."""
        if self.drag is not None and self.drag[1] is None:
            return
        self.set_note("slide", False)

    def show_note(self, text):
        """The note shows text, just below the panel. (A note that fails is left out: what it's
        about goes on.)"""
        try:
            # (a file name for each text: SteamVR caches overlay images by path, see render)
            path = f"{TEX_DIR}/arrowpad-note-{os.getpid()}-{hashlib.blake2b(text.encode(), digest_size=4).hexdigest()}.png"
            if getattr(self, "note_path", None) != path:
                img = note_image(text)
                private_file(path)
                img.save(path, "PNG")
                self.note_img = img
                self.note_aspect = img.height() / img.width()
                if getattr(self, "note_path", None):
                    with contextlib.suppress(OSError):
                        os.remove(self.note_path)
                self.note_path = path
            if getattr(self, "note", None) is None:
                self.note = self.ov.createOverlay(KEY + ".note", "Arrow Pad")    # (display only: no input)
                self.ov.setOverlaySortOrder(self.note, 11)
                self.ov.setOverlayWidthInMeters(self.note, NOTE_WIDTH)
                self.note_loaded = None
            if self.note_loaded != path:
                if not self.textures.set(self.ov, self.note, self.note_img):
                    self.ov.setOverlayFromFile(self.note, path)
                self.note_loaded = path
            self.note_shown = True
            self.place_note()
            self.ov.showOverlay(self.note)
        except Exception as e:
            self.log_input(f"note: {type(e).__name__}: {e}")

    def watch_grab(self):
        """Desktop mode can take all input (Right Ctrl; its window then says "...to ungrab input"):
        what you type anywhere in VR goes to the desktop then, a floating window's typing too. Looked
        at every GRAB_CHECK_S while the panel shows, off this thread (it runs xwininfo and pgrep);
        the note says so while it lasts."""
        check = getattr(getattr(self, "pad", None), "grabbed_by_desktop", None)
        if check is None:
            return
        now = time.monotonic()
        if not getattr(self, "grab_checking", False) and now - getattr(self, "grab_checked", -GRAB_CHECK_S) >= GRAB_CHECK_S:
            self.grab_checked, self.grab_checking = now, True
            threading.Thread(target=self.check_grab, args=(check,), daemon=True).start()
        grabbed = bool(getattr(self, "grab_seen", False))
        if grabbed != ("grab" in getattr(self, "note_reasons", ())):
            self.log_input(f"desktop mode's input grab: {'on' if grabbed else 'off'}")
            self.set_note("grab", grabbed)

    def check_grab(self, check):
        try:
            self.grab_seen = bool(check())
        except Exception:
            self.grab_seen = False
        finally:
            self.grab_checking = False

    def place_note(self):
        """Just below the panel's bottom edge, in its plane, moving with it."""
        w, h = self.size
        k = getattr(self, "shown_width", self.width_m) / (w or 1)                     # metres a pixel
        down = h * k / 2 + NOTE_GAP + NOTE_WIDTH * self.note_aspect / 2
        m = [[r[0], r[1], r[2], r[3] - r[1] * down] for r in self.pose]
        self.ov.setOverlayTransformAbsolute(self.note, openvr.TrackingUniverseStanding, vrkit.hmd34(openvr, m))

    def hide_note(self):
        """Gone, all its messages: destroyed, not hidden. SteamVR at times kept showing an overlay it
        was told to hide, a few seconds after it was shown (isOverlayVisible still said so seconds
        later, and so did hiding it again; 2026-10-16, SteamOS 0.5.6). The next message makes it
        again."""
        self.note_reasons = ()
        if not getattr(self, "note_shown", False) or getattr(self, "closed", False):
            return
        self.note_shown = False
        note, self.note = self.note, None
        self.textures.forget(note)
        with contextlib.suppress(Exception):
            self.ov.destroyOverlay(note)

    def reset_position(self):
        """Beneath the dashboard like Full Keyboard (or in front of the headset without one, and
        while it shows over a VR app with the dashboard closed: that one's parts are where it was)."""
        over_app = getattr(self, "visible", False) and not self._dash
        anchor = None if over_app else self.dashboard_anchor(PLACE)
        # The panel's height as shown, collapsed too (metres per pixel as fit_size has them).
        w, h = self.size
        h_m = h * self.width_m / (self.pad.expanded_size.width() or w) if w else 0.8 * self.width_m
        t = math.radians(PITCH_DEG)
        if anchor is not None:
            # Upright frame from the anchor: its left-right axis, true vertical, and "toward you"
            # horizontal. (The dashboard bar is tilted back like a tray; Full Keyboard pitches
            # 50° from upright regardless of what it's anchored to.)
            ax = [anchor[0][0], 0.0, anchor[2][0]]
            n = math.hypot(ax[0], ax[2]) or 1.0
            ax = [ax[0] / n, 0.0, ax[2] / n]
            ay = [0.0, 1.0, 0.0]
            az = [-ax[2], 0.0, ax[0]]                           # = ax x up, horizontal
            if az[0] * anchor[0][2] + az[2] * anchor[2][2] < 0:   # point it toward the viewer
                az = [-az[0], 0.0, -az[2]]
                ax = [-ax[0], 0.0, -ax[2]]
            org = [anchor[i][3] for i in range(3)]
        else:
            head = self.device_matrix(openvr.k_unTrackedDeviceIndex_Hmd)
            if head is None:            # (no headset pose: SteamVR starting again, say)
                if self.pose:
                    return              # where it is, until Reset finds the headset
                head = [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 1.6], [0.0, 0.0, 1.0, 0.0]]   # where you'd stand
            fx, fz = -head[0][2], -head[2][2]
            n = math.hypot(fx, fz) or 1.0
            fx, fz = fx / n, fz / n
            az, ay, ax = [-fx, 0.0, -fz], [0.0, 1.0, 0.0], [-fz, 0.0, fx]     # x = forward x up: your right
            org = [head[0][3] + fx * FORWARD, head[1][3] - BELOW + GAP_BELOW, head[2][3] + fz * FORWARD]
        # tilt back: rotate about the anchor's x axis so the top leans away from you
        y = [ay[i] * math.cos(t) - az[i] * math.sin(t) for i in range(3)]
        z = [ay[i] * math.sin(t) + az[i] * math.cos(t) for i in range(3)]
        # top edge GAP_BELOW under the anchor, centre TOWARD_VIEWER closer to you
        centre = [org[i] - ay[i] * GAP_BELOW - y[i] * (h_m / 2) + az[i] * TOWARD_VIEWER for i in range(3)]
        self.pose = [[ax[i], y[i], z[i], centre[i]] for i in range(3)]
        self.apply_pose()
        self.remember_offset()
        self.save()

    def set_width(self, value):
        self.width_m = round(min(WIDTH_MAX, max(WIDTH_MIN, value)), 2)
        self.shown_width = self.width_m                    # (only while expanded: +/- hide when collapsed)
        self.ov.setOverlayWidthInMeters(self.input_handle, self.width_m)
        if self.cover is not None:
            self.ov.setOverlayWidthInMeters(self.cover, self.width_m)
        self.save()

    def step_width(self, steps):
        self.set_width(self.width_m + steps * WIDTH_STEP)

    def save(self):
        self.config["width_m"] = self.width_m
        self.config["vr_offset"] = self.offset
        self.config["vr_anchor"] = "bar"
        self.config.pop("vr_pose", None)      # absolute poses go stale when the play space moves
        self.pad.save_config()

    # ---- input -------------------------------------------------------------
    def to_widget(self, mouse):
        """Overlay mouse coords (origin bottom-left, scaled to pixels) -> widget point."""
        return QPoint(int(mouse.x), int(self.size[1] - mouse.y))

    def send(self, widget, etype, pos, buttons):
        local = widget.mapFrom(self.pad, pos) if widget is not self.pad else pos
        ev = QMouseEvent(etype, QPointF(local), QPointF(self.pad.mapToGlobal(pos)),
                         Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(widget, ev)

    def button_at(self, pos):
        w = self.pad.childAt(pos)
        while w is not None and not isinstance(w, QPushButton):
            w = w.parentWidget()
        return w

    def set_hover(self, button, device):
        if button is self.hover:
            return
        if self.hover is not None:
            try:
                self.hover.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, False)
                QApplication.sendEvent(self.hover, QEvent(QEvent.Type.Leave))
                self.hover.update()
            except RuntimeError:        # (deleted: a language change rebuilds the settings page)
                pass
        self.hover = button
        if button is not None:
            button.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, True)
            QApplication.sendEvent(button, QEvent(QEvent.Type.Enter))   # hover haptic filter
            if button.property("tool") != "true":
                self.pad.pulse("hover", device)
        # No redraw for hover: every reload of the single overlay can blink, so the image only
        # changes on presses and state changes; hovering is felt (haptic tick), not drawn.

    def poll(self):
        """The event pump (a timer's): a SteamVR call failing in it (SteamVR restarting, say) is
        let go, and the next one tries again. Out of the timer, PyQt6 would abort the pad."""
        try:
            self.poll_once()
        except Exception as e:
            now = time.monotonic()
            if now - self.poll_error > 5:
                print(f"vroverlay: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
                self.poll_error = now

    def poll_once(self):
        if getattr(self, "closed", False):
            return
        self.ticks += 1
        if self.ticks % 9 == 1 or not self.visible:     # dashboard open? ~5x a second is plenty
            self._dash = bool(self.ov.isDashboardVisible())
            self._scene = 0
            if self.config.get("over_apps") and self.apps is not None:
                try:
                    self._scene = self.apps.getCurrentSceneProcessId()
                except Exception:
                    self._scene = 0
        visible = shows(self._dash, self.config.get("over_apps"), self._scene)
        if visible != self.visible:
            if visible:
                if not self.dash_held:          # (held by SteamVR's bar: its picture shows instead)
                    self.ov.showOverlay(self.input_handle)
            else:
                # Like Full Keyboard: closing the dashboard releases our input (a pending
                # right/middle-click toggle would otherwise change a click you can't see coming).
                # All of it before anything is asked of SteamVR, whose calls can fail (and a
                # failure here ends the pad): the keys must be up whatever happens next.
                self.hovered_devices.clear()
                # ...the keys lasers hold down: a release may never reach the hidden panel (the
                # key would repeat on), and one arriving later would latch a modifier again.
                self.cancel_presses()
                if self.pad.click_swap.armed:
                    self.pad.click_swap.disarm("dashboard closed")
                # ...and held modifiers: a locked Super or Ctrl would otherwise turn every click
                # you make with the dashboard closed into Super/Ctrl+click.
                self.pad.release_all_mods()
                self.pad.restyle()
                self.ov.hideOverlay(self.input_handle)
                if self.cover is not None:
                    self.ov.hideOverlay(self.cover)
                self.hide_note()
                if self.drag is not None:
                    self.end_drag()             # (it asks SteamVR where the panel is now)
            self.visible = visible
        # (only while a laser is on the pad, or it's carried by the grip: each read asks SteamVR
        # for controller properties, which other programs wait on too)
        grips = []
        if self.grips and visible and (self.hovered_devices or self.grip_drag):
            grips = self.grips.poll()
        elif self.grips:
            self.grips.pause()                  # (a grip squeezed elsewhere doesn't grab the pad)
        self.gripping = {d for d, held, _ in grips if held}
        for d, _held, pressed in grips:
            # Squeeze while that controller's laser is on the pad: grab it (keys included).
            if pressed and d in self.hovered_devices and self.drag is None and not self.pad.pinned:
                self.start_drag(d, grip=True, at=self.laser_at.get(d))
        if self.drag is not None and self.grip_drag and self.drag[0] not in self.gripping:
            self.end_drag()
        self.dashboard_grab(visible)
        if self.drag is not None:
            self.drag_follow()                  # every tick, not just on laser moves
        elif visible and self._dash and self.ticks % 5 == 0 and not self.dash_held:
            # ride along with the dashboard, ~10x a second (over a VR app without it, it stays put:
            # the closed dashboard's parts keep wherever they were)
            self.follow_dashboard()
        if visible:
            self.watch_grab()
        self.update_interactive(visible)
        self.pump(self.input_handle)            # the only overlay that takes laser input
        if self.dirty and visible and not getattr(self, "closed", False):   # (Close in pump: disconnected)
            self.render()
        timer, want = getattr(self, "timer", None), self.FAST_MS if self.visible else self.IDLE_MS
        if timer is not None and timer.interval() != want:
            timer.setInterval(want)

    def pointed_at(self):
        """Does a controller's laser point at the pad? (Worked out here: SteamVR sends the pad no
        laser input until it's interactive.)"""
        for _d, origin, direction in self.aim.rays():
            ray = openvr.VROverlayIntersectionParams_t()
            ray.eOrigin = openvr.TrackingUniverseStanding
            for i in range(3):
                ray.vSource.v[i], ray.vDirection.v[i] = origin[i], direction[i]
            if self.ov.computeOverlayIntersection(self.input_handle, ray)[0]:
                return True
        return False

    def update_interactive(self, visible):
        """Over a VR app (Over VR apps, dashboard closed), SteamVR's lasers reach the pad only with
        MakeOverlaysInteractiveIfVisible, and while it's on the controllers drive SteamVR's lasers
        instead of the VR app (Moonlight XR couldn't be used). So on only while a laser points at
        the pad, presses on it, or carries it, and a moment after; off with the dashboard, which
        makes overlays interactive by itself."""
        want = False
        if visible and not self._dash and self.aim is not None:
            now = time.monotonic()
            if self.pressed or self.drag is not None or self.pointed_at():
                self.aim_until = now + AIM_LINGER_S
            want = now < self.aim_until
        if want != self.interactive:
            self.ov.setOverlayFlag(self.input_handle, openvr.VROverlayFlags_MakeOverlaysInteractiveIfVisible, want)
            self.interactive = want
            self.log_input(f"lasers {'on' if want else 'off'} over the VR app")

    def dashboard_grab(self, visible):
        """SteamVR's grab bar under the pad while Steam's keyboard is open (vrkit.DashboardGrab):
        say where the pad is and what it looks like; while the bar is held, hide (a picture of the
        pad moves instead); let go, take the picture's place, as a grab's end does."""
        g = getattr(self, "dash_grab", None)
        if g is None or getattr(self, "closed", False):
            return
        w, h = self.input_size
        width = getattr(self, "shown_width", self.width_m)
        if w and h:
            g.announce(self.pose, width, width * h / w, visible, getattr(self, "_last_path", None))
        what = g.poll()
        if what is None:
            return
        kind, pose = what
        self.log_input(f"SteamVR's grab bar: {kind}" + (" (where it was)" if kind == "dropped" and not pose else ""))
        if kind == "held":
            self.dash_held = True
            self.cancel_presses()
            self.drag, self.grip_drag = None, False
            self.ov.hideOverlay(self.input_handle)
            if self.cover is not None:
                self.ov.hideOverlay(self.cover)
            self.hide_note()
            return
        self.dash_held = False
        if pose:
            self.pose = pose
            self.apply_pose()
            if self.distance_from_head() > MAX_DISTANCE:
                self.reset_position()
            else:
                self.remember_offset()          # the new spot, relative to the dashboard
                self.ease_level()
            self.save()
        if self.visible:
            self.ov.showOverlay(self.input_handle)
        if w and h:
            g.announce(self.pose, width, width * h / w, self.visible, getattr(self, "_last_path", None), now=True)

    INPUT_LOG = f"{TEX_DIR}/arrowpad-input.log"

    def log_input(self, msg):
        """Presses and releases as SteamVR reports them and where they land (for diagnosis). The
        keys you pressed are yours only (private_file): the log, the new one started when it gets
        long, and the one before it (.1), an older Arrow Pad's too."""
        with contextlib.suppress(OSError):
            private_file(self.INPUT_LOG)
        ftconf.append_log(self.INPUT_LOG, msg, stamp="%H:%M:%S.ms")
        for f in (self.INPUT_LOG, self.INPUT_LOG + ".1"):
            with contextlib.suppress(OSError):
                os.chmod(f, 0o600)

    def describe(self, w):
        if w is None:
            return "nothing"
        for r, c, b in self.pad.buttons:
            if b is w:
                return f"key {self.pad.name_at(r, c)!r} (row {r}, col {c})"
        for name, b in self.pad.tools.items():
            if b is w:
                return f"tool {name!r}"
        return f"{type(w).__name__} {w.text()!r}"

    def pump(self, handle):
        ev = openvr.VREvent_t()
        slide_to = None                         # (sliding: only the laser's latest spot counts)
        # pyopenvr returns (result, event): test the result, or this loops forever.
        while not getattr(self, "closed", False) and self.ov.pollNextOverlayEvent(handle, ev)[0]:
            t, dev = ev.eventType, ev.trackedDeviceIndex
            cursor = ev.data.mouse.cursorIndex if t in (
                openvr.VREvent_MouseMove, openvr.VREvent_MouseButtonDown, openvr.VREvent_MouseButtonUp) else 0
            if t in (openvr.VREvent_MouseButtonDown, openvr.VREvent_MouseButtonUp):
                try:                            # diagnostics must never break input handling
                    m = ev.data.mouse
                    handles = getattr(self, "handles", [])
                    pos = self.to_widget(m)
                    self.log_input(f"{'down' if t == openvr.VREvent_MouseButtonDown else 'up  '} overlay "
                                   f"{handles.index(handle) if handle in handles else '?'} (front "
                                   f"{self.front}) laser {cursor} device {dev} raw ({m.x:.1f}, {m.y:.1f}) "
                                   f"size {self.size} -> {pos.x()},{pos.y()} on {self.describe(self.button_at(pos))}")
                except Exception:
                    pass
                # Backstop: a press (or release) of the same laser within 60 ms of the previous
                # one is the same click seen by the other overlay. Real taps are far slower.
                now = time.monotonic()
                if now - self.last_button_time.get((t, cursor), -1.0) < 0.06:
                    continue
                self.last_button_time[(t, cursor)] = now
            if t in (getattr(openvr, "VREvent_KeyboardCharInput", None), getattr(openvr, "VREvent_KeyboardClosed", None)):
                # Steam's keyboard follows the laser's focus: touching the pad reopens it for the pad.
                # The dashboard patch (panel-keyboard.js) hands it straight back to the window it was
                # typing into; whatever still comes here is never typed: the desktop's focused window
                # needn't be that one (typed on, it went to the KDE desktop in the dashboard, not the
                # floating window you were typing in). Logged as a count (never what: a password?).
                self.log_input("Steam's keyboard: " + ("closed" if t == openvr.VREvent_KeyboardClosed else
                               f"{len(bytes(ev.data.keyboard.cNewInput).rstrip(bytes(1)))} byte(s) typed to the pad"))
                continue
            if t == openvr.VREvent_FocusLeave:
                if dev == openvr.k_unTrackedDeviceIndexInvalid:
                    self.hovered_devices.clear()
                else:
                    self.hovered_devices.discard(dev)
                continue
            self.last_device = dev
            if t == openvr.VREvent_MouseMove:
                pos = self.to_widget(ev.data.mouse)
                self.hovered_devices.add(dev)
                self.laser_at[dev] = pos
                if self.drag is not None:
                    if self.drag[1] is not None:
                        self.drag_follow()
                    elif dev == self.drag[0]:
                        slide_to = pos
                else:
                    self.set_hover(self.button_at(pos), dev)
                    if cursor in self.pressed:
                        self.send(self.pressed[cursor], QEvent.Type.MouseMove, pos, Qt.MouseButton.LeftButton)
            elif t == openvr.VREvent_MouseButtonDown:
                pos = self.to_widget(ev.data.mouse)
                b = self.button_at(pos)
                if dev in getattr(self, "gripping", ()) or self.drag is not None:
                    continue                    # squeezing to grab: a trigger pull doesn't also type
                if b is not None:
                    old = self.pressed.pop(cursor, None)
                    if old is not None:
                        # This laser's last release never came: that press is over (a modifier's
                        # lasts until its release, so it would have stayed down).
                        self.send(old, QEvent.Type.MouseButtonRelease, QPoint(-1, -1), Qt.MouseButton.NoButton)
                        self.pad.let_go(old)
                    self.pressed[cursor] = b
                    # No redraw for the press itself: each reload of the overlay blinks, and the
                    # press is felt (haptic click). State changes (modifiers, layer, R/M, mic, pin,
                    # settings) still redraw through mark_dirty.
                    self.send(b, QEvent.Type.MouseButtonPress, pos, Qt.MouseButton.LeftButton)
                elif not self.pad.pinned:
                    # Trigger on the background also grabs (until the trigger is released).
                    self.start_drag(dev, grip=False, at=pos)
            elif t == openvr.VREvent_MouseButtonUp:
                pos = self.to_widget(ev.data.mouse)
                b = self.pressed.pop(cursor, None)
                if b is not None:
                    self.send(b, QEvent.Type.MouseButtonRelease, pos, Qt.MouseButton.NoButton)
                if self.drag is not None and not self.grip_drag and self.drag[0] == dev:
                    self.end_drag()
        if slide_to is not None and self.drag is not None and self.drag[1] is None:
            self.slide(slide_to)

    def cancel_presses(self):
        """Take back the presses lasers hold (a grab, the dashboard closing, Close): a release off
        the key, so nothing is clicked, and the pad lets go of what each holds down (that release
        alone left a held ↓ or Bksp down, repeating in your app)."""
        for b in list(self.pressed.values()):
            self.send(b, QEvent.Type.MouseButtonRelease, QPoint(-1, -1), Qt.MouseButton.NoButton)
            self.pad.let_go(b)
        self.pressed.clear()

    def start_drag(self, dev, grip, at=None):
        """Grab: the panel follows the controller rigidly, like Full Keyboard's grab. Where
        SteamVR won't say where the controller is (Steam's keyboard showing: its keyboard privacy
        hides the controllers from other programs, and the grab did nothing), it slides in its
        own plane after the laser instead, from `at` (where the laser is on it, widget px)."""
        ctrl = self.device_matrix(dev)
        if ctrl is None and at is None:
            return
        self.cancel_presses()                       # a grab cancels presses in progress
        self.grip_drag = grip
        if ctrl is None:
            self.drag = (dev, None, (at.x(), at.y()), None)
            self.log_input(f"grab by device {dev}: its pose is hidden (Steam's keyboard?): sliding after the laser")
            self.set_note("slide", True)
            return
        self.drag = (dev, vrkit.relative(ctrl, self.pose),
                     [ctrl[r][3] for r in range(3)], self.depth_axis())

    def end_drag(self):
        self.drag, self.grip_drag = None, False
        if "slide" in getattr(self, "note_reasons", ()):   # (a few seconds more, to finish reading it)
            QTimer.singleShot(NOTE_LINGER_MS, self.end_slide_note)
        if self.distance_from_head() > MAX_DISTANCE:
            self.reset_position()
        else:
            self.remember_offset()     # the new spot, relative to the dashboard
            self.ease_level()
        self.save()

    # ---- after a grab: ease a slight sideways lean level (Full Keyboard does this) -----------
    LEVEL_MAX_DEG, LEVEL_MS, LEVEL_STEPS = 5.0, 500, 20

    def roll(self):
        """Sideways lean in radians, measured in the pad's own plane: turning the pad about its
        normal by this angle (rotate_about_normal) makes its left-right edge horizontal."""
        return math.atan2(self.pose[1][0], self.pose[1][1])

    def ease_level(self):
        """A lean under 5° eases level over 500 ms, keeping the forward tilt; bigger ones stay."""
        if not self.pose:
            return
        r = self.roll()
        if abs(r) < 1e-3 or abs(math.degrees(r)) > self.LEVEL_MAX_DEG:
            return
        step = r / self.LEVEL_STEPS
        self._level_left = self.LEVEL_STEPS

        def tick():
            if self.drag is not None or self._level_left <= 0 or not self.pose or getattr(self, "closed", False):
                timer.stop()
                return
            self.rotate_about_normal(step)
            self._level_left -= 1
            if self._level_left == 0:
                timer.stop()
                self.remember_offset()
                self.save()

        timer = QTimer(self.pad, interval=self.LEVEL_MS // self.LEVEL_STEPS, timeout=tick)
        timer.start()
        self._level_timer = timer

    def rotate_about_normal(self, angle):
        """Turn the pad in its own plane (about its normal, the z column) by `angle` radians."""
        x = [self.pose[i][0] for i in range(3)]
        y = [self.pose[i][1] for i in range(3)]
        c, s_ = math.cos(angle), math.sin(angle)
        for i in range(3):
            self.pose[i][0] = c * x[i] - s_ * y[i]
            self.pose[i][1] = s_ * x[i] + c * y[i]
        self.apply_pose()

    def depth_axis(self):
        """Horizontal unit vector from the head toward the pad (the push/pull direction)."""
        head = self.device_matrix(openvr.k_unTrackedDeviceIndex_Hmd)
        if head is None or not self.pose:
            return None
        v = [self.pose[0][3] - head[0][3], 0.0, self.pose[2][3] - head[2][3]]
        n = math.hypot(v[0], v[2])
        return [v[0] / n, 0.0, v[2] / n] if n > 1e-3 else None

    SLIDE_GAIN = 0.5

    def slide(self, pos):
        """Sliding: the laser is at pos (widget px) on the panel. Move the panel in its own plane
        to bring the point grabbed back under it, half the way each time: the laser's spot can
        be from before the last move (SteamVR applies a move a frame later), and going the whole
        way on that overshoots, and runs away (as moving by laser coordinates once did)."""
        _dev, _offset, (gx, gy), _axis = self.drag
        k = getattr(self, "shown_width", self.width_m) / (self.size[0] or 1)       # metres a pixel
        dx, dy = (pos.x() - gx) * k, (gy - pos.y()) * k        # along the panel's x and y (pixels go down)
        for i in range(3):
            self.pose[i][3] += self.SLIDE_GAIN * (self.pose[i][0] * dx + self.pose[i][1] * dy)
        self.apply_pose()

    def drag_follow(self):
        """While grabbed: overlay = controller now x (controller at grab)^-1 x overlay at grab,
        and the controller's push/pull along the head-to-pad direction is amplified
        (DEPTH_GAIN), so the pad can be sent far away or brought close without walking."""
        dev, offset, start, axis = self.drag
        if offset is None:
            return                              # (sliding: on the laser's moves, in pump)
        ctrl = self.device_matrix(dev)
        if ctrl is None:
            return
        pose = vrkit.rigid_mul(ctrl, offset)
        head = self.device_matrix(openvr.k_unTrackedDeviceIndex_Hmd)
        if axis is not None and head is not None:
            pushed = sum((ctrl[i][3] - start[i]) * axis[i] for i in range(3))
            extra = pushed * (DEPTH_GAIN - 1)
            # keep it between DEPTH_MIN and DEPTH_MAX from the head, measured along the axis
            dist = sum((pose[i][3] - head[i][3]) * axis[i] for i in range(3))
            extra = min(max(extra, DEPTH_MIN - dist), DEPTH_MAX - dist)
            for i in range(3):
                pose[i][3] += axis[i] * extra
        self.pose = pose
        self.apply_pose()

    def close(self):
        """Disconnect from SteamVR. Close is pressed from inside pump(): no more events are read
        after this (reading them from a closed connection crashed the pad on Close)."""
        if getattr(self, "closed", False):
            return
        self.cancel_presses()       # (a key the other laser holds would stay down after we exit)
        self.closed = True
        if getattr(self, "dash_grab", None) is not None:
            self.dash_grab.close()
        try:
            self.ov.destroyOverlay(self.input_handle)
            if self.cover is not None:
                self.ov.destroyOverlay(self.cover)
            if getattr(self, "note", None) is not None:
                self.ov.destroyOverlay(self.note)
            if getattr(self, "note_path", None):
                with contextlib.suppress(OSError):
                    os.remove(self.note_path)
            openvr.shutdown()       # disconnect cleanly (exiting while connected can crash)
        except Exception:
            pass
