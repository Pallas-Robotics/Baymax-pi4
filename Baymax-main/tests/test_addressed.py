"""Ember answers only what was said to it, judged from the conversation."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

from features.conversational_ability import addressed
from features.conversational_ability.addressed import Judge
from features.conversational_ability.addressing import AddressGate, names_ember


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class JudgeTests(unittest.TestCase):
    def judge(self, answers, **options):
        """`answers`: per model, the text it replies, an exception, or (seconds, text)."""
        self.asked = []

        async def generate_content(model, contents, config):
            self.asked.append((model, contents))
            answer = answers[model]
            if isinstance(answer, tuple):
                await asyncio.sleep(answer[0])
                answer = answer[1]
            if isinstance(answer, Exception):
                raise answer
            return SimpleNamespace(text=answer)
        client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content)))
        judge = Judge(client, clock=Clock(), models=tuple(answers), **options)
        judge.said("user", "Did you take the dog out?")
        return judge

    def test_yes_and_no(self):
        for text, expected in (("YES", True), ("no.", False), (" Yes\n", True), ("maybe", None), (None, None)):
            with self.subTest(text=text):
                self.assertIs(asyncio.run(self.judge({"a": text}).to_ember()), expected)

    def test_the_second_model_is_asked_only_when_the_first_fails_or_is_slow(self):
        self.assertIs(asyncio.run(self.judge({"a": "NO", "b": "YES"}).to_ember()), False)
        self.assertEqual([model for model, _ in self.asked], ["a"])
        self.assertIs(asyncio.run(self.judge({"a": RuntimeError("429"), "b": "YES"}).to_ember()), True)
        slow, addressed.SLOW_S = addressed.SLOW_S, 0.02
        self.addCleanup(setattr, addressed, "SLOW_S", slow)
        self.assertIs(asyncio.run(self.judge({"a": (5, "NO"), "b": "YES"}).to_ember()), True)

    def test_no_answer_in_time_or_nothing_to_judge(self):
        self.assertIsNone(asyncio.run(self.judge({"a": (5, "NO")}, timeout=0.02).to_ember()))
        self.assertIsNone(asyncio.run(self.judge({"a": RuntimeError("429")}).to_ember()))
        judge = self.judge({"a": "YES"})
        judge.said("ember", "Hello!")
        self.assertIsNone(asyncio.run(judge.to_ember()))
        self.assertIsNone(asyncio.run(Judge(None).to_ember()))

    def test_the_conversation_it_reads(self):
        clock = Clock()
        judge = Judge(None, clock=clock)
        judge.said("user", "too long ago")
        clock.now += 1000
        for who, text, pause in (("user", " What", 0.5), ("user", " time is it?", 1), ("ember", "Ten past three.", 5),
                                 ("user", "  ", 1), ("user", "Mike, shall we go?", 0)):
            judge.said(who, text)
            clock.now += pause
        self.assertEqual(judge.conversation(), "Someone: What time is it?\nEmber: Ten past three.\n"
                                               "Someone (6 s later): Mike, shall we go?")
        for number in range(50):
            clock.now += 5
            judge.said("user", f"remark {number}")
        self.assertEqual(len(judge.turns), addressed.TURNS)


class GateWithJudgeTests(unittest.TestCase):
    def gate(self, *answers, **options):
        self.clock = Clock()
        self.judge = Mock(to_ember=AsyncMock(side_effect=list(answers)))
        return AddressGate(judge=self.judge, clock=self.clock, log=Mock(), **options)

    def turn(self, gate, words, reply="Sure."):
        played = []

        async def go():
            if words:
                gate.heard(words)
            await gate.settle()
            gate.reply(lambda: played.append("ok"), reply)
            await gate.settle()
            gate.end()
        asyncio.run(go())
        return bool(played)

    def test_the_judge_decides_when_nobody_says_embers_name(self):
        gate = self.gate(True, False, True)
        self.assertTrue(self.turn(gate, "いいね、作り方は？"))
        gate.spoke(self.clock.now)
        self.clock.now += 2
        self.assertFalse(self.turn(gate, "お父さん、そろそろ出かけようか"))
        self.clock.now += 500
        self.assertTrue(self.turn(gate, "What time is it?"))
        self.assertEqual(self.judge.to_ember.await_count, 3)

    def test_embers_name_and_its_own_messages_need_no_judge(self):
        gate = self.gate()
        self.assertTrue(self.turn(gate, "エンバー、今何時？"))
        gate.prompted()
        self.assertTrue(self.turn(gate, None, "It's time for your medicine."))
        self.judge.to_ember.assert_not_awaited()

    def test_without_an_answer_only_speech_just_after_ember_counts(self):
        gate = self.gate(None, None, None)
        self.assertFalse(self.turn(gate, "What time is it?"))
        gate.spoke(self.clock.now)
        self.clock.now += 5
        self.assertTrue(self.turn(gate, "And tomorrow?"))
        gate.spoke(self.clock.now)
        self.clock.now += 12
        self.assertFalse(self.turn(gate, "And tomorrow?"))

    def test_words_that_arrive_after_the_reply_started_release_it(self):
        gate, played = self.gate(True), []

        async def go():
            await gate.settle()
            gate.reply(lambda: played.append("audio"), "Sure.")
            self.assertTrue(gate.holding())
            gate.heard("can you play some music?")
            await gate.settle()
        asyncio.run(go())
        self.assertEqual(played, ["audio"])

    def test_new_words_while_the_judge_thinks_are_judged_again(self):
        gate = self.gate()

        async def slow():
            self.judge.to_ember.side_effect = [True]
            self.clock.now += 1
            gate.heard(" Mike?")
            return False
        self.judge.to_ember.side_effect = slow
        played = []

        async def go():
            gate.heard("Shall we go,")
            await gate.settle()
            await gate.settle()
            gate.reply(lambda: played.append("ok"), "Yes")
        asyncio.run(go())
        self.assertEqual(played, ["ok"])

    def test_one_question_per_remark_and_only_what_was_played_is_embers(self):
        gate = self.gate(False, True)

        async def go():
            gate.heard("Did you see Mike?")
            for piece in ("I ", "have ", "not."):
                await gate.settle()
                gate.reply(lambda: None, piece)
            gate.end()
            gate.heard("Sing for me")
            await gate.settle()
            gate.reply(lambda: None, "La la")
        asyncio.run(go())
        self.assertEqual(self.judge.to_ember.await_count, 2)
        self.assertEqual([call.args for call in self.judge.said.call_args_list],
                         [("user", "Did you see Mike?"), ("user", "Sing for me"), ("ember", "La la")])

    def test_turned_off_it_asks_nothing(self):
        gate = self.gate(enabled=False)
        self.assertTrue(self.turn(gate, "Did you take the dog out?"))
        self.judge.to_ember.assert_not_awaited()


class JapaneseNameTests(unittest.TestCase):
    def test_embers_name(self):
        for text in ("エンバー、おはよう", "ねえエンバー", "ハローエンバー", "エン バー、今何時", "アンバー、聞いて", "えんばー", "엠버, 안녕"):
            with self.subTest(text=text):
                self.assertTrue(names_ember(text))
        for text in ("メンバーが来る", "ノベンバー", "エンバーミング", "お母さん、醤油取って", "アンバランス"):
            with self.subTest(text=text):
                self.assertFalse(names_ember(text))


if __name__ == "__main__":
    unittest.main()
