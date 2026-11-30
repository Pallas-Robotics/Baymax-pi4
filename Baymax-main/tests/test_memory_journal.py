"""The unsaved conversation on disk (features/memory_palace/journal.py) and its wiring."""
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch

from features.memory_palace import journal
from test_public_core_integration import load_function

ROOT = Path(__file__).resolve().parents[1]


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, journal.FILE_NAME)

    def test_fragments_come_back_as_utterances_after_a_power_cut(self):
        log = journal.Journal(self.path, start=False)
        for speaker, text, new in (("user", "My dog", True), ("user", " is Rex.", False),
                                   ("gemini", "Rex! Lovely.", True), ("user", "He is", True),
                                   ("user", " seven.", False)):
            log.add(speaker, text, new)
        self.assertTrue(log.flush())
        # Nothing was "closed": a new process reads the same file.
        self.assertEqual(journal.load(self.path),
                         [["user", "My dog is Rex."], ["gemini", "Rex! Lovely."], ["user", "He is seven."]])
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_a_line_torn_by_the_power_cut_is_skipped(self):
        log = journal.Journal(self.path, start=False)
        log.add("user", "I take my pills at eight.", True)
        log.flush()
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write('{"s": "gemini", "t": "Got it, ei')          # cut mid-write
        self.assertEqual(journal.load(self.path), [["user", "I take my pills at eight."]])

    def test_after_a_save_only_the_unsaved_part_stays_on_disk(self):
        log = journal.Journal(self.path, start=False)
        log.add("user", "Saved already.", True)
        log.add("gemini", "Noted.", True)
        log.rewrite([["user", "Still unsaved"]])      # the save kept one utterance
        log.add("user", ", and more.", False)         # heard after the save
        log.flush()
        self.assertEqual(journal.load(self.path), [["user", "Still unsaved, and more."]])
        log.rewrite([])
        log.flush()
        self.assertEqual(journal.load(self.path), [])

    def test_the_writer_thread_puts_fragments_on_disk_within_the_sync_interval(self):
        log = journal.Journal(self.path, sync_every=0.05)
        log.add("user", "hello", True)
        self.assertTrue(log.flush(2.0))
        self.assertEqual(journal.load(self.path), [["user", "hello"]])
        self.assertTrue(log.thread.daemon)            # never holds up a stop

    def test_a_disk_error_is_reported_once_and_never_raises(self):
        log = journal.Journal(os.path.join(self.dir.name, "missing", "dir", "j.jsonl"), start=False)
        with patch("builtins.print") as printed:
            log.add("user", "one", True)
            log.flush()
            log.add("user", "two", True)
            log.flush()
        self.assertTrue(log.failed)
        self.assertEqual(printed.call_count, 1)

    def test_missing_file_garbage_and_the_off_switch(self):
        self.assertEqual(journal.load(self.path), [])
        Path(self.path).write_text('not json\n{"s": 1, "t": "x"}\n{"s": "user", "t": ""}\n[1]\n')
        self.assertEqual(journal.load(self.path), [])
        with patch.dict(os.environ, {"BAYMAX_MEMORY_JOURNAL": "0"}):
            self.assertFalse(journal.enabled())
        self.assertTrue(journal.enabled())


class RuntimeWiringTests(unittest.TestCase):
    """The v10 runtime's own functions, with the journal in a temporary folder."""

    def namespace(self, folder):
        ns = {"os": os, "time": __import__("time"), "threading": threading, "_transcript": [], "_transcript_saved": 0,
              "_transcript_claimed": 0, "_transcript_unsaved_chars": 0, "_transcript_last_ts": 0.0,
              "_transcript_lock": threading.Lock(), "_VOICE_ANALYSIS_TRANSCRIPT": False, "_journal": None,
              "MEMORY_MAX_UNSAVED_CHARS": 60000, "MEMORY_CONTEXT_UTTERANCES": 4, "MEMORY_CONTEXT_CHARS": 600,
              "DATA_DIR": folder}
        for name in ("_transcript_add", "_mark_transcript_saved", "_recover_unsaved_conversation"):
            load_function(name, ns)
        return ns

    def test_a_run_that_was_cut_off_is_recovered_and_saved_by_the_next(self):
        with tempfile.TemporaryDirectory() as folder:
            first = self.namespace(folder)
            with patch("builtins.print"):
                self.assertEqual(first["_recover_unsaved_conversation"](), 0)
            first["_transcript_add"]("user", "My sister Ann")
            first["_transcript_add"]("user", " visits on Sunday.")
            first["_transcript_add"]("gemini", "How nice!")
            first["_journal"].flush()
            # The plug is pulled: no stop path runs. The next start:
            second = self.namespace(folder)
            with patch("builtins.print") as printed:
                self.assertEqual(second["_recover_unsaved_conversation"](), 2)
            self.assertEqual(second["_transcript"], [["user", "My sister Ann visits on Sunday."], ["gemini", "How nice!"]])
            self.assertEqual(second["_transcript_unsaved_chars"], len("My sister Ann visits on Sunday.How nice!"))
            self.assertIn("Recovered 2 utterances (1 from the person)", printed.call_args.args[0])
            second["_transcript_add"]("user", "And Bob on Monday.")
            second["_mark_transcript_saved"](2)        # the saver stored the recovered part
            second["_journal"].flush()
            self.assertEqual(journal.load(os.path.join(folder, journal.FILE_NAME)), [["user", "And Bob on Monday."]])
            second["_mark_transcript_saved"](len(second["_transcript"]))
            second["_journal"].flush()
            # A clean save leaves nothing to recover.
            third = self.namespace(folder)
            with patch("builtins.print"):
                self.assertEqual(third["_recover_unsaved_conversation"](), 0)
            third["_journal"].flush()                  # its writer is done before the folder goes

    def test_off_switch_and_startup_order(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"BAYMAX_MEMORY_JOURNAL": "0"}):
            ns = self.namespace(folder)
            self.assertEqual(ns["_recover_unsaved_conversation"](), 0)
            ns["_transcript_add"]("user", "hello")
            self.assertIsNone(ns["_journal"])
            self.assertEqual(os.listdir(folder), [])
        source = (ROOT / "realtime_gemini_10.py").read_text(encoding="utf-8")
        recover = source.index("_recover_unsaved_conversation()  # before the saver starts")
        self.assertLess(recover, source.index('name="memory-saver"'))     # the saver stores what was recovered
        self.assertIn("_journal.flush(2.0)", source)                      # the stop path empties it


if __name__ == "__main__":
    unittest.main()
