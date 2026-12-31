"""The few filters Ember uses, without importing scipy.signal.

`import scipy.signal` also loads scipy.stats, scipy.optimize and their generated
documentation: about 2 s of CPU on an M1, several on the Orange Pi's slow cores. Ember's
main process paid it at every start, and the voice recognition process paid it while the
first person of the day was talking (found with flame graphs, 2026-12-27).

- butter_sos(order, cutoff, kind, rate): the same Butterworth filter as scipy.signal.butter
  (output='sos'), for 'highpass' (one cutoff) and 'bandpass' (two).
- sosfilt(sos, x, state): scipy's own compiled routine, loaded from its file by itself. If
  that ever fails (a scipy that moved it), scipy.signal is imported as before.
- lowpass_fir(count, cutoff, rate), fir_filter(taps, x, tail): scipy.signal.firwin (Hamming)
  and lfilter with its state, kept as the last input samples.
- decimate(audio, factor): scipy.signal.resample_poly(audio, 1, factor), the same filter
  and the same output length.

Inputs and outputs are numpy arrays; no device, file or network use.
Tests: tests/test_signal_filters.py compares each with scipy.signal.
"""
import functools
import glob
import importlib.util
import os

import numpy as np


def butter_sos(order, cutoff, kind, rate):
    if order % 2:
        raise ValueError("Only even orders are supported.")
    warped = 2 * rate * np.tan(np.pi * np.atleast_1d(np.asarray(cutoff, float)) / rate)
    prototype = np.exp(1j * np.pi * (2 * np.arange(order // 2) + order + 1) / (2 * order))
    if kind == "highpass" and len(warped) == 1:
        poles = warped[0] / prototype
        zeros = (1.0, 1.0)
    elif kind == "bandpass" and len(warped) == 2:
        center, half = np.sqrt(warped[0] * warped[1]), prototype * (warped[1] - warped[0]) / 2
        offset = np.sqrt(half ** 2 - center ** 2)
        poles = np.concatenate((half + offset, half - offset))
        zeros = (1.0, -1.0)
    else:
        raise ValueError("Use one cutoff for 'highpass' or two for 'bandpass'.")
    digital = (2 * rate + poles) / (2 * rate - poles)
    sos = np.array([[1.0, -sum(zeros), zeros[0] * zeros[1], 1.0, -2 * pole.real, abs(pole) ** 2]
                    for pole in sorted(digital, key=abs)])
    middle = np.pi if kind == "highpass" else 2 * np.arctan(np.sqrt(warped[0] * warped[1]) / (2 * rate))
    z = np.exp(-1j * middle * np.arange(3))
    sos[0, :3] /= abs(np.prod((sos[:, :3] @ z) / (sos[:, 3:] @ z)))
    return sos


@functools.lru_cache(maxsize=1)
def _compiled():
    try:
        folder = importlib.util.find_spec("scipy").submodule_search_locations[0]
        path = next(p for p in glob.glob(os.path.join(folder, "signal", "_sosfilt.*"))
                    if p.endswith((".so", ".pyd")))
        spec = importlib.util.spec_from_file_location("scipy.signal._sosfilt", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        probe = np.ones((1, 4))
        module._sosfilt(np.array([[0.5, 0, 0, 1.0, 0, 0]]), probe, np.zeros((1, 1, 2)))
        return module._sosfilt if np.allclose(probe, 0.5) else None
    except Exception:
        return None


def sosfilt(sos, x, state=None):
    """(filtered x, new state) for one channel; `state` is zeros((len(sos), 2)) at the start."""
    state = np.zeros((len(sos), 2)) if state is None else state
    run = _compiled()
    if run is None:
        from scipy.signal import sosfilt as whole
        return whole(sos, x, zi=state)
    out, after = np.array(x, np.float64)[None], np.array(state, np.float64)[None]
    run(np.ascontiguousarray(sos, np.float64), out, after)
    return out[0], after[0]


def lowpass_fir(count, cutoff, rate):
    offset = np.arange(count) - (count - 1) / 2
    taps = np.sinc(2 * cutoff / rate * offset) * np.hamming(count)
    return taps / taps.sum()


def fir_filter(taps, x, tail):
    """(filtered x, new tail) for one block; `tail` is zeros(len(taps) - 1) at the start."""
    joined = np.concatenate((tail, np.asarray(x, np.float64)))
    return np.convolve(joined, taps, "valid"), joined[len(joined) - len(taps) + 1:]


@functools.lru_cache(maxsize=4)
def _lowpass(factor):
    reach = 10 * factor
    taps = np.sinc(np.arange(-reach, reach + 1) / factor) * np.kaiser(2 * reach + 1, 5.0)
    return taps / taps.sum()


def decimate(audio, factor):
    audio = np.asarray(audio)
    if factor == 1 or not len(audio):
        return audio
    taps = _lowpass(factor)
    reach = len(taps) // 2
    padded = np.pad(audio, (reach, reach + factor))
    windows = np.lib.stride_tricks.sliding_window_view(padded, len(taps))[::factor]
    return (windows @ taps.astype(padded.dtype))[:-(-len(audio) // factor)]
