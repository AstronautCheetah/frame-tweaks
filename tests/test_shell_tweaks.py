"""Shell tweaks with no other tests, run in a throwaway home with stand-ins for system tools:
Firefox's user.js block (install, the old marker, uninstall resetting prefs.js, status without a
default profile) and NordVPN's status line; Shared clipboard's status with and without desktop
mode, and from an older build; Mouse cursor fix not needed from gamescope 3.16.30; pinned
downloads falling back to Frame Tweaks' copy; Arrow Pad's uninstall giving a pad it asked to quit
the time to close; Bluetooth headphones: music only's WirePlumber file, restart and status."""
import os
import sys
import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import sandbox_env, stub, wait_until  # noqa: E402


class Home(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.stubs = self.home / "stubs"
        self.stubs.mkdir()

    def stub(self, name, body):
        stub(self.stubs, name, body)

    def run_script(self, script, *args):
        env = sandbox_env(self.home, self.stubs)
        return subprocess.run(["bash", str(next(p for p in ROOT.glob("packs/*/" + script))), *args], env=env, capture_output=True, text=True, timeout=60)


class Firefox(Home):
    def setUp(self):
        super().setUp()
        root = self.home / ".var/app/org.mozilla.firefox/.mozilla/firefox"
        self.profile = root / "abc.default-release"
        self.profile.mkdir(parents=True)
        (root / "installs.ini").write_text("[X]\nDefault=abc.default-release\n")
        self.stub("pgrep", "exit 1")                      # Firefox isn't running

    def test_install_replaces_old_block_and_keeps_yours(self):
        (self.profile / "user.js").write_text('user_pref("mine", 1);\n// >>> steam-frame-tweaks\n'
                                              'user_pref("old", 1);\n// <<< steam-frame-tweaks\n')
        r = self.run_script("firefox/install.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        js = (self.profile / "user.js").read_text()
        self.assertIn('user_pref("mine", 1);', js)
        self.assertNotIn("steam-frame-tweaks", js)
        self.assertNotIn('"old"', js)
        self.assertEqual(js.count("// >>> frame-tweaks"), 1)
        self.assertIn("privacy.resistFingerprinting", js)
        self.assertNotEqual(self.run_script("firefox/status.sh").returncode, 1)     # installed (restart to apply)

    def test_uninstall_resets_our_prefs_in_prefs_js(self):
        self.run_script("firefox/install.sh")
        (self.profile / "prefs.js").write_text('user_pref("privacy.resistFingerprinting", true);\n'
                                               'user_pref("browser.startup.page", 3);\n')
        r = self.run_script("firefox/uninstall.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("frame-tweaks", (self.profile / "user.js").read_text())
        prefs = (self.profile / "prefs.js").read_text()
        self.assertNotIn("resistFingerprinting", prefs)
        self.assertIn("browser.startup.page", prefs)              # not ours: kept
        self.assertTrue((self.profile / "prefs.js.frame-tweaks-bak").exists())

    def test_status_without_a_default_profile(self):
        """installs.ini names no default profile: not installed, through status_missing (the check
        stopped at a failing command, which now counts as "status check failed")."""
        (self.profile.parent / "installs.ini").write_text("[X]\n")
        r = self.run_script("firefox/status.sh")
        self.assertEqual((r.returncode, r.stdout.strip()), (1, "missing  no Firefox (Flathub) profile"))

    def test_uninstall_leaves_prefs_js_while_firefox_runs(self):
        self.run_script("firefox/install.sh")
        (self.profile / "prefs.js").write_text('user_pref("privacy.resistFingerprinting", true);\n')
        self.stub("pgrep", "exit 0")
        r = self.run_script("firefox/uninstall.sh")
        self.assertIn("Firefox is running", r.stderr + r.stdout)
        self.assertIn("resistFingerprinting", (self.profile / "prefs.js").read_text())

    def test_uninstall_puts_back_what_you_had_set_yourself(self):
        """Settings of ours you had set yourself before installing (HTTPS-only mode, strict
        tracking protection, an English-pages choice of your own) are put back as they were,
        not reset to Firefox's defaults; an update (install run again, with Firefox's copies of
        ours in prefs.js by then) doesn't take ours for yours."""
        mine = ['user_pref("browser.contentblocking.category", "strict");',
                'user_pref("dom.security.https_only_mode", true);', 'user_pref("privacy.spoof_english", 1);']
        prefs = self.profile / "prefs.js"
        prefs.write_text("\n".join(['user_pref("browser.startup.page", 3);', *mine]) + "\n")
        self.assertEqual(self.run_script("firefox/install.sh").returncode, 0)
        # Firefox ran: it wrote ours into prefs.js (its English-pages value over yours)
        prefs.write_text('user_pref("browser.contentblocking.category", "strict");\n'
                         'user_pref("browser.startup.page", 3);\n'
                         'user_pref("dom.security.https_only_mode", true);\n'
                         'user_pref("privacy.resistFingerprinting", true);\n'
                         'user_pref("privacy.spoof_english", 2);\n')
        self.assertEqual(self.run_script("firefox/install.sh").returncode, 0)     # (an update)
        r = self.run_script("firefox/uninstall.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        after = prefs.read_text().splitlines()
        self.assertNotIn('user_pref("privacy.resistFingerprinting", true);', after)
        self.assertNotIn('user_pref("privacy.spoof_english", 2);', after)
        for line in ['user_pref("browser.startup.page", 3);', *mine]:
            self.assertEqual(after.count(line), 1, after)
        # Installed again later: what's there then is recorded afresh, and put back the same way
        prefs.write_text('user_pref("dom.security.https_only_mode", true);\n')
        self.run_script("firefox/install.sh")
        prefs.write_text('user_pref("dom.security.https_only_mode", true);\n'
                         'user_pref("privacy.resistFingerprinting", true);\n')
        self.run_script("firefox/uninstall.sh")
        self.assertEqual(prefs.read_text(), 'user_pref("dom.security.https_only_mode", true);\n')

    def test_installed_before_its_record_existed_resets_them_all(self):
        """Installed by a version that didn't record yours: an update finds Firefox's copies of
        ours in prefs.js and can't tell them from yours, so removing resets them all, as before."""
        (self.profile / "user.js").write_text("// >>> frame-tweaks\n// <<< frame-tweaks\n")
        prefs = self.profile / "prefs.js"
        prefs.write_text('user_pref("dom.security.https_only_mode", true);\n'
                         'user_pref("privacy.resistFingerprinting", true);\n')
        self.assertEqual(self.run_script("firefox/install.sh").returncode, 0)     # (the update)
        self.assertEqual(self.run_script("firefox/uninstall.sh").returncode, 0)
        self.assertEqual(prefs.read_text(), "")


class NordVPNStatus(Home):
    def setUp(self):
        super().setUp()
        (self.home / ".local/bin").mkdir(parents=True)
        self.stub_file = self.home / ".local/bin/nordvpn-wg"
        self.stub_file.write_text("#!/bin/sh\n")
        self.stub_file.chmod(0o755)
        (self.home / ".config/nordvpn-wg").mkdir(parents=True)
        (self.home / ".config/nordvpn-wg/private_key").write_text("x")

    def nmcli(self, connections, active=""):
        """connections: TYPE:AUTOCONNECT:NAME lines; active: TYPE:NAME lines."""
        self.stub("nmcli", f'if [ "$*" = "-t -f TYPE,NAME connection show --active" ]; then printf "{active}"; '
                           f'elif [ "$*" = "-t -f TYPE,AUTOCONNECT,NAME connection show" ]; then printf "{connections}"; '
                           'else exit 1; fi')

    def test_no_locations_is_still_installed(self):
        self.nmcli("802-11-wireless:yes:Home\\n")
        r = self.run_script("nordvpn/status.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("0 location(s); disconnected", r.stdout)

    def test_counts_locations_and_shows_the_active_one(self):
        self.nmcli("wireguard:no:NordVPN Canada\\nwireguard:no:NordVPN Japan\\n802-11-wireless:yes:Home\\n",
                   "wireguard:NordVPN Japan\\n")
        r = self.run_script("nordvpn/status.sh")
        self.assertEqual(r.stdout.strip(), "ok       2 location(s); connected via Japan")

    def test_says_which_location_connects_at_startup(self):
        # (nordvpn-wg autoconnect: NetworkManager's autoconnect on that one; the Wi-Fi's isn't ours)
        conns = "802-11-wireless:yes:Home\\nwireguard:no:NordVPN Canada\\nwireguard:yes:NordVPN United States\\n"
        self.nmcli(conns, "wireguard:NordVPN Canada\\n")
        r = self.run_script("nordvpn/status.sh")
        self.assertEqual(r.stdout.strip(), "ok       2 location(s); connected via Canada; connects at startup: United States")
        self.nmcli(conns)
        r = self.run_script("nordvpn/status.sh")
        self.assertEqual(r.stdout.strip(), "ok       2 location(s); disconnected; connects at startup: United States")


class PerfOverlay(Home):
    """Performance Overlay (a link with scripts of its own): its status adds whether the panel's
    user service is enabled, which its installer's `systemctl --user enable` can't do from a
    desktop-mode terminal; Show (run.sh) enables it, starts it while SteamVR runs, and shows or
    hides a running panel. systemctl, notify-send and gtk-launch are stand-ins writing a log."""
    # (the version Frame Tweaks tested, as lib/tested-versions has it: a bump there kept failing here)
    TESTED = next(line.split("=", 1)[1] for line in (ROOT / "lib/tested-versions").read_text().splitlines()
                  if line.startswith("link-perf-overlay="))

    def setUp(self):
        super().setUp()
        self.log = self.home / "calls.log"
        self.stub("systemctl", 'echo "$*" >> "$HOME/calls.log"\n'
                  'case " $* " in\n'
                  '  *" is-enabled "*) cat "$HOME/enabled" 2>/dev/null || echo disabled; [ "$(cat "$HOME/enabled" 2>/dev/null)" = enabled ] ;;\n'
                  '  *" is-active "*steamvr.service*) [ -f "$HOME/vr" ] ;;\n'
                  '  *" is-active "*) [ -f "$HOME/failed" ] && echo failed; [ -f "$HOME/running" ] ;;\n'
                  '  *" show "*ExecMainStatus*) cat "$HOME/exitcode" 2>/dev/null ;;\n'
                  '  *" show "*MainPID*) cat "$HOME/mainpid" 2>/dev/null || echo 0 ;;\n'
                  '  *" enable "*) echo enabled > "$HOME/enabled" ;;\n'
                  '  *" start "*) touch "$HOME/running" ;;\n'
                  'esac')
        for tool in ("notify-send", "gtk-launch"):
            self.stub(tool, f'echo "{tool} $*" >> "$HOME/calls.log"')
        # (processes: the pids in $HOME/pids, one per line; kill removes them)
        self.stub("pgrep", '[ -s "$HOME/pids" ] || exit 1; cat "$HOME/pids"')
        self.stub("kill", 'echo "kill $*" >> "$HOME/calls.log"; : > "$HOME/pids"')

    def installed(self, service=True, enabled=False):
        prog = self.home / ".local/bin/frame-perf-overlay"
        prog.parent.mkdir(parents=True, exist_ok=True)
        prog.write_text(f'#!/bin/bash\n[ "$1" = --version ] && echo "frame-perf-overlay {self.TESTED.lstrip("v")}"\n')
        prog.chmod(0o755)
        if service:
            unit = self.home / ".config/systemd/user/frame-perf-overlay.service"
            unit.parent.mkdir(parents=True, exist_ok=True)
            unit.write_text("[Unit]\nDescription=x\n")
        if enabled:
            (self.home / "enabled").write_text("enabled\n")

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def launched(self, count):
        """The gtk-launch calls, once there are count of them: run.sh starts gtk-launch detached
        (setsid -f) and exits, so its stand-in may log only after the script has returned (late
        under load: the suite runs 8 parts at once)."""
        def launches():
            return [c for c in self.calls() if c.startswith("gtk-launch")]
        wait_until(lambda: len(launches()) >= count)
        return launches()

    def test_status_warns_while_the_service_is_disabled(self):
        self.installed()
        r = self.run_script("perf-overlay/status.sh")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("not set to start with SteamVR", r.stdout)
        self.assertIn("./install.sh run perf-overlay", r.stdout)

    def test_status_is_the_links_once_enabled(self):
        self.installed(enabled=True)
        r = self.run_script("perf-overlay/status.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), f"ok       installed by its own installer: the version Frame Tweaks tested ({self.TESTED})")

    def test_status_while_steamvr_runs_without_it(self):
        """Closed from its dashboard (exit 3, filed as failed by systemd) isn't a failure; another
        exit status is; not started yet (enabled after SteamVR started) is said plainly."""
        self.installed(enabled=True)
        (self.home / "vr").touch()
        (self.home / "failed").touch()
        (self.home / "exitcode").write_text("3\n")
        r = self.run_script("perf-overlay/status.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("closed from its dashboard until the next SteamVR start", r.stdout)
        (self.home / "exitcode").write_text("1\n")
        r = self.run_script("perf-overlay/status.sh")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("its service failed (exit status 1)", r.stdout)
        self.assertIn("journalctl --user -u frame-perf-overlay.service", r.stdout)
        (self.home / "failed").unlink()
        (self.home / "exitcode").unlink()
        r = self.run_script("perf-overlay/status.sh")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ok       installed; starts with the next SteamVR start (Show on its row starts it now)"))

    def test_status_not_installed(self):
        r = self.run_script("perf-overlay/status.sh")
        self.assertEqual((r.returncode, r.stdout.strip()), (1, "missing  not installed"))

    def test_show_enables_the_service_and_waits_for_steamvr(self):
        self.installed()
        r = self.run_script("perf-overlay/run.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("enable frame-perf-overlay.service", "\n".join(self.calls()))
        self.assertIn("SteamVR is not running", r.stdout)
        self.assertIn("From now on it starts with SteamVR", r.stdout)
        self.assertNotIn("start frame-perf-overlay.service", "\n".join(self.calls()))

    def test_show_starts_the_service_while_steamvr_runs(self):
        self.installed(enabled=True)
        (self.home / "vr").touch()
        r = self.run_script("perf-overlay/run.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("--user start frame-perf-overlay.service", "\n".join(self.calls()))
        self.assertIn("Started", r.stdout)
        self.assertNotIn("From now on", r.stdout)               # (was enabled: nothing to fix)
        self.assertFalse([c for c in self.calls() if c.startswith("gtk-launch")])

    def test_show_toggles_a_running_panel(self):
        self.installed(enabled=True)
        (self.home / "vr").touch()
        (self.home / "running").touch()
        r = self.run_script("perf-overlay/run.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.launched(1), ["gtk-launch frame-perf-overlay"])
        self.assertIn("Shown in VR", r.stdout)                 # (no config.json yet: it was hidden)
        self.assertNotIn("--user start frame-perf-overlay.service", "\n".join(self.calls()))

    def visible(self, value):
        conf = self.home / ".config/frame-perf-overlay/config.json"
        conf.parent.mkdir(parents=True, exist_ok=True)
        conf.write_text('{\n  "alpha": 0.9,\n  "visible": %s,\n  "width_m": 0.3\n}\n' % ("true" if value else "false"))

    def test_label_follows_the_panel(self):
        """run-label.sh: Hide while the service runs and config.json says visible, Show otherwise."""
        self.installed(enabled=True)
        self.visible(True)
        self.assertEqual(self.run_script("perf-overlay/run-label.sh").stdout.strip(), "Show")     # (not running)
        (self.home / "running").touch()
        self.assertEqual(self.run_script("perf-overlay/run-label.sh").stdout.strip(), "Hide")
        self.visible(False)
        self.assertEqual(self.run_script("perf-overlay/run-label.sh").stdout.strip(), "Show")
        (self.home / ".config/frame-perf-overlay/config.json").unlink()                        # (no config yet: Show)
        self.assertEqual(self.run_script("perf-overlay/run-label.sh").stdout.strip(), "Show")

    def test_show_says_which_way_it_toggled(self):
        self.installed(enabled=True)
        (self.home / "vr").touch()
        (self.home / "running").touch()
        self.visible(True)
        r = self.run_script("perf-overlay/run.sh")
        self.assertIn("Hidden in VR", r.stdout)
        self.assertEqual(self.launched(1), ["gtk-launch frame-perf-overlay"])
        self.visible(False)
        r = self.run_script("perf-overlay/run.sh")
        self.assertIn("Shown in VR", r.stdout)
        self.assertEqual(self.launched(2), ["gtk-launch frame-perf-overlay"] * 2)

    def test_show_ends_a_copy_running_outside_the_service(self):
        """Started from a menu entry while the service's copy was stopped, the panel holds its lock
        and shows nothing; the service's copy, started next, waits behind it. Show ends every copy
        but the service's own, then the service's shows."""
        self.installed(enabled=True)
        (self.home / "vr").touch()
        (self.home / "pids").write_text("4242\n")                  # (a stray; the service isn't running)
        r = self.run_script("perf-overlay/run.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("kill -TERM 4242", self.calls())
        self.assertIn("--user start frame-perf-overlay.service", "\n".join(self.calls()))
        self.assertIn("held the panel without showing it: ended", r.stdout)
        # the service running and waiting behind a stray: the stray goes, nothing is toggled
        (self.home / "running").touch()
        (self.home / "mainpid").write_text("777\n")
        (self.home / "pids").write_text("777\n4343\n")
        self.log.unlink()
        r = self.run_script("perf-overlay/run.sh")
        self.assertIn("kill -TERM 4343", self.calls())
        self.assertFalse([c for c in self.calls() if c.startswith("gtk-launch")])
        self.assertIn("Started", r.stdout)
        # only the service's own process: nothing to end, the usual toggle
        (self.home / "pids").write_text("777\n")
        self.visible(True)
        r = self.run_script("perf-overlay/run.sh")
        self.assertNotIn("ended", r.stdout)
        self.assertIn("Hidden in VR", r.stdout)

    def test_status_warns_about_a_copy_outside_the_service(self):
        self.installed(enabled=True)
        (self.home / "pids").write_text("4242\n")
        r = self.run_script("perf-overlay/status.sh")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("running outside its service", r.stdout)

    def test_show_without_the_program_says_to_install(self):
        r = self.run_script("perf-overlay/run.sh")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Not installed", r.stdout)


class PassthroughPip(Home):
    """Passthrough PiP (a link with scripts of its own, like the Performance Overlay): the status
    adds whether its service is enabled; Open enables it, starts it while SteamVR runs, and runs the
    program with --open for its dashboard panel. systemctl and notify-send are stand-ins."""
    def setUp(self):
        super().setUp()
        self.log = self.home / "calls.log"
        self.stub("systemctl", 'echo "$*" >> "$HOME/calls.log"\n'
                  'case " $* " in\n'
                  '  *" is-enabled "*) cat "$HOME/enabled" 2>/dev/null || echo disabled; [ "$(cat "$HOME/enabled" 2>/dev/null)" = enabled ] ;;\n'
                  '  *" is-active "*steamvr.service*) [ -f "$HOME/vr" ] ;;\n'
                  '  *" is-active "*) [ -f "$HOME/failed" ] && echo failed; [ -f "$HOME/running" ] ;;\n'
                  '  *" show "*ExecMainStatus*) cat "$HOME/exitcode" 2>/dev/null ;;\n'
                  '  *" enable "*) echo enabled > "$HOME/enabled" ;;\n'
                  '  *" start "*) touch "$HOME/running" ;;\n'
                  'esac')
        self.stub("notify-send", 'echo "notify-send $*" >> "$HOME/calls.log"')
        self.stub("pgrep", "exit 1")
        prog = self.home / ".local/share/framepip/bin/framepip"
        prog.parent.mkdir(parents=True)
        prog.write_text('#!/bin/bash\necho "framepip $*" >> "$HOME/calls.log"\n')
        prog.chmod(0o755)
        (self.home / ".local/share/framepip/share").mkdir()
        (self.home / ".local/share/framepip/share/VERSION").write_text("0.9.1\n")
        unit = self.home / ".config/systemd/user/framepip.service"
        unit.parent.mkdir(parents=True)
        unit.write_text("[Unit]\nDescription=x\n")

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_status_warns_while_disabled_then_is_the_links(self):
        r = self.run_script("frame-passthrough-pip/status.sh")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("not set to start with SteamVR", r.stdout)
        (self.home / "enabled").write_text("enabled\n")
        r = self.run_script("frame-passthrough-pip/status.sh")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ok       installed by its own installer: the version Frame Tweaks tested (v0.9.1)"), r.stderr)
        (self.home / "vr").touch()
        r = self.run_script("frame-passthrough-pip/status.sh")
        self.assertIn("starts with the next SteamVR start", r.stdout)

    def test_open_enables_starts_and_opens_the_panel(self):
        (self.home / "vr").touch()
        r = self.run_script("frame-passthrough-pip/run.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = "\n".join(self.calls())
        self.assertIn("enable framepip.service", calls)
        self.assertIn("--user start framepip.service", calls)
        # (the program runs detached, setsid -f: it may log after run.sh has returned)
        wait_until(lambda: "framepip --open" in self.calls())
        self.assertIn("framepip --open", self.calls())
        self.assertIn("From now on it starts with SteamVR", r.stdout)
        self.assertIn("Opened", r.stdout)

    def test_open_without_steamvr_waits(self):
        (self.home / "enabled").write_text("enabled\n")
        r = self.run_script("frame-passthrough-pip/run.sh")
        self.assertIn("SteamVR is not running", r.stdout)
        self.assertNotIn("--user start", "\n".join(self.calls()))


class CursorNotNeeded(Home):
    """Mouse cursor fix: not needed from gamescope 3.16.30 (SteamVR draws desktop mode's pointer
    itself); installed there, its status asks to uninstall it. (pacman is a stand-in.)"""
    def gamescope(self, version):
        self.stub("pacman", f'[ "$*" = "-Q gamescope" ] && echo "gamescope {version}"')

    def test_needed_before_gamescope_3_16_30_only(self):
        for version, needed in (("3.16.28-2", True), ("3.16.29-1", True), ("3.16.30-1", False), ("3.16.31-1", False),
                                ("3.17.0-1", False), ("3.16.3-1", True)):
            self.gamescope(version)
            r = self.run_script("cursor/needed.sh")
            self.assertEqual(r.returncode, 0 if needed else 1, version)
            if not needed:
                self.assertIn(f"this Frame has {version}", r.stdout)
        self.stub("pacman", "exit 1")                      # (no pacman, or no gamescope: offered)
        self.assertEqual(self.run_script("cursor/needed.sh").returncode, 0)

    def test_installed_where_not_needed_is_a_warning(self):
        conf = self.home / ".config/environment.d/90-kwin-software-cursor.conf"
        conf.parent.mkdir(parents=True)
        conf.write_text("KWIN_FORCE_SW_CURSOR=1\n")
        self.stub("pgrep", "exit 1")                       # (no desktop mode running)
        self.gamescope("3.16.30-1")
        r = self.run_script("cursor/status.sh")
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("second pointer (a black X): uninstall it", r.stdout)
        self.gamescope("3.16.28-2")
        r = self.run_script("cursor/status.sh")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ok       installed (active in desktop mode after a reboot)"))

    def test_removed_but_still_in_the_running_desktop_session(self):
        """Removed (./install.sh tidy, say) while desktop mode runs: its session keeps the software
        pointer until desktop mode restarts, which the status says instead of a plain "not installed"."""
        self.gamescope("3.16.30-1")
        session = subprocess.Popen(["sleep", "60"], env={"KWIN_FORCE_SW_CURSOR": "1"})
        self.addCleanup(session.kill)
        self.stub("pgrep", f'[ "${{*: -1}}" = plasmashell ] && echo {session.pid}')
        r = self.run_script("cursor/status.sh")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("until it restarts, or the next reboot", r.stdout)
        self.stub("pgrep", "exit 1")                       # (rebooted, or no desktop mode running)
        r = self.run_script("cursor/status.sh")
        self.assertEqual((r.returncode, r.stdout.strip()), (1, "missing  cursor fix not installed"))



class ShareWhisperModel(Home):
    """Dictation's Whisper model and Full Keyboard's on-device one are the same file: whichever is
    there is hard-linked into the other's place (one copy on disk), only the pinned file, only into
    an installed program, never over a file already there."""
    SCRIPT = ROOT / "lib/link-path/frame-tweaks-share-whisper"
    DATA = b"pretend model"

    def run_it(self, sha=None):
        env = {**sandbox_env(self.home, self.stubs),
               "FRAME_TWEAKS_MODEL_SHA256": sha or hashlib.sha256(self.DATA).hexdigest()}
        r = subprocess.run(["bash", str(self.SCRIPT)], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def paths(self):
        return (self.home / ".local/share/whisper/ggml-small-q8_0.bin",
                self.home / ".local/share/framekeyboard/models/ggml-small-q8_0.bin")

    def test_ours_shared_with_full_keyboard_once_installed(self):
        ours, theirs = self.paths()
        ours.parent.mkdir(parents=True)
        ours.write_bytes(self.DATA)
        self.run_it()
        self.assertFalse(theirs.exists())                             # (Full Keyboard not installed)
        (self.home / ".local/share/framekeyboard").mkdir(parents=True)
        self.assertIn("one copy on disk", self.run_it())
        self.assertEqual(theirs.stat().st_ino, ours.stat().st_ino)    # (the same file, not a copy)
        self.assertEqual(theirs.parent.stat().st_mode & 0o777, 0o700)
        ours.unlink()                                                 # (Dictation uninstalled: theirs stays)
        self.assertEqual(theirs.read_bytes(), self.DATA)

    def test_theirs_shared_with_dictation_and_only_the_pinned_file(self):
        ours, theirs = self.paths()
        theirs.parent.mkdir(parents=True)
        theirs.write_bytes(self.DATA)
        self.run_it()
        self.assertFalse(ours.exists())                               # (Dictation's folder not there yet)
        ours.parent.mkdir(parents=True)
        self.run_it(sha="0" * 64)
        self.assertFalse(ours.exists())                               # (not the pinned file: left alone)
        self.run_it()
        self.assertEqual(ours.stat().st_ino, theirs.stat().st_ino)

    def test_never_over_a_file_already_there(self):
        ours, theirs = self.paths()
        for p, data in ((ours, self.DATA), (theirs, b"its own")):
            p.parent.mkdir(parents=True)
            p.write_bytes(data)
        self.assertEqual(self.run_it(), "")
        self.assertEqual(theirs.read_bytes(), b"its own")


class ClipboardStatus(Home):
    """clipboard-sync starts with desktop mode: not running without it is as it should be; not
    running with it is a warning (Restart starts it). (pgrep is a stand-in.)"""
    def status(self, running, desktop):
        b = self.home / ".local/bin"
        b.mkdir(parents=True, exist_ok=True)
        (b / "clipboard-sync").write_text("#!/bin/sh\n")
        (b / "clipboard-sync").chmod(0o755)
        self.stub("pgrep", f'case "$*" in *clipboard-sync*) {"echo 42" if running else "exit 1"} ;; '
                           f'*ksmserver*) {"echo 7" if desktop else "exit 1"} ;; esac')
        r = self.run_script("clipboard/status.sh")
        return r.returncode, r.stdout.strip()

    def test_not_running_without_desktop_mode_is_fine(self):
        self.assertEqual(self.status(False, False), (0, "ok       installed; starts with desktop mode"))

    def test_not_running_with_desktop_mode_is_a_warning(self):
        self.assertEqual(self.status(False, True), (2, "warning  not running, though desktop mode is (Restart starts it)"))

    def test_running_says_its_version(self):
        v = self.home / ".local/share/frame-tweaks/clipboard-sync/VERSION"
        v.parent.mkdir(parents=True)
        v.write_text("0.3.0\n")
        self.assertEqual(self.status(True, True), (0, "ok       clipboard-sync 0.3.0 running"))

    def test_an_older_build_running_says_what_it_lacks(self):
        """Built by an older Frame Tweaks (no VERSION file, as one still running from then): the
        check stopped where it read that file, without a word, and the tweak read as not installed."""
        self.assertEqual(self.status(True, True), (2, "warning  older build: replaces copied images with text (Reinstall fixes it)"))
        patched = self.home / ".local/share/frame-tweaks/src/clipboard-sync/.sft-patched"
        patched.parent.mkdir(parents=True)
        patched.write_text("keep-images\nsync-sessions\n")
        self.assertEqual(self.status(True, True), (0, "ok       clipboard-sync running"))


class PinnedDownload(Home):
    """fetch_pinned: upstream's file if it's there and unchanged, else the pin's mirror= copy,
    held to the same sha256."""
    GOOD = b"the pinned file\n"

    def fetch(self, upstream, mirror=None, with_mirror=True):
        repo = self.home / "repo"
        (repo / "packs/core/x").mkdir(parents=True, exist_ok=True)
        pin = ["url=https://up.example/f.bin", f"sha256={hashlib.sha256(self.GOOD).hexdigest()}"]
        if with_mirror:
            pin.append("mirror=https://mirror.example/f.bin")
        (repo / "packs/core/x/pin").write_text("\n".join(pin) + "\n")
        files = self.home / "files"
        files.mkdir(exist_ok=True)
        for name, data in (("up", upstream), ("mirror", mirror)):
            if data is not None:
                (files / name).write_bytes(data)
        # curl -fL# -o OUT URL: copy the matching file, or fail like a 404
        self.stub("curl", f'out=$3; case "$4" in *up.example*) f={files}/up ;; *) f={files}/mirror ;; esac\n'
                          '[ -f "$f" ] && cp "$f" "$out" || exit 22')
        env = sandbox_env(self.home, self.stubs)
        out = self.home / "out"
        r = subprocess.run(["bash", "-c", f'source {ROOT}/lib/common.sh; REPO_DIR={repo}; fetch_pinned x {out}'],
                           env=env, capture_output=True, text=True, timeout=30)
        return r, (out.read_bytes() if out.exists() else None)

    def test_upstream_file_is_used(self):
        r, got = self.fetch(self.GOOD, mirror=b"never read")
        self.assertEqual((r.returncode, got), (0, self.GOOD))
        self.assertNotIn("copy", r.stderr)

    def test_gone_upstream_falls_back_to_the_copy(self):
        r, got = self.fetch(None, mirror=self.GOOD)
        self.assertEqual((r.returncode, got), (0, self.GOOD), r.stderr)
        self.assertIn("using Frame Tweaks' copy", r.stderr)

    def test_changed_upstream_falls_back_to_the_copy(self):
        r, got = self.fetch(b"something else", mirror=self.GOOD)
        self.assertEqual((r.returncode, got), (0, self.GOOD), r.stderr)

    def test_a_changed_copy_is_refused_too(self):
        r, _ = self.fetch(None, mirror=b"tampered")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not installing it", r.stderr)

    def test_no_copy_no_fallback(self):
        r, _ = self.fetch(b"something else", with_mirror=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("differs from the pinned file", r.stderr)



class ArrowPadUninstall(Home):
    """Uninstalling asks a running pad to quit (it lets go of its keys and SteamVR as it closes),
    then stops what's still running: it looked at once, and stopped a pad in the middle of closing."""

    def setUp(self):
        super().setUp()
        self.log = self.home / "calls.log"
        stub(self.home / ".local/bin", "arrowpad", f'echo "arrowpad $*" >> "{self.log}"')
        self.stub("pkill", f'echo "pkill $*" >> "{self.log}"')
        self.stub("update-desktop-database", "exit 0")

    def uninstall(self, closes_after):
        """A pad that's still there for its first `closes_after` looks (pgrep), or never (None)."""
        n = self.home / "looks"
        self.stub("pgrep", f'echo x >> "{n}"; ' + ("exit 0" if closes_after is None else
                                                  f'[ "$(wc -l < "{n}")" -le {closes_after} ]'))
        r = self.run_script("arrowpad/uninstall.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        return self.log.read_text()

    def test_a_pad_that_quits_isnt_stopped(self):
        log = self.uninstall(closes_after=5)                 # (half a second)
        self.assertIn("arrowpad --quit --desktop", log)
        self.assertNotIn("pkill", log)

    def test_one_that_doesnt_is(self):
        log = self.uninstall(closes_after=None)
        self.assertIn("pkill -f ^", log)


if __name__ == "__main__":
    unittest.main()


class BtMusicOnly(Home):
    """Bluetooth headphones: music only: its WirePlumber file, the restart that applies it (not
    under SteamVR), and the status telling a file newer than the running WirePlumber."""
    CONF = ".config/wireplumber/wireplumber.conf.d/90-frame-tweaks-bt-music-only.conf"

    def setUp(self):
        super().setUp()
        self.log = self.home / "systemctl.log"
        self.started = self.home / "wireplumber-started"       # the stub's ActiveEnterTimestampMonotonic
        self.started.write_text("1000000000000000\n")          # (long after any file of the test's)
        self.stub("systemctl", f'echo "$@" >> "{self.log}"\n'
                               f'case "$*" in *ActiveEnterTimestampMonotonic*) cat "{self.started}";; esac')
        self.stub("pgrep", "exit 1")                           # SteamVR isn't running

    def restarts(self):
        return "restart wireplumber" in (self.log.read_text() if self.log.exists() else "")

    def test_install_writes_the_roles_and_restarts_wireplumber(self):
        r = self.run_script("bt-music-only/install.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        conf = (self.home / self.CONF).read_text()
        self.assertIn("bluez5.roles", conf)
        self.assertIn("a2dp_source", conf)
        self.assertNotIn("hfp_ag", conf.split("bluez5.roles")[1])
        self.assertTrue(self.restarts())
        self.assertIn("music only", r.stdout)

    def test_install_under_steamvr_waits_for_the_next_start(self):
        self.stub("pgrep", "exit 0")
        r = self.run_script("bt-music-only/install.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.home / self.CONF).exists())
        self.assertFalse(self.restarts())
        self.assertIn("restarts", r.stdout)

    def test_reinstall_leaves_an_unchanged_file_alone(self):
        # (a README edit makes ./install.sh reinstall it at the next login, after WirePlumber
        # started: a rewritten file looked newer than WirePlumber, and status said "Applies when
        # WirePlumber restarts" on a Frame just restarted)
        self.run_script("bt-music-only/install.sh")
        conf = self.home / self.CONF
        os.utime(conf, (1000, 1000))
        self.stub("pgrep", "exit 0")
        r = self.run_script("bt-music-only/install.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(conf.stat().st_mtime, 1000)
        self.assertNotIn("restarts", r.stdout)

    def test_status(self):
        r = self.run_script("bt-music-only/status.sh")
        self.assertEqual((r.returncode, r.stdout.strip()), (1, "missing  not installed"))
        self.run_script("bt-music-only/install.sh")
        r = self.run_script("bt-music-only/status.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("music only", r.stdout)
        self.started.write_text("1000000\n")                   # WirePlumber up since a second after boot
        r = self.run_script("bt-music-only/status.sh")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("Applies when WirePlumber restarts", r.stdout)

    def test_uninstall_removes_the_file_and_restarts(self):
        self.run_script("bt-music-only/install.sh")
        self.log.unlink()
        r = self.run_script("bt-music-only/uninstall.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.home / self.CONF).exists())
        self.assertTrue(self.restarts())
        self.assertEqual(self.run_script("bt-music-only/status.sh").returncode, 1)
