"""MediaPipe is imported without matplotlib, and the real matplotlib stays importable."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "import matplotlib.pyplot as plt\nREAL = hasattr(plt, 'plot')\n"


class MediaPipeLoaderTests(unittest.TestCase):
    def run_code(self, code, mediapipe=PACKAGE, env=None):
        import os
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "mediapipe.py").write_text(mediapipe)
            Path(folder, "matplotlib").mkdir()
            Path(folder, "matplotlib", "__init__.py").write_text("")
            Path(folder, "matplotlib", "pyplot.py").write_text("def plot(): pass\nLoaded = 1\n")
            paths = os.pathsep.join([folder, str(ROOT)])
            result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                                    env={**os.environ, "PYTHONPATH": paths, **(env or {})})
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.split()

    def test_matplotlib_is_not_loaded_and_can_be_imported_later(self):
        out = self.run_code("import sys\nfrom features import mediapipe_loader as m\nmp = m.load()\n"
                            "print(mp.REAL, 'matplotlib' in sys.modules, m.load() is mp)\n"
                            "import matplotlib.pyplot as plt\nprint(plt.Loaded)")
        self.assertEqual(out, ["False", "False", "True", "1"])

    def test_a_mediapipe_that_needs_more_of_matplotlib_gets_the_real_one(self):
        out = self.run_code("from features import mediapipe_loader as m\nprint(m.load().REAL)",
                            mediapipe="from matplotlib.pyplot import plot\nREAL = True\n")
        self.assertEqual(out, ["True"])

    def test_the_setting_loads_it_as_before(self):
        out = self.run_code("from features import mediapipe_loader as m\nprint(m.load().REAL)",
                            env={"BAYMAX_MEDIAPIPE_MATPLOTLIB": "1"})
        self.assertEqual(out, ["True"])


if __name__ == "__main__":
    unittest.main()
