"""SteamVR pieces shared by Arrow Pad's VR panel, Screen snip's narration panel and the installer
window (installed beside i18n.py: lib/common.sh install_i18n). Each takes the openvr module, so
importing this needs no SteamVR.

- Poses: 3x4 rigid transforms as lists of rows (rotation | translation).
- Haptics: a direct pulse to the controller, which reaches it while the dashboard has input
  focus (SteamVR Input's vibration doesn't). TICK: Arrow Pad's and Full Keyboard's feel.
- GripReader: grip squeezes, read the way Full Keyboard reads them.
- ButtonReader: a button held down, from its part in the controller's model (Dictation's
  controller button).
- note_image: the picture of the note shown under a panel (why it only slides: Steam's keyboard
  open), drawn with Qt (imported only then).
- Textures: an overlay's picture as an OpenGL texture, refilled in place, instead of a file
  (every file loaded stays in vrcompositor's memory until SteamVR restarts).
- DashboardGrab: SteamVR's own grab bar under a panel while Steam's keyboard is open (the VR
  environment helper's panel-grab patch), through files in the runtime folder."""
import json
import math
import os
import time
from pathlib import Path

TICK = {"hover": 1000, "press": 3999}        # µs: a light tick on hover, a firmer one on a press
NOTE_PX, NOTE_PAD_PX, NOTE_FONT_PX = 900, 28, 34     # a note's picture: width, margin, text size


def server_running(proc="/proc"):
    """SteamVR's vrserver is running. An overlay app's init starts SteamVR when it isn't, and a
    SteamVR started that way, by a service before SteamOS's VR session is up, has no X server:
    its web helper can't start, so the headset shows only a blue void with no dashboard. So an
    app that starts on its own waits for this first; SteamOS's steamvr.service starts SteamVR."""
    for comm in Path(proc).glob("[0-9]*/comm"):
        try:
            if comm.read_text().strip() == "vrserver":
                return True
        except OSError:
            continue
    return False


def rigid_mul(a, b):
    """a * b for two rigid 3x4 transforms."""
    return [[sum(a[r][k] * b[k][c] for k in range(3)) + (a[r][3] if c == 3 else 0.0)
             for c in range(4)] for r in range(3)]


def rigid_inv(a):
    rt = [[a[c][r] for c in range(3)] for r in range(3)]          # rotation transposed
    t = [-sum(rt[r][k] * a[k][3] for k in range(3)) for r in range(3)]
    return [rt[r] + [t[r]] for r in range(3)]


def relative(a, b):
    """a^-1 * b: b as seen from a (e.g. a panel's pose relative to the controller holding it)."""
    return rigid_mul(rigid_inv(a), b)


def hmd34(vr, rows):
    """rows as openvr's HmdMatrix34_t."""
    m = vr.HmdMatrix34_t()
    for r in range(3):
        for c in range(4):
            m.m[r][c] = rows[r][c]
    return m


def dashboard_device(vr):
    """The controller driving the dashboard's laser (else the right hand's), or None."""
    dev = vr.VROverlay().getPrimaryDashboardDevice()
    if dev == vr.k_unTrackedDeviceIndexInvalid:
        dev = vr.VRSystem().getTrackedDeviceIndexForControllerRole(vr.TrackedControllerRole_RightHand)
    return None if dev == vr.k_unTrackedDeviceIndexInvalid else dev


def direct_pulse(vr, system, device, us):
    """A haptic pulse of us microseconds (at most 3999) on that device; False without one."""
    if device is None or device == vr.k_unTrackedDeviceIndexInvalid:
        return False
    system.triggerHapticPulse(device, 0, int(max(1, min(3999, us))))
    return True


def note_image(text):
    """A note's picture: text in a dark rounded box, as wide as NOTE_PX and as tall as it needs."""
    from PyQt6.QtCore import QRectF, Qt
    from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter
    from PyQt6.QtWidgets import QApplication
    if QApplication.instance() is None:         # (Qt ends the program on fonts without one)
        raise RuntimeError("a note's picture needs a running QApplication")
    font = QFont(QApplication.font())
    font.setPixelSize(NOTE_FONT_PX)
    flags = int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWordWrap)
    inner = NOTE_PX - 2 * NOTE_PAD_PX
    h = int(QFontMetricsF(font).boundingRect(QRectF(0, 0, inner, 10000), flags, text).height()) + 2 * NOTE_PAD_PX
    img = QImage(NOTE_PX, h, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(11, 16, 22, 235))
    painter.drawRoundedRect(QRectF(0, 0, NOTE_PX, h), 22, 22)
    painter.setFont(font)
    painter.setPen(QColor("#ffffff"))
    painter.drawText(QRectF(NOTE_PAD_PX, NOTE_PAD_PX, inner, h - 2 * NOTE_PAD_PX), flags, text)
    painter.end()
    return img


