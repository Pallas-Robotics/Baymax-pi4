"""Import MediaPipe without matplotlib.

mediapipe's drawing helpers import matplotlib.pyplot, which is most of the time
`import mediapipe` takes (4.7 of 6.0 s in a loaded test, 2026-12-27) and is used only to
plot landmarks in a window. The pose process loads MediaPipe at every start, and the first
camera frame and the greeting wait for it. An empty stand-in takes matplotlib's place
during the import and is removed afterwards, so anything else can still import the real one.

BAYMAX_MEDIAPIPE_MATPLOTLIB=1 loads it as before. Nothing is opened or sent.
Tests: tests/test_mediapipe_loader.py.
"""
import os
import sys
import types

_STANDINS = ("matplotlib", "matplotlib.pyplot")


def load():
    """The mediapipe module."""
    if "mediapipe" in sys.modules or "matplotlib" in sys.modules \
            or os.getenv("BAYMAX_MEDIAPIPE_MATPLOTLIB", "0") == "1":
        import mediapipe
        return mediapipe
    placed = {name: types.ModuleType(name) for name in _STANDINS}
    placed["matplotlib"].pyplot = placed["matplotlib.pyplot"]
    placed["matplotlib"].__path__ = []
    sys.modules.update(placed)
    try:
        import mediapipe
        return mediapipe
    except ImportError:
        for name in [n for n in sys.modules if n.split(".")[0] == "mediapipe"]:
            del sys.modules[name]
        _remove(placed)
        import mediapipe
        return mediapipe
    finally:
        _remove(placed)


def _remove(placed):
    for name, module in placed.items():
        if sys.modules.get(name) is module:
            del sys.modules[name]
