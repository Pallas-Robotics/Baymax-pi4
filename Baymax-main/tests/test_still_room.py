"""Pose is skipped only for an empty room in which nothing changes."""
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from features.pose.still_room import RECHECK_S, StillRoom

ROOT = Path(__file__).resolve().parents[1]


class StillRoomTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.room = StillRoom(clock=lambda: self.now, on=True)
        self.rng = np.random.default_rng(0)
        self.empty = np.full((480, 640, 3), 120, np.uint8)

    def frame(self, noise=8, **change):
        frame = self.empty.astype(int) + self.rng.integers(-noise, noise + 1, self.empty.shape)
        if change:
            y, x, size, level = change["at"]
            frame[y:y + size, x:x + size] += level
        return np.clip(frame, 0, 255).astype(np.uint8)

    def look(self, frame, landmarks=None):
        skipped = self.room.skip(frame)
        if not skipped:
            self.room.checked(landmarks)
        return not skipped

    def test_an_empty_still_room_is_checked_once_a_second(self):
        looked = 0
        for _ in range(100):
            looked += self.look(self.frame())
            self.now += 0.1
        self.assertLessEqual(looked, 11)
        self.assertGreaterEqual(looked, 9)

    def test_with_a_person_in_view_every_frame_is_checked_even_when_nothing_moves(self):
        for _ in range(30):
            self.assertTrue(self.look(self.empty, landmarks=["someone"]))
            self.now += 0.1

    def test_it_costs_nothing_while_someone_is_in_view(self):
        self.look(self.empty, landmarks=["someone"])
        with patch("features.pose.still_room.thumbnail") as work:
            self.look(self.empty, landmarks=["someone"])
        work.assert_not_called()

    def test_someone_coming_in_is_checked_at_once(self):
        self.assertTrue(self.look(self.frame()))
        self.now += 0.1
        self.assertFalse(self.look(self.frame()))
        self.now += 0.1
        self.assertTrue(self.look(self.frame(at=(200, 0, 40, 30))))

    def test_slow_changes_add_up(self):
        self.look(self.empty)
        for step in range(1, 9):
            self.now += 0.1
            if self.look(np.clip(self.empty.astype(int) + step, 0, 255).astype(np.uint8)):
                break
        self.assertLessEqual(step, 7)

    def test_a_new_picture_size_and_the_setting(self):
        self.look(self.empty)
        self.assertTrue(self.look(self.empty[:240, :320]))
        with patch.dict("os.environ", {"BAYMAX_POSE_STILL_SKIP": "0"}):
            off = StillRoom(clock=lambda: self.now)
        off.checked(None)
        self.assertFalse(off.skip(self.empty))
        self.assertLessEqual(RECHECK_S, 1.0)

    def test_an_error_turns_the_check_off_instead_of_stopping_the_camera(self):
        with patch("builtins.print") as printed:
            self.assertFalse(self.room.skip("not a picture"))
            self.room.checked(None)
        self.assertIn("pose checks every frame", printed.call_args[0][0])
        self.assertFalse(self.room.skip(self.empty))

    def test_the_camera_thread_reports_nobody_for_a_skipped_frame(self):
        source = (ROOT / "realtime_gemini_10.py").read_text(encoding="utf-8")
        loop = source[source.index("def _fall_detection_thread"):]
        self.assertIn("if not still_room.skip(frame):\n                        landmarks = landmarker.detect(frame)\n"
                      "                        still_room.checked(landmarks)", loop)
        self.assertLess(loop.index("landmarks = None\n            if landmarker"), loop.index("still_room.skip"))
        self.assertLess(loop.index("still_room.skip"), loop.index("fall_worker.share(landmarks"))


if __name__ == "__main__":
    unittest.main()