class _GL:
    """An OpenGL context with no window (EGL on Mesa's surfaceless platform, desktop GL: zink over
    Turnip on the Frame), current on the thread that made it, and the few calls a texture needs.
    Through ctypes: no Python package for it."""
    SURFACELESS_MESA, OPENGL_API = 0x31DD, 0x30A2
    TEXTURE_2D, RGBA8, RGBA, UNSIGNED_BYTE = 0x0DE1, 0x8058, 0x1908, 0x1401
    MIN_FILTER, MAG_FILTER, LINEAR, UNPACK_ALIGNMENT = 0x2801, 0x2800, 0x2601, 0x0CF5

    def __init__(self):
        import ctypes
        self.c = ctypes
        vp, i, u = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint
        egl, gl = ctypes.CDLL("libEGL.so.1"), ctypes.CDLL("libOpenGL.so.0")
        egl.eglGetProcAddress.restype, egl.eglGetProcAddress.argtypes = vp, [ctypes.c_char_p]
        address = egl.eglGetProcAddress(b"eglGetPlatformDisplayEXT")
        if not address:
            raise OSError("EGL has no eglGetPlatformDisplayEXT")
        display = ctypes.CFUNCTYPE(vp, u, vp, vp)(address)(self.SURFACELESS_MESA, None, None)
        egl.eglInitialize.argtypes = [vp, ctypes.POINTER(i), ctypes.POINTER(i)]
        egl.eglCreateContext.restype, egl.eglCreateContext.argtypes = vp, [vp, vp, vp, vp]
        egl.eglMakeCurrent.argtypes = [vp, vp, vp, vp]
        if not display or not egl.eglInitialize(display, None, None):
            raise OSError("no surfaceless EGL display")
        if not egl.eglBindAPI(self.OPENGL_API):
            raise OSError("EGL has no desktop OpenGL")
        context = egl.eglCreateContext(display, None, None, None)       # (no config: EGL_KHR_no_config_context)
        if not context or not egl.eglMakeCurrent(display, None, None, context):
            raise OSError(f"no EGL context (error {egl.eglGetError():#x})")
        image_args = [u, i, i, i, i, i, u, u, vp]
        gl.glTexImage2D.argtypes = gl.glTexSubImage2D.argtypes = image_args
        gl.glGetError.restype = u
        self.gl = gl

    def texture(self):
        t = self.c.c_uint()
        self.gl.glGenTextures(1, self.c.byref(t))
        self.gl.glBindTexture(self.TEXTURE_2D, t)
        self.gl.glTexParameteri(self.TEXTURE_2D, self.MIN_FILTER, self.LINEAR)
        self.gl.glTexParameteri(self.TEXTURE_2D, self.MAG_FILTER, self.LINEAR)
        if not t.value:
            raise OSError("glGenTextures gave no texture")
        return t.value

    def upload(self, tex, image, size):
        """image (a QImage) into texture tex, which holds size (w, h) so far (None: nothing):
        refilled in place at the same size, made anew at another. Returns its size. Its rows go
        bottom first, as GL's first row is a texture's bottom one: flipping the overlay's texture
        bounds instead turned the picture the right way up, but SteamVR maps the laser through
        them too, so each press landed on the row mirrored top to bottom (Arrow Pad's Down was
        Backspace)."""
        from PyQt6.QtCore import Qt
        image = image.flipped(Qt.Orientation.Vertical).convertToFormat(type(image).Format.Format_RGBA8888)
        w, h, n = image.width(), image.height(), image.sizeInBytes()
        bits = image.constBits()
        bits.setsize(n)
        pixels = (self.c.c_char * n).from_buffer_copy(bits)
        gl = self.gl
        gl.glBindTexture(self.TEXTURE_2D, tex)
        gl.glPixelStorei(self.UNPACK_ALIGNMENT, 4)       # (RGBA rows: always a multiple of 4 bytes)
        if size == (w, h):
            gl.glTexSubImage2D(self.TEXTURE_2D, 0, 0, 0, w, h, self.RGBA, self.UNSIGNED_BYTE, pixels)
        else:
            gl.glTexImage2D(self.TEXTURE_2D, 0, self.RGBA8, w, h, 0, self.RGBA, self.UNSIGNED_BYTE, pixels)
        gl.glFinish()                                    # (all there before SteamVR reads it)
        error = gl.glGetError()
        if error:
            raise OSError(f"OpenGL error {error:#x}")
        return w, h

    def delete(self, tex):
        self.gl.glDeleteTextures(1, self.c.byref(self.c.c_uint(tex)))


