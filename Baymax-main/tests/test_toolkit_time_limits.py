import asyncio
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from features.toolkits import experimental, gemini_tools, time_limits


class TimeLimitTests(unittest.TestCase):
    def test_per_tool_values(self):
        self.assertEqual(time_limits.limit_for("get_weather"), 8)
        self.assertEqual(time_limits.limit_for("get_location"), 8)
        self.assertEqual(time_limits.limit_for("public_knowledge"), 12)
        self.assertEqual(time_limits.limit_for("audiobook"), 15)
        self.assertEqual(time_limits.limit_for("reminder"), 5)
        self.assertEqual(time_limits.limit_for("public_trivia"), time_limits.PUBLIC_DEFAULT)
        self.assertEqual(time_limits.limit_for("something_new"), time_limits.DEFAULT)

    def test_slow_tool_times_out_and_late_result_is_dropped(self):
        release = threading.Event()
        finished = threading.Event()

        def slow():
            release.wait(2)
            finished.set()
            return {"late": True}

        async def go():
            with mock.patch.dict(time_limits.LIMITS, {"slow_tool": 0.05}):
                result = await time_limits.run("slow_tool", slow)
            release.set()
            await asyncio.sleep(0.1)  # Let the late result try to land.
            return result

        with self.assertLogs(time_limits.log, "WARNING"):
            result = asyncio.run(go())
        self.assertEqual(result["error"], "timed_out")
        self.assertIn("try again", result["message"])
        self.assertTrue(finished.wait(1))

    def test_fast_tool_unaffected_and_errors_propagate(self):
        self.assertEqual(asyncio.run(time_limits.run("get_weather", lambda: {"ok": 1})), {"ok": 1})
        with self.assertRaises(ValueError):
            asyncio.run(time_limits.run("get_weather", lambda: (_ for _ in ()).throw(ValueError())))

    def test_hung_tool_does_not_block_shutdown(self):
        start = time.monotonic()
        with mock.patch.dict(time_limits.LIMITS, {"hung": 0.05}):
            asyncio.run(time_limits.run("hung", time.sleep, 5))
        self.assertLess(time.monotonic() - start, 2)

    def test_handle_tool_call_sends_only_timeout_result(self):
        sent = []

        class Session:
            async def send_tool_response(self, function_responses):
                sent.append(function_responses)

        call = SimpleNamespace(id="1", name="get_weather", args={})
        slow = lambda name, args: (time.sleep(0.5), {"late": True})[1]
        with mock.patch.object(gemini_tools, "execute", slow), \
                mock.patch.dict(time_limits.LIMITS, {"get_weather": 0.05}), \
                self.assertLogs(time_limits.log, "WARNING"):
            asyncio.run(gemini_tools.handle_tool_call(Session(), SimpleNamespace(function_calls=[call])))
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0].response["error"], "timed_out")

    def test_orange_pi_line_tools_have_limits(self):
        self.assertEqual(time_limits.limit_for("search_web"), 15)    # it ends itself within 13 s
        self.assertEqual(time_limits.limit_for("listen"), 15)
        for name in ("who_is_here", "identify_speaker", "change_voice", "set_voice_volume"):
            self.assertEqual(time_limits.limit_for(name), 5)

    def test_experimental_uses_same_limits(self):
        call = SimpleNamespace(name="public_trivia", args={})
        slow = lambda name, args: (time.sleep(0.5), {})[1]
        with mock.patch.object(experimental.toolkit, "execute", slow), \
                mock.patch.object(time_limits, "PUBLIC_DEFAULT", 0.05), \
                self.assertLogs(time_limits.log, "WARNING"):
            self.assertEqual(asyncio.run(experimental.run_call(call))["error"], "timed_out")


