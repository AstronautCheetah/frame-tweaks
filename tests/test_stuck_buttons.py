"""Release stuck Bluetooth keys (packs/bugfixes/stuck-buttons): which devices it watches, when a key or button counts
as stuck, what it writes to let go of it, and the nested desktop's grab after. Background:
docs/research/stuck-modifiers.md. Run: python3 -m unittest -v"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import ROOT, load_script  # noqa: E402

sb = load_script(ROOT / "packs/bugfixes/stuck-buttons/frame-tweaks-stuck-buttons")

# /proc/bus/input/devices as a Frame showed it, with a Bluetooth keyboard-and-mouse device (bus 0005), a USB mouse
# (bus 0003) and the power button.
DEVICES = """\
I: Bus=0005 Vendor=07d7 Product=0000 Version=0001
N: Name="ADAPTER_D4BD Keyboard"
P: Phys=90:82:c3:7a:ea:72
H: Handlers=kbd sysrq kbd leds event5
B: EV=12001f
B: KEY=3f0073ffff 0 0 4c3ffff17aff32d bfd4445600000000 1 1130ffb8b17d000 677bfad951dfed e19effdf01cfffff fffffffffffffffe

I: Bus=0005 Vendor=07d7 Product=0000 Version=0001
N: Name="ADAPTER_D4BD Mouse"
P: Phys=90:82:c3:7a:ea:72
H: Handlers=event6
B: EV=17
B: KEY=ff0000 0 0 0 0

I: Bus=0003 Vendor=046d Product=c077 Version=0111
N: Name="USB Optical Mouse"
P: Phys=usb-xhci-hcd.1.auto-1/input0
H: Handlers=mouse0 event7
B: EV=17
B: KEY=1f0000 0 0 0 0

I: Bus=0019 Vendor=0000 Product=0001 Version=0000
N: Name="Power Button"
P: Phys=LNXPWRBN/button/input0
H: Handlers=kbd event0
B: EV=3
B: KEY=10000000000000 0
"""
KBD, MOUSE = "/dev/input/event5", "/dev/input/event6"


class Devices(unittest.TestCase):
    def test_only_bluetooth_keyboards_and_mice(self):
        self.assertEqual(sb.bluetooth_devices(DEVICES), {
            KBD: ("ADAPTER_D4BD Keyboard", "90:82:c3:7a:ea:72", True),
            MOUSE: ("ADAPTER_D4BD Mouse", "90:82:c3:7a:ea:72", False)})


class Stuck(unittest.TestCase):
    def test_not_while_the_device_still_sends(self):
        self.assertEqual(sb.stuck([0x110], {0x110: 0}, sb.STUCK_AFTER - 1), [])

    def test_held_and_silent(self):
        self.assertEqual(sb.stuck([0x110], {0x110: 0}, sb.STUCK_AFTER), [0x110])

    def test_only_what_an_earlier_check_saw_down(self):
        self.assertEqual(sb.stuck([0x110, 42], {0x110: 0}, 60), [0x110])

    def test_never_right_ctrl(self):
        self.assertEqual(sb.stuck([sb.KEY_RIGHTCTRL], {sb.KEY_RIGHTCTRL: 0}, 60), [])


class Check(unittest.TestCase):
    """Watch.check over two devices, the kernel's held keys and the clock faked."""

    def setUp(self):
        self.w = sb.Watch(read_devices=lambda: DEVICES)
        self.w.fds = {KBD: 5, MOUSE: 6}
        self.w.info = sb.bluetooth_devices(DEVICES)
        self.w.since = {KBD: {}, MOUSE: {}}
        self.held = {5: [], 6: []}
        self.written = []
        for name, fake in (("held_keys", lambda fd: self.held[fd]),
                           ("write_keys", lambda path, codes, value: self.written.append((path, codes, value)))):
            p = mock.patch.object(sb, name, side_effect=fake)
            p.start()
            self.addCleanup(p.stop)

    def check_at(self, now, last):
        self.w.last = {KBD: last, MOUSE: last}
        with mock.patch.object(sb.time, "monotonic", return_value=now):
            return self.w.check()

    def test_a_button_down_and_silent_is_released(self):
        self.held[6] = [0x110]
        self.assertEqual(self.check_at(100, 99), {})               # (first seen down: not yet)
        self.assertEqual(self.check_at(120, 99), {"ADAPTER_D4BD Mouse": [0x110]})
        self.assertEqual(self.written, [(MOUSE, [0x110], 0)])

    def test_a_button_held_while_the_mouse_moves_stays(self):
        self.held[6] = [0x110]
        self.check_at(100, 99)
        self.assertEqual(self.check_at(200, 195), {})
        self.assertEqual(self.written, [])

    def test_a_key_let_go_meanwhile_starts_again(self):
        self.held[5] = [42]
        self.check_at(100, 0)
        self.held[5] = []
        self.check_at(101, 0)
        self.held[5] = [42]
        self.assertEqual(self.check_at(102, 0), {})                # (down again: first seen again)
        self.assertEqual(self.written, [])


class AfterRelease(unittest.TestCase):
    def setUp(self):
        self.w = sb.Watch(read_devices=lambda: DEVICES)
        self.w.info = sb.bluetooth_devices(DEVICES)
        self.written, self.notes = [], []
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, value in (("write_keys", mock.Mock(side_effect=lambda p, c, v: self.written.append((p, c, v)))),
                            ("notify", mock.Mock(side_effect=self.notes.append)),
                            ("UNSTICK_LOG", Path(tmp.name) / "unstick.log")):
            p = mock.patch.object(sb, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(sb.time, "sleep")
        p.start()
        self.addCleanup(p.stop)

    def test_gives_back_the_desktops_grab_with_right_ctrl(self):
        with mock.patch.object(sb, "desktop_grabbed", side_effect=[True, False]):
            sb.after_release(self.w, {"ADAPTER_D4BD Mouse": [0x110]})
        self.assertEqual(self.written, [(KBD, [sb.KEY_RIGHTCTRL], 1), (KBD, [sb.KEY_RIGHTCTRL], 0)])
        self.assertIn("given back (Right Ctrl)", sb.UNSTICK_LOG.read_text())
        self.assertIn("given back", self.notes[0])

    def test_no_right_ctrl_without_the_grab(self):
        with mock.patch.object(sb, "desktop_grabbed", return_value=False):
            sb.after_release(self.w, {"ADAPTER_D4BD Mouse": [0x110]})
        self.assertEqual(self.written, [])
        self.assertIn("ADAPTER_D4BD Mouse: left button", self.notes[0])
        self.assertIn("grab: off", sb.UNSTICK_LOG.read_text())


class Title(unittest.TestCase):
    WORDS = ({"KDE Wayland Compositor %1"}, set(sb.KWIN_GRABBED), set(sb.KWIN_FREE))

    def test_grabbed_or_not(self):
        self.assertTrue(sb.says_grabbed("KDE Wayland Compositor - Press right control to ungrab input", *self.WORDS))
        self.assertFalse(sb.says_grabbed("KDE Wayland Compositor - Press right control key to grab input",
                                         *self.WORDS))
        self.assertFalse(sb.says_grabbed("Firefox - Press right control to ungrab input", *self.WORDS))


if __name__ == "__main__":
    unittest.main()