class Textures:
    """Overlay pictures handed to SteamVR as OpenGL textures, one per overlay, refilled in place.

    SetOverlayFromFile keeps every file's picture in vrcompositor until SteamVR restarts, whatever
    is done with the overlay or the file afterwards, and a name it has loaded once shows that
    first picture ever after (it caches by path). Arrow Pad and Screen snip loaded a new file for
    each redraw: on a Frame (SteamOS 0.5.8, SteamVR 2.19.2, 2026-11-17) 20 of them, 800x600, cost
    vrcompositor 51 MB, still held when the overlay was gone. 100 texture updates cost it nothing
    (a few MB of GPU memory while the overlay lasts), about 1.3 ms each; this process pays about
    64 MB once, for EGL and Mesa. (Cuff, references/cuff docs/INTERNALS.md, measured the same.)
    SetOverlayRaw isn't the way: on the Frame its pictures never showed, a big one crashed
    vrcompositor, and SteamVR takes only about 200 of them from a process.

    One OpenGL context for the process, made at the first set() and current on that thread (Qt's
    main thread: set() must always be called there). set() says False when it can't (no EGL, an
    error): the caller then loads a file as before, and so from then on, every overlay (one
    failure turns textures off for the process, so an overlay never mixes the two ways)."""

    def __init__(self, vr, log=None):
        self.vr, self.log = vr, log or (lambda message: None)
        self.gl, self.failed, self.tex = None, False, {}          # overlay -> [texture, its (w, h)]

    def set(self, ov, overlay, image):
        """Show image (a QImage) on overlay: True, or False to load it from a file instead."""
        if self.failed:
            return False
        try:
            if self.gl is None:
                self.gl = _GL()
            t = self.tex.get(overlay)
            if t is None:
                t = self.tex[overlay] = [self.gl.texture(), None]
            t[1] = self.gl.upload(t[0], image, t[1])
            texture = self.vr.Texture_t()
            texture.handle, texture.eType, texture.eColorSpace = t[0], self.vr.TextureType_OpenGL, self.vr.ColorSpace_Auto
            ov.setOverlayTexture(overlay, texture)
            return True
        except Exception as e:
            self.failed = True
            self.log(f"overlay pictures go as files from now on (no texture: {type(e).__name__}: {e})")
            return False

    def forget(self, overlay):
        """The overlay is being destroyed: its texture goes too."""
        t = self.tex.pop(overlay, None)
        if t is not None and self.gl is not None:
            try:
                self.gl.delete(t[0])
            except Exception:
                pass


