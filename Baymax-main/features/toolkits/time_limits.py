"""Per-tool time limits, and stopping a slow tool call by voice.

A hung weather, lookup or audiobook call left Ember silent while Gemini waited: the
receive loop awaits the tool's result, so nothing the person said got an answer until
the service gave up (LibriVox: up to 20 s a request). Two bounds now end every call:

- Time (Svanik's per-tool limits, JoeKojima/Baymax 66a3419): each call has a limit
  and returns a `timed_out` result Ember can speak.
- Voice: once a call has run GRACE_S, SPEECH_S of the person's speech ends it with
  an `interrupted` result that tells Gemini to answer what they just said instead
  ("stop", "never mind", or a new question). Why here and not left to Gemini,
  measured against the Live API on 2026-11-29 with a weather call held open and
  "Ember, stop. Never mind." said 3 s in: Gemini 2.5 (interruptions on while the mic
  is muted in replies) cancelled the call itself, but the robot could not hear that
  while it awaited the tool; Gemini 3.8 sent nothing at all, not even the transcript,
  until it got the tool's result, then answered "Okay, I'll stop."

Speech is the mic level the runtime already tracks for its own gates (the cleaned
signal above INTERRUPT_RMS_THRESHOLD; Ember's own voice and a playing book are
muted or withheld before it). Calls that finish within GRACE_S, nearly all of them,
are never interrupted. BAYMAX_TOOL_VOICE_STOP=0 turns the voice bound off.

In both cases the worker thread keeps running but its result is dropped, and
`on_late` gets that result so the caller can undo it (a book that started playing
after the person said stop is stopped). Workers are daemon threads, so a hung
service cannot block shutdown. Nothing new is sent anywhere.
Tests: tests/test_toolkit_time_limits.py.
"""
import asyncio
import logging
import os
import threading
import time

log = logging.getLogger(__name__)

DEFAULT = 10.0
PUBLIC_DEFAULT = 12.0  # Unlisted experimental public_* web lookups.
LIMITS = {
    # Local, no network: should be near instant.
    "local_clock": 5.0, "reminder": 5.0, "household_list": 5.0, "set_eye_expression": 5.0,
    "set_voice_volume": 5.0, "change_voice": 5.0, "brain_game": 5.0,
    "public_capabilities": 5.0, "public_feed_preferences": 5.0,
    # Who is here: answered from the latest recognition results (identify_speaker waits 1.5 s).
    "who_is_here": 5.0, "identify_speaker": 5.0, "remember_person": 5.0, "remember_voice": 5.0,
    "decline_to_be_remembered": 5.0, "forget_person": 5.0,
    # Location and weather.
    "get_location": 8.0, "set_location": 8.0, "get_weather": 8.0,
    "public_find_place": 8.0, "public_weather": 8.0, "public_air_quality": 8.0,
    # Search-style lookups. search_web ends itself within 13 s (web_search.TOTAL_S).
    "public_knowledge": 12.0, "public_books": 12.0, "public_headlines": 12.0, "search_web": 15.0,
    # LibriVox / radio search and stream start.
    "audiobook": 15.0, "listen": 15.0,
}
GRACE_S = 1.5    # a call this young is never ended by speech (most finish well inside it)
SPEECH_S = 0.5   # this much of the person's speech during an older call ends it
POLL_S = 0.1
RECENT_S = 0.15  # a loud mic block this recent means they are speaking now

# The runtime sets this to a function returning time.monotonic() of the last loud mic
# block (realtime_gemini_10._last_loud_mic_ts). Unset (tests, tools run outside the
# runtime): only the time limit applies.
loud_at = None


def limit_for(name):
    if name in LIMITS:
        return LIMITS[name]
    return PUBLIC_DEFAULT if str(name).startswith("public_") else DEFAULT


def voice_stop_enabled():
    return os.getenv("BAYMAX_TOOL_VOICE_STOP", "1") != "0"


def timed_out(name):
    return {"error": "timed_out",
            "message": "The service for this request couldn't be reached just now. "
                       "Tell the person briefly and offer to try again."}


def interrupted(name):
    return {"error": "interrupted",
            "message": "The person started talking before this finished, so it was stopped and has no "
                       "result. Answer what they just said instead. If they asked you to stop or said "
                       "never mind, just confirm briefly. If you didn't catch anything, say you stopped "
                       "and offer to try again."}


async def _spoken_over(started, clock=time.monotonic, sleep=asyncio.sleep):
    """Returns once the person has spoken for SPEECH_S during a call older than GRACE_S.
    Never returns without a mic level source or with the voice bound off."""
    if loud_at is None or not voice_stop_enabled():
        await asyncio.Event().wait()
    speech = 0.0
    while True:
        await sleep(POLL_S)
        now = clock()
        try:
            last = loud_at()
        except Exception:
            last = None
        if last is not None and last >= started and now - last <= RECENT_S:
            speech += POLL_S
        if speech >= SPEECH_S and now - started >= GRACE_S:
            return


async def run(name, func, *args, on_late=None):
    """Run blocking func(*args) in a daemon thread until it returns, name's time limit
    passes, or the person speaks over it (see the module text). Returns its result,
    or timed_out(name) / interrupted(name).

    A call that was given up on keeps running, but its result is discarded: the
    future is already cancelled and this coroutine has returned, so a late value can
    never reach Gemini. `on_late(result)` is then called in the worker thread with
    that value, to undo what the call did. A daemon thread (not the default executor,
    which asyncio.run joins on exit) means a hung service cannot block shutdown.
    """
    seconds = limit_for(name)
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    gave_up = threading.Event()

    def undo(value):
        try:
            on_late(value)
        except Exception:
            log.warning("Toolkit call %s: undoing its late result failed", name, exc_info=True)

    def settle(ok, value):
        if not future.done():
            future.set_result(value) if ok else future.set_exception(value)
        elif ok and on_late is not None and gave_up.is_set():
            # Given up on while this result was on its way to the loop: undo it off the loop.
            threading.Thread(target=undo, args=(value,), name=f"tool-{name}-undo", daemon=True).start()

    def work():
        try:
            outcome = (True, func(*args))
        except BaseException as exc:  # Re-raised in the awaiting coroutine.
            outcome = (False, exc)
        if gave_up.is_set():       # Cancelled by the timeout or by speech: drop the late result.
            if on_late is not None and outcome[0]:
                undo(outcome[1])
            return
        try:
            loop.call_soon_threadsafe(settle, *outcome)
        except RuntimeError:
            pass  # Loop already closed (shutdown): nothing to deliver.

    started = time.monotonic()
    threading.Thread(target=work, name=f"tool-{name}", daemon=True).start()
    speech = asyncio.ensure_future(_spoken_over(started))
    try:
        done, _ = await asyncio.wait({future, speech}, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
        if future in done:
            return future.result()
        gave_up.set()
        future.cancel()
        if speech in done:
            log.warning("Toolkit call %s stopped after %.1f s: the person spoke", name, time.monotonic() - started)
            return interrupted(name)
        log.warning("Toolkit call %s timed out after %.0f s", name, seconds)
        return timed_out(name)
    finally:
        speech.cancel()