class VoiceStopTests(unittest.TestCase):
    """A slow call ends when the person speaks over it. Gemini 3.8 hears nothing while a
    tool call is pending (measured 2026-11-29), so the robot has to end the call."""

    def run_call(self, speak_at=None, speak_for=1.0, tool_s=3.0, on_late=None, env=None, **limits):
        """A tool taking tool_s; the person speaks from speak_at for speak_for seconds.
        Returns (result, seconds it took)."""
        release = threading.Event()
        started = time.monotonic()

        def loud():
            if speak_at is None:
                return 0.0
            t = time.monotonic() - started
            return time.monotonic() if speak_at <= t <= speak_at + speak_for else started + min(t, speak_at + speak_for) - 5

        def slow():
            release.wait(tool_s)
            return {"done": True}

        async def go():
            result = await time_limits.run("slow_tool", slow, on_late=on_late)
            return result, time.monotonic() - started
        patches = {"GRACE_S": 0.3, "SPEECH_S": 0.2, "POLL_S": 0.02, "RECENT_S": 0.05, **limits}
        with mock.patch.object(time_limits, "loud_at", loud), mock.patch.dict("os.environ", env or {}), \
                mock.patch.dict(time_limits.LIMITS, {"slow_tool": 2.0}):
            with mock.patch.multiple(time_limits, **patches):
                try:
                    return asyncio.run(go())
                finally:
                    release.set()

    def test_speech_during_a_slow_call_ends_it_with_an_interrupted_result(self):
        with self.assertLogs(time_limits.log, "WARNING"):
            result, took = self.run_call(speak_at=0.4)
        self.assertEqual(result["error"], "interrupted")
        self.assertIn("Answer what they just said", result["message"])
        self.assertLess(took, 1.0)                   # 0.4 s + 0.2 s of speech, not the 2 s limit

    def test_a_call_inside_the_grace_time_is_not_interrupted(self):
        result, took = self.run_call(speak_at=0.0, speak_for=0.25, tool_s=0.25)
        self.assertEqual(result, {"done": True})

    def test_speech_before_the_grace_time_ends_the_call_once_it_is_old_enough(self):
        with self.assertLogs(time_limits.log, "WARNING"):
            result, took = self.run_call(speak_at=0.0, speak_for=0.25)
        self.assertEqual(result["error"], "interrupted")
        self.assertGreaterEqual(took, 0.3)

    def test_a_short_noise_does_not_end_the_call(self):
        result, _ = self.run_call(speak_at=0.4, speak_for=0.05, tool_s=0.9)
        self.assertEqual(result, {"done": True})

    def test_without_a_mic_level_or_switched_off_only_the_time_limit_applies(self):
        result, _ = self.run_call(speak_at=0.4, tool_s=0.9, env={"BAYMAX_TOOL_VOICE_STOP": "0"})
        self.assertEqual(result, {"done": True})
        with mock.patch.object(time_limits, "loud_at", None):
            self.assertEqual(asyncio.run(time_limits.run("get_weather", lambda: {"ok": 1})), {"ok": 1})

    def test_a_result_that_arrives_after_giving_up_is_undone(self):
        late = []
        done = threading.Event()

        def on_late(result):
            late.append(result)
            done.set()
        with self.assertLogs(time_limits.log, "WARNING"):
            result, _ = self.run_call(speak_at=0.4, tool_s=1.0, on_late=on_late)
        self.assertEqual(result["error"], "interrupted")
        self.assertTrue(done.wait(3))
        self.assertEqual(late, [{"done": True}])

    def test_a_book_asked_for_then_stopped_does_not_start_playing(self):
        calls = []

        def execute(name, args):
            calls.append((name, dict(args)))
            return {"status": "playing"} if args.get("action") == "play" else {"status": "stopped"}
        with mock.patch.object(gemini_tools, "execute", execute):
            undo = gemini_tools._stop_late_playback("audiobook", {"action": "play", "title": "Emma"})
            undo({"status": "playing"})
            undo({"error": "not found"})                        # nothing started: nothing to stop
            self.assertIsNone(gemini_tools._stop_late_playback("audiobook", {"action": "pause"}))
            radio = gemini_tools._stop_late_playback("listen", {"action": "play_radio", "station": "jazz"})
            radio({"status": "playing"})
        self.assertEqual(calls, [("audiobook", {"action": "stop"}), ("listen", {"action": "stop"})])

    def test_the_runtime_gives_the_mic_level_to_the_limits(self):
        from pathlib import Path
        source = (Path(__file__).resolve().parents[1] / "realtime_gemini_10.py").read_text(encoding="utf-8")
        self.assertIn("public_toolkit.time_limits.loud_at = lambda: _last_loud_mic_ts", source)


if __name__ == "__main__":
    unittest.main()
