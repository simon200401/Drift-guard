import datetime
import unittest

from eval.cli_timing import summarize


class PhaseTiming(unittest.TestCase):
    def test_phases_and_no_private_log_data(self):
        log = """I1219 23:59:58.100000 1 printmode.go:1] Print mode: not authenticated, trying silent auth
I1219 23:59:59.100000 1 runner.go:1] token refreshed, new expiry=PRIVATE
W1219 23:59:59.200000 1 runner.go:1] Failed to save refreshed token: PRIVATE
I1220 00:00:00.500000 1 printmode.go:2] Print mode: silent auth succeeded
I1220 00:00:01.000000 1 session.go:3] Print mode: conversation=PRIVATE, sending message"""
        start = datetime.datetime(2026, 12, 19, 23, 59, 58).timestamp()
        result = summarize(log, start, 6.2, 6.5, 3.1)
        self.assertEqual(result["silent_auth_s"], 2.4)
        self.assertTrue(result["refresh_logged"] and result["refresh_save_error_logged"])
        self.assertEqual(result["before_send_s"], 3)
        self.assertEqual(result["ready_to_send_s"], 0.5)
        self.assertEqual(result["send_to_output_s"], 3.2)
        self.assertEqual(result["after_output_s"], 0.3)
        self.assertEqual(result["gap_s"], 3.4)
        self.assertNotIn("PRIVATE", str(result))

    def test_no_auth_is_not_an_assumed_duration(self):
        start = datetime.datetime(2026, 12, 19).timestamp()
        line = "I1219 00:00:01.000000 1 session.go:3] Print mode: conversation=x, sending message"
        self.assertNotIn("silent_auth_s", summarize(line, start, 3, 4, 2))
        for invalid in ["", line.replace("00:00:01", "00:00:05")]:
            with self.assertRaises(ValueError):
                summarize(invalid, start, 3, 4, 2)
