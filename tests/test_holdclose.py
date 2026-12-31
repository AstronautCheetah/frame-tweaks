"""lib/holdclose.py: hold ✕ to close (Arrow Pad, Narrate). Its fill, as a style sheet, for any
step and any style sheet the button had; randomized, fixed seed. (The hold itself: the tests of
Arrow Pad's and Narrate's ✕, test_bh_arrowpad_pad and test_bh_media_narrate.)"""
import random
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
import holdclose  # noqa: E402


class Fill(unittest.TestCase):
    BASES = ["", "padding: 12px 14px; font-size: 20px;", "padding: 0", "QPushButton { color: red; }",
             "  min-width: 0px  "]

    def test_nothing_filled_is_the_button_as_it_was(self):
        for base in self.BASES:
            self.assertEqual(holdclose.fill_style(base, 0, 10, "#232a32"), base)

    def test_full_is_all_red(self):
        for base in self.BASES:
            self.assertIn("background: #c0392b;", holdclose.fill_style(base, 10, 10, "#232a32"))

    def test_any_step_keeps_the_base_and_its_stops_in_order(self):
        rng = random.Random(1234)
        for _ in range(500):
            steps = rng.randint(1, 40)
            step = rng.randint(1, steps - 1) if steps > 1 else 1
            base = rng.choice(self.BASES)
            css = holdclose.fill_style(base, step, steps, "#123456")
            self.assertTrue(css.startswith(base.strip()), (base, css))
            self.assertEqual(css.count("{"), css.count("}"))
            stops = [float(x) for x in re.findall(r"stop:([0-9.]+)", css)]
            self.assertEqual(stops, sorted(stops), css)                   # (Qt wants them in order)
            self.assertTrue(all(0 <= x <= 1 for x in stops), css)
            if 0 < step < steps:
                self.assertLessEqual(abs(stops[1] - step / steps), 0.0005 + 1e-9, css)   # (the edge: 3 decimals)


class Installed(unittest.TestCase):
    def test_with_the_shared_modules(self):
        shared = re.search(r"^SHARED_LIB=\(([^)]*)\)", (ROOT / "lib/common.sh").read_text(), re.M).group(1).split()
        self.assertIn("holdclose.py", shared)


if __name__ == "__main__":
    unittest.main()