class GripReader:
    """Grip squeezes, read the way Full Keyboard reads them: the Frame's dashboard hides grip
    actions and legacy controller state from apps, but the controller model's "button_grip"
    part still moves. Its rotation from the rest pose, in degrees, with Full Keyboard's latch:
    held from 1.0°, released below 0.5°, armed only after a released sample."""

    def __init__(self, vr):
        self.vr = vr
        self.sys, self.rm, self.inp = vr.VRSystem(), vr.VRRenderModels(), vr.VRInput()
        self.hands = [{"role": role, "path": self.inp.getInputSourceHandle(f"/user/hand/{hand}"),
                       "armed": False, "held": False, "device": None}
                      for hand, role in (("left", vr.TrackedControllerRole_LeftHand),
                                         ("right", vr.TrackedControllerRole_RightHand))]

    @staticmethod
    def _angle(a, b):
        tr = sum(a.m[r][c] * b.m[r][c] for r in range(3) for c in range(3))
        return math.degrees(math.acos(max(-1.0, min(1.0, (tr - 1) / 2))))

    def poll(self):
        """[(device, held, just_pressed)] for each connected controller."""
        vr, out = self.vr, []
        for h in self.hands:
            try:
                d = self.sys.getTrackedDeviceIndexForControllerRole(h["role"])
                if d == vr.k_unTrackedDeviceIndexInvalid or not self.sys.isTrackedDeviceConnected(d):
                    h.update(armed=False, held=False, device=None)
                    continue
                if d != h["device"]:
                    h.update(armed=False, held=False, device=d)
                model = self.sys.getStringTrackedDeviceProperty(d, vr.Prop_RenderModelName_String)
                mode = vr.RenderModel_ControllerMode_State_t()
                ok1, cur = self.rm.getComponentStateForDevicePath(model, "button_grip", h["path"], mode)
                ok2, rest = self.rm.getComponentState(model, "button_grip", vr.VRControllerState_t(), mode)
                if not (ok1 and ok2):
                    h.update(armed=False, held=False)
                    continue
                a = self._angle(rest.mTrackingToComponentRenderModel, cur.mTrackingToComponentRenderModel)
            except Exception:
                h.update(armed=False, held=False)
                continue
            if not h["armed"]:
                h["armed"] = a < 0.5
                continue
            held = a >= (0.5 if h["held"] else 1.0)
            out.append((d, held, held and h["held"] is False))
            h["held"] = held
        return out

    def pause(self):
        """Not read for a while (no laser on the panel): the next read says whether each grip is
        held, but a grip squeezed meanwhile (carrying a window, say) isn't a new squeeze."""
        for h in self.hands:
            if h["armed"]:                      # (unarmed, it's released when it arms: not stale)
                h["held"] = None



# SteamVR's laser starts at the controller model's "tip" part and runs along that part's -Z. On a
# Frame controller the tip is tilted 40° down from the controller's own forward axis (read from
# SteamVR on a Frame); that is used when the model doesn't say.
TIP_FALLBACK = [[1.0, 0.0, 0.0, 0.0], [0.0, 0.766, 0.643, -0.025], [0.0, -0.643, 0.766, 0.021]]


def laser_ray(pose, tip):
    """(origin, unit direction) of SteamVR's laser in tracking space, for a controller at pose
    whose model's tip part is at tip (both rigid 3x4)."""
    m = rigid_mul(pose, tip)
    return [m[i][3] for i in range(3)], [-m[i][2] for i in range(3)]


class LaserAim:
    """Where each controller's laser points, worked out from its pose and its model's tip part:
    for a panel that has to know it is being pointed at before SteamVR sends it any laser input
    (Arrow Pad over a VR app). The model is asked once per controller."""

    def __init__(self, vr):
        self.vr, self.sys, self.rm = vr, vr.VRSystem(), vr.VRRenderModels()
        self.tips = {}                          # device -> tip transform

    def tip(self, d):
        if d not in self.tips:
            vr, t = self.vr, TIP_FALLBACK
            try:
                model = self.sys.getStringTrackedDeviceProperty(d, vr.Prop_RenderModelName_String)
                ok, st = self.rm.getComponentState(model, "tip", vr.VRControllerState_t(),
                                                   vr.RenderModel_ControllerMode_State_t())
                if ok:
                    m = st.mTrackingToComponentLocal.m
                    t = [[m[r][c] for c in range(4)] for r in range(3)]
            except Exception:
                pass
            self.tips[d] = t
        return self.tips[d]

    def rays(self):
        """[(device, origin, direction)] for each controller SteamVR is tracking."""
        vr, out = self.vr, []
        poses = self.sys.getDeviceToAbsoluteTrackingPose(vr.TrackingUniverseStanding, 0, vr.k_unMaxTrackedDeviceCount)
        for role in (vr.TrackedControllerRole_LeftHand, vr.TrackedControllerRole_RightHand):
            d = self.sys.getTrackedDeviceIndexForControllerRole(role)
            if d == vr.k_unTrackedDeviceIndexInvalid or d >= len(poses) or not poses[d].bPoseIsValid:
                continue
            m = poses[d].mDeviceToAbsoluteTracking.m
            out.append((d, *laser_ray([[m[r][c] for c in range(4)] for r in range(3)], self.tip(d))))
        return out


# The left d-pad is one part in the model, which tilts one way per direction: the axis it turns
# about (in its own frame, rest to pressed), measured on a Frame (7° for a direction, 10° on a
# diagonal, which counts as neither).
DPAD_AXES = {"dpad_up": (-1.0, 0.1, -0.2), "dpad_down": (1.0, -0.1, 0.2),
             "dpad_left": (-0.1, 0.6, 0.8), "dpad_right": (0.1, -0.6, -0.8)}


