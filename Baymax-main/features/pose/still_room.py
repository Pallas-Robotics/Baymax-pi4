"""Skip pose while the room is empty and nothing in it moves.

Pose is Ember's largest steady cost (about 60% of a fast core on the Orange Pi 4 Pro), and it
ran 10 times a second on an empty, unchanging room too. StillRoom lets the camera thread skip
a frame only when all of these hold:

- the last frame pose looked at had nobody in it. With a person in view, still or moving,
  every frame is checked as before, so fall detection keeps its full rate;
- no 16x16-pixel block has changed in brightness by more than CHANGE since that frame. The
  comparison is with the last frame pose looked at, so slow changes add up and are seen;
- that frame is less than RECHECK_S old: an empty room is still checked every second.

A skipped frame counts as "nobody", which is what pose said about the same picture. Someone
coming into view changes the picture, so the next frame is checked. Risk: a person pose missed
who then doesn't move at all is looked at once a second instead of ten times.

An error in the check turns it off for the run, and pose checks every frame as before.
BAYMAX_POSE_STILL_SKIP=0 turns it off. Frames stay in memory; nothing is stored or sent.
Tests: tests/test_still_room.py.
"""
import os
import time

import numpy as np

BLOCK = 16
CHANGE = 6.0
RECHECK_S = 1.0


def enabled():
    return os.getenv("BAYMAX_POSE_STILL_SKIP", "1") != "0"


def thumbnail(frame):
    import cv2
    height, width = frame.shape[:2]
    small = cv2.resize(frame, (max(1, width // BLOCK), max(1, height // BLOCK)), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)


class StillRoom:
    def __init__(self, clock=time.monotonic, on=None):
        self.clock = clock
        self.on = enabled() if on is None else on
        self.reference = self.checked_at = self.frame = None

    def skip(self, frame):
        """True when pose would only see the same empty room again. Costs nothing while
        someone is in view."""
        if not self.on:
            return False
        self.frame = frame
        if self.reference is None or self.clock() - self.checked_at >= RECHECK_S:
            return False
        now = self._thumbnail(frame)
        return (now is not None and now.shape == self.reference.shape
                and float(np.abs(now - self.reference).max()) <= CHANGE)

    def checked(self, landmarks):
        """What pose said about the frame last given to skip()."""
        empty = self.on and not landmarks and self.frame is not None
        self.reference = self._thumbnail(self.frame) if empty else None
        self.checked_at, self.frame = self.clock(), None

    def _thumbnail(self, frame):
        try:
            return thumbnail(frame)
        except Exception as error:
            self.on = False
            print(f"[CAM] Still-room check turned off ({type(error).__name__}); pose checks every frame.", flush=True)
            return None
