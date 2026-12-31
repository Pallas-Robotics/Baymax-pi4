"""A session that hears people but never answers is given up."""
import unittest
from unittest.mock import patch

from features.conversational_ability.stuck_reply import StuckReply


class StuckReplyTests(unittest.TestCase):
    def setUp(self):
        self.stuck = StuckReply()

    def test_waits_from_the_first_words_for_a_quiet_moment(self):
        self.stuck.heard(100.0)
        self.stuck.heard(140.0)
        self.assertFalse(self.stuck.due(144.0, quiet_for=10.0))
        self.assertFalse(self.stuck.due(146.0, quiet_for=1.0))
        self.assertTrue(self.stuck.due(146.0, quiet_for=5.0))
        self.assertTrue(self.stuck.due(190.0, quiet_for=0.0))

    def test_an_answer_or_a_new_connection_ends_the_wait(self):
        for end in (self.stuck.answered, self.stuck.new_connection):
            self.stuck.heard(100.0)
            end()
            self.assertFalse(self.stuck.due(1000.0, quiet_for=100.0))

    def test_nobody_talking_is_never_stuck(self):
        self.assertFalse(self.stuck.due(10_000.0, quiet_for=10_000.0))

    def test_each_try_without_an_answer_waits_twice_as_long(self):
        self.stuck.heard(0.0)
        self.assertEqual(self.stuck.give_up(50.0), 50.0)
        self.stuck.new_connection()
        self.stuck.heard(100.0)
        self.assertFalse(self.stuck.due(189.0, quiet_for=10.0))
        self.assertTrue(self.stuck.due(191.0, quiet_for=10.0))
        for _ in range(20):
            self.stuck.heard(0.0)
            self.stuck.give_up(1.0)
        self.stuck.heard(0.0)
        self.assertTrue(self.stuck.due(601.0, quiet_for=0.0))
        self.stuck.answered()
        self.stuck.heard(1000.0)
        self.assertTrue(self.stuck.due(1046.0, quiet_for=5.0))

    def test_the_setting_turns_it_off(self):
        self.stuck.heard(0.0)
        with patch.dict("os.environ", {"BAYMAX_STUCK_REPLY": "0"}):
            self.assertFalse(self.stuck.due(1000.0, quiet_for=100.0))


if __name__ == "__main__":
    unittest.main()