def rotation_axis(rest, cur):
    """(angle in degrees, unit axis) of the turn from rest to cur, 3x4 HmdMatrix34_t-like."""
    r = [[sum(cur.m[i][k] * rest.m[j][k] for k in range(3)) for j in range(3)] for i in range(3)]
    angle = math.degrees(math.acos(max(-1.0, min(1.0, (r[0][0] + r[1][1] + r[2][2] - 1) / 2))))
    ax = (r[2][1] - r[1][2], r[0][2] - r[2][0], r[1][0] - r[0][1])
    n = math.sqrt(sum(x * x for x in ax)) or 1.0
    return angle, tuple(x / n for x in ax)


def dpad_direction(angle, axis):
    """Which d-pad direction a tilt is, or None (not tilted, or a diagonal)."""
    if angle < 3:
        return None
    best = max(DPAD_AXES, key=lambda d: sum(a * b for a, b in zip(axis, DPAD_AXES[d])))
    return best if sum(a * b for a, b in zip(axis, DPAD_AXES[best])) > 0.85 else None


class ButtonReader:
    """Whether one controller button is down, read from its part in the controller's model
    (button_menu, button_y…; dpad_up and the like: the d-pad part, tilted that way). On the Frame, SteamVR gives button actions and legacy controller
    state only to the app with focus, so a background program never sees them; the model's part
    reports IsPressed whatever has focus (measured on a Frame: dashboard open or closed, in a
    game). It can't keep the press from the app with focus, which gets it too."""

    def __init__(self, vr, hand, component):
        self.vr, self.component = vr, component
        self.direction = component if component in DPAD_AXES else None
        if self.direction:
            self.component = "dpad"
        self.sys, self.rm = vr.VRSystem(), vr.VRRenderModels()
        self.role = vr.TrackedControllerRole_LeftHand if hand == "left" else vr.TrackedControllerRole_RightHand
        self.path = vr.VRInput().getInputSourceHandle(f"/user/hand/{hand}")
        self.device = None

    def pressed(self):
        """True or False; None without that controller, or without that part in its model."""
        vr = self.vr
        try:
            d = self.sys.getTrackedDeviceIndexForControllerRole(self.role)
            if d == vr.k_unTrackedDeviceIndexInvalid or not self.sys.isTrackedDeviceConnected(d):
                self.device = None
                return None
            self.device = d
            model = self.sys.getStringTrackedDeviceProperty(d, vr.Prop_RenderModelName_String)
            ok, state = self.rm.getComponentStateForDevicePath(
                model, self.component, self.path, vr.RenderModel_ControllerMode_State_t())
        except Exception:
            return None
        if not ok:
            return None
        down = bool(state.uProperties & vr.VRComponentProperty_IsPressed)
        if down and self.direction:
            ok, rest = self.rm.getComponentState(model, self.component, vr.VRControllerState_t(),
                                                 vr.RenderModel_ControllerMode_State_t())
            down = ok and dpad_direction(*rotation_axis(rest.mTrackingToComponentRenderModel,
                                                        state.mTrackingToComponentRenderModel)) == self.direction
        return down


def quat_of(rows):
    """{w, x, y, z} of a pose's rotation (rows of a 3x4 rigid transform)."""
    m = rows
    tr = m[0][0] + m[1][1] + m[2][2]
    if tr > 0:
        k = math.sqrt(tr + 1.0) * 2
        q = (0.25 * k, (m[2][1] - m[1][2]) / k, (m[0][2] - m[2][0]) / k, (m[1][0] - m[0][1]) / k)
    elif m[0][0] > m[1][1] and m[0][0] > m[2][2]:
        k = math.sqrt(1.0 + m[0][0] - m[1][1] - m[2][2]) * 2
        q = ((m[2][1] - m[1][2]) / k, 0.25 * k, (m[0][1] + m[1][0]) / k, (m[0][2] + m[2][0]) / k)
    elif m[1][1] > m[2][2]:
        k = math.sqrt(1.0 + m[1][1] - m[0][0] - m[2][2]) * 2
        q = ((m[0][2] - m[2][0]) / k, (m[0][1] + m[1][0]) / k, 0.25 * k, (m[1][2] + m[2][1]) / k)
    else:
        k = math.sqrt(1.0 + m[2][2] - m[0][0] - m[1][1]) * 2
        q = ((m[1][0] - m[0][1]) / k, (m[0][2] + m[2][0]) / k, (m[1][2] + m[2][1]) / k, 0.25 * k)
    return dict(zip("wxyz", q))


