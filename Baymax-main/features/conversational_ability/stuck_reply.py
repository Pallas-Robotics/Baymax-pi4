"""Notice when Gemini hears people but never finishes the turn, and start a fresh session.

On ember-004 (2026-12-31, gemini-3.8-live) a session went on transcribing the room for
almost five minutes without a reply or a turn_complete: Ember was silent and its eyes
stayed on "thinking" until it was restarted by hand. The connection was open and messages
kept arriving, so nothing else noticed.

`StuckReply` times each turn from the first words Gemini heard. Reply audio, a tool call,
an interruption or turn_complete (also Gemini's choice to stay silent) ends the wait.
After LIMIT_S without any of them, and QUIET_S without sound so that nobody is cut off, or
after FORCED_S in a room that is never quiet, between_turns() moves to a fresh session,
which gets the last turns in its instructions (voice_choice.extend_config). When that
doesn't help either, each further try waits twice as long, up to MAX_S.

BAYMAX_STUCK_REPLY=0 turns it off. Nothing is stored or sent. Tests: tests/test_stuck_reply.py.
"""
import os

LIMIT_S = 45.0
QUIET_S = 4.0
FORCED_S = 90.0
MAX_S = 600.0


def enabled():
    return os.getenv("BAYMAX_STUCK_REPLY", "1") != "0"


class StuckReply:
    def __init__(self):
        self.since = None
        self.tries = 0

    def heard(self, now):
        if self.since is None:
            self.since = now

    def answered(self):
        self.since = None
        self.tries = 0

    def new_connection(self):
        self.since = None

    def due(self, now, quiet_for):
        """Whether to give up on this session, `quiet_for` seconds after the last sound."""
        if self.since is None or not enabled():
            return False
        waited, longer = now - self.since, 2 ** min(self.tries, 10)
        if waited >= min(FORCED_S * longer, MAX_S):
            return True
        return waited >= min(LIMIT_S * longer, MAX_S) and quiet_for >= QUIET_S

    def give_up(self, now):
        """Count the try; returns how long people had been waiting."""
        waited = now - self.since
        self.since = None
        self.tries += 1
        return waited
