"""Fault boundaries for the resident ACP transport. No network or child process."""

from queue import Queue
import unittest
from unittest.mock import Mock, patch

from core.acp import (
    ACPDisconnected,
    ACPInterruptedReply,
    ACPInvalidMessage,
    ACPJudge,
    ACPRemoteError,
    ACPUnexpectedRequest,
    Connection,
)
from core.llm_client import LLMConfig
from core.v2.schemas import Verdict


class TransportFaults(unittest.TestCase):
    def connection(self, *lines):
        conn = Connection.__new__(Connection)
        conn.sequence = 0
        conn.proc = Mock()
        conn.proc.stdout = list(lines)
        conn._send = Mock()
        conn.inbox = Queue()
        conn._read()
        return conn

    def test_distinguish_failures_without_logging_raw_errors(self):
        for lines, kind in [
            ([], ACPDisconnected),
            (["raw sensitive data"], ACPInvalidMessage),
            (['{"id":1}'], ACPInvalidMessage),
            (['{"id":1,"method":"session/request_permission"}'], ACPUnexpectedRequest),
            (['{"id":2,"result":{}}'], ACPInvalidMessage),
            (['{"id":1,"error":{"message":"sensitive"}}'], ACPRemoteError),
            (['{"id":1,"result":{"stopReason":"cancelled"}}'], ACPInterruptedReply),
        ]:
            with self.subTest(kind=kind):
                conn = self.connection(*lines)
                with self.assertRaises(kind) as caught:
                    conn.prompt("new", "sensitive")
                self.assertEqual(
                    sum(
                        call.kwargs.get("method") == "session/prompt"
                        for call in conn._send.call_args_list
                    ),
                    1,
                )
                self.assertNotIn("sensitive", str(caught.exception))

    def test_cancelled_during_recovery_no_start(self):
        client = ACPJudge(LLMConfig(), cancelled=lambda: True)
        client.stage = "acp_prompt"
        with patch("core.acp.Connection") as fresh:
            client.prepare_next(recover=True)
            fresh.assert_not_called()
        self.assertIsNone(client.ready_sid)

    def test_recovery_init_failure_is_one_presend_attempt(self):
        client = ACPJudge(LLMConfig())
        client.compatible_cli = False
        client.stage = "acp_prompt"
        with patch.object(client, "_session", side_effect=OSError) as create:
            client.prepare_next(recover=True)
            client.prepare_next(recover=True)
            self.assertEqual(create.call_count, 1)
            with self.assertRaises(OSError):
                client.generate_structured([dict(role="user", content="next")], Verdict)
            self.assertEqual(create.call_count, 2)
            client.prepare_next(recover=True)
            self.assertEqual(create.call_count, 2)