def pose_of(t, q):
    """A 3x4 rigid transform (rows) from a translation {x, y, z} and a rotation {w, x, y, z}
    (normalised here); None if either isn't one."""
    try:
        w, x, y, z = (float(q[k]) for k in "wxyz")
        tx, ty, tz = (float(t[k]) for k in "xyz")
    except (KeyError, TypeError, ValueError):
        return None
    n = math.sqrt(w * w + x * x + y * y + z * z)
    if not all(math.isfinite(v) for v in (n, tx, ty, tz)) or n < 1e-6 or max(abs(tx), abs(ty), abs(tz)) > 100:
        return None
    w, x, y, z = w / n, x / n, y / n, z / n
    return [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w), tx],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w), ty],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y), tz]]


class DashboardGrab:
    """SteamVR's own grab bar under a Frame Tweaks panel while Steam's keyboard is open. The
    keyboard hides where the controllers are from other programs (its keyboard privacy), so then
    a panel can only slide after the laser; SteamVR's dashboard can still move things. The VR
    environment helper's panel-grab patch draws SteamVR's grab bar under the panel, and while it's
    held a picture of the panel follows the hand (SteamVR moves it: no controller pose comes here).
    The panel hides meanwhile, and is told only where it was let go.

    Through files in the runtime folder, which the helper's service (sft-dashboard) relays:
      PANELS/KEY.json       from the panel (announce): {pid, t, r, w, h, visible, picture}
      PANELS/KEY.grab.json  to the panel (poll): {seq, state: held | dropped, t, r}
    Without the helper nothing reads them, and nothing changes."""
    PANELS = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "frame-tweaks/panels"
    EVERY_S = 0.2                         # (a moving panel says where it is at most this often)

    def __init__(self, key, folder=None):
        self.folder = Path(folder) if folder else self.PANELS
        self.file, self.grab_file = self.folder / f"{key}.json", self.folder / f"{key}.grab.json"
        self.said, self.pending, self.said_at, self.seen = None, None, 0.0, None
        try:
            self.grab_file.unlink(missing_ok=True)      # (an earlier run's: not for this one)
        except OSError:
            pass

    def announce(self, pose, width, height, visible, picture=None, now=False):
        """Where the panel is (pose: rows, centre), its size in metres, whether it shows, and its
        current picture (a PNG in the runtime folder, which the service can read). Written when it
        changed; at most every EVERY_S unless now (poll() writes what waited)."""
        if not pose or width <= 0 or height <= 0:
            return
        state = {"pid": os.getpid(), "t": {k: round(pose[i][3], 4) for i, k in enumerate("xyz")},
                 "r": {k: round(v, 5) for k, v in quat_of(pose).items()},
                 "w": round(width, 4), "h": round(height, 4), "visible": bool(visible), "picture": picture or ""}
        if state == self.said:
            self.pending = None
            return
        if not now and time.monotonic() - self.said_at < self.EVERY_S:
            self.pending = state
            return
        self._write(state)

    def _write(self, state):
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            tmp = self.file.with_name(f".{self.file.name}.tmp")
            tmp.write_text(json.dumps(state))
            tmp.replace(self.file)
        except OSError:
            return
        self.said, self.pending, self.said_at = state, None, time.monotonic()

    def poll(self):
        """What the bar did since the last look: ("held", None), ("dropped", pose rows, or None
        to stay where it was), or None. (Also writes an announcement that had to wait.)"""
        if self.pending is not None and time.monotonic() - self.said_at >= self.EVERY_S:
            self._write(self.pending)
        try:
            data = json.loads(self.grab_file.read_text())
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or data.get("seq") == self.seen:
            return None
        self.seen = data.get("seq")
        if data.get("state") == "held":
            return "held", None
        if data.get("state") == "dropped":
            return "dropped", pose_of(data.get("t"), data.get("r"))
        return None

    def close(self):
        for f in (self.file, self.grab_file):
            try:
                f.unlink(missing_ok=True)
            except OSError:
                pass
