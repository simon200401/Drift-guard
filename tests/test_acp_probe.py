"""Offline tests only. No CLI or model required."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from eval.acp_probe import CONFIG, MODEL, Client


def config(**values):
    return {"configOptions": [{"id": k, "currentValue": v} for k, v in values.items()]}


class TestACPProbe(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.client = Client.__new__(Client)
        self.client.directory = Path(tmp.name)
        self.client.seen = set()
        self.client.call = Mock()
        self.session = dict(sessionId="a", models={"availableModels": [{"modelId": MODEL}]},
                            **config(**CONFIG))

    def test_reused_session_rejected_even_in_fresh_directory(self):
        self.client.call.return_value = self.session
        self.assertEqual(self.client.new_session(), "a")
        with self.assertRaisesRegex(RuntimeError, "fresh session"):
            self.client.new_session()
        first, second = self.client.call.call_args_list
        self.assertNotEqual(first.args[1]["cwd"], second.args[1]["cwd"])

    def test_model_downgrade_rejected(self):
        low = config(model=CONFIG["model"], thought_level="low")
        self.client.call.side_effect = [{**self.session, **low}, low]
        with self.assertRaisesRegex(RuntimeError, "configuration"):
            self.client.new_session()
        self.client.call.assert_called_with("session/set_config_option",
                                           dict(sessionId="a", configId="thought_level", value="medium"))

    def stream(self, *updates):
        def reply(method, params, notice):
            for sid, kind, text in updates:
                notice(dict(sessionId=sid, update=dict(sessionUpdate=kind, content=dict(text=text))))
            return dict(stopReason="end_turn")
        self.client.call.side_effect = reply
        return self.client.prompt("a", "synthetic")

    def test_only_final_answer(self):
        self.assertEqual(self.stream(("a", "agent_thought_chunk", "ignored"),
                                     ("a", "agent_message_chunk", "{"),
                                     ("a", "agent_message_chunk", "}")), "{}")

    def test_unexpected_events_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "session ID"):
            self.stream(("b", "agent_message_chunk", "wrong"))
        with self.assertRaisesRegex(RuntimeError, "tool call"):
            self.stream(("a", "tool_call", ""))
