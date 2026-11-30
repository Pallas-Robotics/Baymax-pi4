# Memory Palace integration namespace

Reserved alongside person recognition and toolkits for the Memory Palace work
in [PR #13](https://github.com/JoeKojima/Baymax/pull/13). This toolkit PR provides
the package structure only. Person-linked memory, its graph design and the v10
memory debugging bridge belong to #13.

This namespace has no workers, external requests, persistence or enablement switch.

## Nothing lost to a power cut: the unsaved-conversation journal

Memories are saved while Ember runs (every 20 user turns, 8,000 characters or 3 quiet
minutes) and at a clean stop. Until a save, that conversation was only in RAM: pulling
the plug lost up to 20 turns, and all of it while summaries were failing (no internet).

`journal.py` keeps it on disk as well:

- Input: every transcript fragment the runtime records (`_transcript_add`).
- Output: `unsaved_conversation.jsonl` in `BAYMAX_DATA_DIR` (or beside the code), mode
  0600, one JSON line per fragment. After each save the file is rewritten to what is
  still unsaved, so normally it is empty or a few lines.
- At the next start, whatever is left is put back as unsaved conversation
  (`[MEMORY] Recovered N utterances ...`) and the memory saver stores it within seconds.
- Writes run on their own thread, fsync'ed at most once a second, never on the audio
  or event loop. A power cut loses about a second; a line cut off mid-write is skipped.
- Data: the same words as the run's transcript file, only sooner. Nothing is sent
  anywhere; the summary still goes to Gemini Flash as before.
- Off: `BAYMAX_MEMORY_JOURNAL=0`.
- Tests: `tests/test_memory_journal.py`. On the robot: talk, `kill -9` Ember (or pull
  the plug), start it again and look for the `Recovered` line and the saved memories.
