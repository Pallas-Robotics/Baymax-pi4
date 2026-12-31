"""Was that said to Ember? Judged from the conversation, not from a name or a time limit.

Gemini Live answers most of what it hears, so in a family's living room Ember joined every
conversation (ember-004, 2026-12-31). Before a reply is played, a small, fast Gemini model
reads the last few turns and says whether the latest remark was meant for Ember; if not,
the reply is dropped (addressing.AddressGate). It looks at who is being answered, what is
being talked about and Ember's name in any spelling. Calls for help always count.

- Input: the last TURNS turns as text (RAM only), with the seconds between them.
- Sent to: Google, the same account and key as the conversation itself. Nothing is stored.
- Asked only when a reply is waiting and nobody said Ember's name; the second of MODELS only
  when the first fails or takes SLOW_S (Google's free tier allows 15 requests a minute each).
- No answer in TIMEOUT_S: the gate falls back to its own rule (Ember's name, or speech
  shortly after Ember spoke).
- BAYMAX_ADDRESS_JUDGE=0 turns it off. Tests: tests/test_addressed.py;
  evals/addressed_eval.py runs it on written conversations.
"""
import asyncio
import collections
import os
import time

MODELS = ("gemini-3.1-flash-lite", "gemini-flash-lite-latest")
TIMEOUT_S = 1.5
SLOW_S = 0.6
TURNS = 10
TURN_CHARS = 300
FORGET_S = 300.0

PROMPT = """Ember is a small companion robot in a family's home. Its microphone hears everyone in the \
room, also when people talk to each other, on the phone, or when a TV is on. Speech recognition makes \
mistakes, and all people are written as "Someone": several people may be talking.

Decide whether the LAST remark was said TO Ember, using the whole conversation:
- YES if it uses Ember's name to call or ask it (any spelling or mishearing: Ember, Amber, エンバー, \
アンバー, えんばー, एम्बर, 엠버), answers what Ember just asked, or carries on what that person and Ember are \
talking about (a follow-up question, a request, a thank you or a correction to it).
- YES if it reacts to what Ember just said: agrees, disagrees ("No, today is Thursday"), jokes, or shares a feeling or something \
about themselves, and nobody else has been talking since.
- YES if it asks more about the subject Ember was asked about, something Ember would know and the \
people in the room would not, even when someone passed Ember's answer on to another person in between.
- YES if someone seems hurt, has fallen or calls for help, whoever they call.
- YES for a request or question that only makes sense for a robot assistant (the time, a timer, music, \
the weather, "stop", "speak louder"), when no conversation between people is going on.
- NO if people are talking to each other: it answers another person rather than Ember, uses another \
person's name or a family word (Mum, おばあちゃん), or is about their own plans, food, chores or things \
in the room that Ember has no part in, even right after Ember spoke.
- NO if it talks ABOUT Ember rather than to it, sounds like TV or a phone call, or is a stray word or a \
sound with no clear link to what Ember said.
If it could be either, look at who spoke last: right after Ember spoke, YES unless it is clearly for \
someone else; after another person spoke, NO.

Conversation, oldest first:
{conversation}

Was the last remark said to Ember? Answer only YES or NO."""


def enabled():
    return os.getenv("BAYMAX_ADDRESS_JUDGE", "1") != "0"


class Judge:
    def __init__(self, client=None, clock=time.monotonic, models=MODELS, timeout=TIMEOUT_S):
        self.client, self.clock, self.models, self.timeout = client, clock, models, timeout
        self.turns = collections.deque(maxlen=TURNS)

    def said(self, who, text):
        """Add to the conversation: `who` is "user" or "ember"; pieces of a turn are joined."""
        if not text or not text.strip():
            return
        now = self.clock()
        if self.turns and self.turns[-1][0] == who and now - self.turns[-1][3] < 2.0:
            self.turns[-1][1] = (self.turns[-1][1] + text)[-TURN_CHARS:]
            self.turns[-1][3] = now
        else:
            self.turns.append([who, text[-TURN_CHARS:], now, now])

    def conversation(self):
        now, lines, before = self.clock(), [], None
        for who, text, started, ended in self.turns:
            if now - ended > FORGET_S:
                continue
            pause = f" ({started - before:.0f} s later)" if before is not None and started - before >= 3 else ""
            lines.append(f"{'Ember' if who == 'ember' else 'Someone'}{pause}: {' '.join(text.split())}")
            before = ended
        return "\n".join(lines)

    async def _ask(self, model, prompt):
        from google.genai import types
        response = await self.client.aio.models.generate_content(
            model=model, contents=prompt, config=types.GenerateContentConfig(
                temperature=0, max_output_tokens=20, thinking_config=types.ThinkingConfig(thinking_level="minimal")))
        answer = (response.text or "").strip().upper()
        if answer.startswith("YES"):
            return True
        if answer.startswith("NO"):
            return False
        raise ValueError(f"unexpected answer {answer[:20]!r}")

    async def to_ember(self):
        """True or False for the latest remark, or None when no model answered in time."""
        if self.client is None or not self.turns or self.turns[-1][0] != "user":
            return None
        prompt = PROMPT.format(conversation=self.conversation())
        try:
            async with asyncio.timeout(self.timeout):
                return await self._first_answer(prompt)
        except TimeoutError:
            return None

    async def _first_answer(self, prompt):
        """The first model's answer; the next is asked as well once one fails or takes SLOW_S."""
        waiting, running = list(self.models), set()
        try:
            while waiting or running:
                if waiting:
                    running.add(asyncio.create_task(self._ask(waiting.pop(0), prompt)))
                done, running = await asyncio.wait(running, timeout=SLOW_S if waiting else None,
                                                   return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    if task.exception() is None:
                        return task.result()
        finally:
            for task in running:
                task.cancel()
        return None
