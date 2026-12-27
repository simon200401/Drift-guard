"""Integrity checks on the offline publication. No new model requests."""

import socket
import subprocess
import unittest
from unittest.mock import patch

import replay
import sync_preview


class PublishedExamples(unittest.TestCase):
    def test_whole_archive_offline(self):
        with (
            patch.object(socket, "socket", side_effect=AssertionError("network")),
            patch.object(
                subprocess, "Popen", side_effect=AssertionError("external process")
            ),
        ):
            totals = replay.verify()
            sync_preview.sync()
        self.assertEqual(
            totals, dict(cases=31, turns=149, prefixes=101, recordings=204)
        )

    def test_previous_question_matters(self):
        lines = replay.read("paired", "conversations.json")
        bank = replay.read("paired", "readings.json")
        preview = lines["order_try"]["lines"]
        choice = lines["order_pick"]["lines"]
        self.assertEqual(preview[1], choice[1])
        self.assertNotEqual(preview[0][1], choice[0][1])
        self.assertEqual(replay.run(preview, bank, "baseline")[1]["action"], "ready")
        # Regression fixture: the earlier false alarm is documented, not
        # prescribed as the desired behavior.
        self.assertEqual(
            [v["action"] for v in replay.run(choice, bank, "baseline")],
            ["ready", "duplicate"],
        )

    def test_no_borrowing_later_context(self):
        lines = replay.read("depth", "conversations.json")
        bank = replay.read("depth", "readings.json")
        a = lines["glass_batch"]["lines"]
        b = lines["glass_use"]["lines"]
        self.assertEqual(a[:7], b[:7])
        for mode in replay.LANES:
            first = replay.run(a[:7], bank, mode)
            self.assertEqual(first, replay.run(a, bank, mode)[:7])
            self.assertEqual(first, replay.run(b, bank, mode)[:7])

    def test_different_words_cannot_reuse_a_recording(self):
        changed = replay.read("paired", "conversations.json")["order_try"]["lines"]
        changed[-1][0] = "This is a different reply."
        for mode in replay.LANES:
            with self.assertRaisesRegex(ValueError, "No recording"):
                replay.run(changed, replay.read("paired", "readings.json"), mode)


if __name__ == "__main__":
    unittest.main()
