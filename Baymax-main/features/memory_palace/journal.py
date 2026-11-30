"""The conversation not yet saved as memories, kept on disk so a power cut can't lose it.

Memories are saved while Ember runs (every 20 user turns, 8,000 characters, or 3 quiet
minutes) and at a clean stop. Until a save, the conversation lived only in RAM: pulling
the plug lost up to 20 turns, and all of it while summaries were failing (no internet).

Each transcript fragment is now also appended here, and the file is rewritten to what
is still unsaved after every save. At the next start whatever is left is put back as
unsaved conversation, and the memory saver summarises it like any other.

- File: `unsaved_conversation.jsonl` in BAYMAX_DATA_DIR (or beside the code), one JSON
  line per fragment: {"s": speaker, "t": text, "u": true if it starts a new utterance}.
  Mode 0600. It holds the same words as the run's transcript file, only sooner.
- Writes happen on a background thread, never on the audio or event loop: fragments are
  queued, written together and fsync'ed at most every SYNC_EVERY_S, so a power cut loses
  about that much.
- A torn last line (power lost mid-write) is skipped.
- BAYMAX_MEMORY_JOURNAL=0 turns it off. Nothing is sent anywhere.
Tests: tests/test_memory_journal.py.
"""
import json
import os
import queue
import threading
import time

FILE_NAME = "unsaved_conversation.jsonl"
SYNC_EVERY_S = 1.0     # at most one fsync a second; a power cut loses about this much
MAX_BYTES = 400_000    # more than the runtime ever leaves unsaved (MEMORY_MAX_UNSAVED_CHARS)


def enabled():
    return os.getenv("BAYMAX_MEMORY_JOURNAL", "1") != "0"


def load(path):
    """The utterances a previous run left unsaved: [[speaker, text], ...]. Unreadable
    lines (a write cut off by the power) are skipped."""
    utterances = []
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    record = json.loads(line)
                    speaker, text = record["s"], record["t"]
                except (ValueError, KeyError, TypeError):
                    continue
                if not isinstance(speaker, str) or not isinstance(text, str) or not text:
                    continue
                if utterances and not record.get("u") and utterances[-1][0] == speaker:
                    utterances[-1][1] += text
                else:
                    utterances.append([speaker, text])
    except OSError:
        return []
    return utterances


class Journal:
    """Appends fragments and rewrites the file after a save, on its own thread."""

    def __init__(self, path, sync_every=SYNC_EVERY_S, start=True):
        self.path = str(path)
        self.sync_every = sync_every
        self.queue = queue.Queue()
        self.failed = False
        self.thread = None
        if start:
            self.thread = threading.Thread(target=self._run, name="memory-journal", daemon=True)
            self.thread.start()

    def add(self, speaker, text, new_utterance):
        """One transcript fragment. Never blocks: the writer thread does the disk work."""
        if not self.failed:
            self.queue.put(("add", {"s": speaker, "t": text, "u": bool(new_utterance)}))

    def rewrite(self, utterances):
        """After a save (or when old text was dropped): the file becomes exactly the
        utterances still unsaved. Fragments queued before this call are discarded."""
        if not self.failed:
            self.queue.put(("rewrite", [[speaker, text] for speaker, text in utterances]))

    def flush(self, timeout=2.0):
        """Wait until everything queued so far is on disk (stop path, tests)."""
        done = threading.Event()
        self.queue.put(("flush", done))
        if self.thread is None:
            self._drain()
        return done.wait(timeout)

    # ── writer thread ──
    def _run(self):
        while True:
            self._drain(block=True)
            time.sleep(self.sync_every)

    def _drain(self, block=False):
        try:
            items = [self.queue.get() if block else self.queue.get_nowait()]
        except queue.Empty:
            return
        while True:
            try:
                items.append(self.queue.get_nowait())
            except queue.Empty:
                break
        try:
            self._write(items)
        except OSError as error:
            if not self.failed:
                self.failed = True
                print(f"[MEMORY] Could not write the unsaved-conversation journal ({error}); "
                      "a power cut can lose the conversation since the last save.", flush=True)
        for kind, value in items:
            if kind == "flush":
                value.set()

    def _write(self, items):
        # Everything before the last rewrite is superseded by it.
        last = max((i for i, (kind, _) in enumerate(items) if kind == "rewrite"), default=None)
        if last is not None:
            temporary = self.path + ".new"
            with open(temporary, "w", encoding="utf-8", opener=_private) as handle:
                for speaker, text in items[last][1]:
                    handle.write(json.dumps({"s": speaker, "t": text, "u": True}, ensure_ascii=False) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
            items = items[last + 1:]
        fragments = [value for kind, value in items if kind == "add"]
        if not fragments:
            return
        try:
            if os.path.getsize(self.path) > MAX_BYTES:
                return          # saves keep failing and the runtime is dropping old text: wait for its rewrite
        except OSError:
            pass
        with open(self.path, "a", encoding="utf-8", opener=_private) as handle:
            for record in fragments:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())


def _private(path, flags):
    return os.open(path, flags, 0o600)
