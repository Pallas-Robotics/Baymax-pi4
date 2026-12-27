"""Ember's own small filters give what scipy.signal gives, without importing it."""
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from features import signal_filters as filters

ROOT = Path(__file__).resolve().parents[1]


class SignalFilterTests(unittest.TestCase):
    def setUp(self):
        self.noise = np.random.default_rng(3).normal(0, 3000, 48000)

    def test_butterworth_output_matches_scipy(self):
        from scipy import signal
        for kind, cutoff in (("highpass", 200), ("highpass", 80), ("bandpass", (100, 7000))):
            with self.subTest(kind=kind, cutoff=cutoff):
                theirs = signal.sosfilt(signal.butter(4, cutoff, btype=kind, fs=48000, output="sos"), self.noise)
                ours, _ = filters.sosfilt(filters.butter_sos(4, cutoff, kind, 48000), self.noise)
                self.assertLess(np.abs(ours - theirs).max(), 1e-3)

    def test_block_by_block_equals_one_pass_and_leaves_the_input_alone(self):
        sos = filters.butter_sos(4, 200, "highpass", 48000)
        whole, _ = filters.sosfilt(sos, self.noise)
        state, parts, before = np.zeros((len(sos), 2)), [], self.noise.copy()
        for start in range(0, len(self.noise), 960):
            part, state = filters.sosfilt(sos, self.noise[start:start + 960], state)
            parts.append(part)
        np.testing.assert_allclose(np.concatenate(parts), whole, atol=1e-6)
        np.testing.assert_array_equal(self.noise, before)

    def test_without_the_compiled_routine_scipy_is_used_as_before(self):
        sos = filters.butter_sos(4, 200, "highpass", 48000)
        usual, state = filters.sosfilt(sos, self.noise[:960])
        with patch.object(filters, "_compiled", return_value=None):
            other, other_state = filters.sosfilt(sos, self.noise[:960])
        np.testing.assert_allclose(other, usual, atol=1e-6)
        np.testing.assert_allclose(other_state, state, atol=1e-6)

    def test_decimate_matches_resample_poly(self):
        from scipy.signal import resample_poly
        for count in (1, 2, 3, 500, 47999, 48000, 48001):
            audio = (self.noise if count > 48000 else self.noise[:count]).astype(np.float32) / 32768
            theirs, ours = resample_poly(audio, 1, 3), filters.decimate(audio, 3)
            self.assertEqual(len(ours), len(theirs))
            np.testing.assert_allclose(ours, theirs, atol=1e-5)

    def test_streaming_fir_matches_firwin_and_lfilter(self):
        from scipy.signal import firwin, lfilter
        taps = filters.lowpass_fir(63, 7200, 48000)
        np.testing.assert_allclose(taps, firwin(63, 7200, fs=48000), atol=1e-12)
        tail, state = np.zeros(62), np.zeros(62)
        for size in (1024, 960, 10, 1024):
            block, self.noise = self.noise[:size], self.noise[size:]
            ours, tail = filters.fir_filter(taps, block, tail)
            theirs, state = lfilter(taps, 1.0, block, zi=state)
            np.testing.assert_allclose(ours, theirs, atol=1e-6)

    def test_ember_starts_and_recognises_a_voice_without_scipy_signal(self):
        code = ("import sys, numpy as np\n"
                "from features.conversational_ability import processing\n"
                "from features.person_recognition import voices\n"
                "processing.FanFilter(48000, 200)(np.ones(960, np.int16)); processing.ComfortNoise().fill(960)\n"
                "voices.to_model_audio(np.zeros(48000, np.int16), 48000)\n"
                "sys.exit('scipy.signal' in sys.modules or 'scipy.stats' in sys.modules)")
        self.assertEqual(subprocess.run([sys.executable, "-c", code], cwd=ROOT).returncode, 0)


if __name__ == "__main__":
    unittest.main()
