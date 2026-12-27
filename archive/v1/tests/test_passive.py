"""Offline-only checks of the passive correction contract."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from adapters.consolidation import consolidate_idle, Merge, MergePlan
from adapters.hook_runner import handle_antigravity_pre_invocation
from core.engine import DriftGuardEngine
from core.memory import entries
from core.prompts import build_judge_user_prompt
from core.schemas import RealtimeVerdict
from core.store import SessionStore

DATA = Path(__file__).resolve().parents[1] / "benchmark/v2"


def apply(eng, kind="core_progress", user="继续", **kwargs):
    return eng.apply_verdict(len(eng.history)+1, user, "答复",
        RealtimeVerdict(turn_type=kind, **kwargs).normalize()).intervention.level


class PassiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = SessionStore(Path(temp.name)/"sessions")
        self.eng = DriftGuardEngine(None, {"core_purpose": "核算报名成本"})

    def test_policy_sequences(self):
        expected = {"s01":[2,3], "s03":[2,3], "s05":[2,3,8,9], "s07":[2],
                    "s09":[2,6], "s12":[2,3]}
        for row in json.loads((DATA/"events.json").read_text()):
            if row["id"] not in expected:
                continue
            eng = DriftGuardEngine(None, {"core_purpose": "报名"})
            active = []
            for e in row["events"]:
                if e not in ("D","Q","C","P"):
                    continue
                level = apply(eng, {"C":"core_progress","P":"planned_side"}.get(e,"drift_or_spin"),
                              evidence="报名表被票根取代" if e=="D" else "", branch=str(len(eng.history)))
                if level != "L0":
                    active.append(len(eng.history))
                    self.assertIn("报名表", eng.intervention.instruction+eng.intervention.message)
                    self.assertIn(level, ("L1","L2"))
            self.assertEqual(active,expected[row["id"]],row["id"])

    def test_silence_and_independent_conflict(self):
        for _ in range(7):
            self.assertEqual(apply(self.eng,"drift_or_spin"),"L0")
        self.assertEqual(apply(self.eng,"planned_side",conflict=True,evidence="42人只有40席"),"L3")
        draft = DriftGuardEngine(None)
        for _ in range(3):
            self.assertEqual(apply(draft, updates=[dict(kind="goal_draft",topic="",value="初步讨论")]),"L0")

    def test_draft_does_not_trigger_anchor(self):
        self.eng.apply_user_decision(0,"confirm_pivot",new_core_purpose="换方向")
        self.store.save("s",self.eng)
        self.assertEqual(handle_antigravity_pre_invocation({"conversationId":"s"}, self.store),{})

    def test_context_keeps_midpoint(self):
        texts=[]
        for c in json.loads((DATA/"dialogues.json").read_text()):
            if c["id"] in ("d09","d15"):
                t=c["turns"][-1]
                data=json.loads(build_judge_user_prompt(self.eng.ledger,c["turns"][:-1],4,t["user"],t["assistant"]))
                self.assertEqual(data["assistant"],t["assistant"])
                texts.append(data["assistant"])
        self.assertEqual(len(texts),2)
        self.assertNotEqual(*texts)
        self.assertEqual(texts[0][:300]+texts[0][-300:],texts[1][:300]+texts[1][-300:])

    @patch.dict("os.environ", DRIFT_GUARD_CONTEXT_CHARS="900")
    def test_history_yields_first(self):
        prompt=build_judge_user_prompt(self.eng.ledger,[dict(turn=1,user="a",assistant="b"*1000)],2,"问","文"*650)
        self.assertEqual(json.loads(prompt)["assistant"],"文"*650)
        self.assertTrue(json.loads(prompt)["history_clipped"])
        with self.assertRaises(ValueError):
            build_judge_user_prompt(self.eng.ledger,[],2,"问"*1000,"答")

    def test_guarded_change_and_rollback(self):
        d=dict(kind="decision",topic="渠道",value="电话")
        apply(self.eng,user="电话",updates=[d])
        key=next(iter(entries(self.eng.ledger)))
        edit=dict(d,op="SUPERSEDE",target_id=key,value="短信",evidence="改短信")
        apply(self.eng,user="讨论短信",updates=[edit])
        apply(self.eng,user="改短信",updates=[edit,edit])
        apply(self.eng,user="嗯",updates=[dict(d,value="短信")])
        self.assertEqual(self.eng.ledger.decisions["渠道"],"电话")
        apply(self.eng,user="改短信",updates=[edit])
        self.store.save("s",self.eng)
        eng=self.store.load("s",strict=True)
        self.assertEqual(eng.memory_log[-1]["before"]["value"],"电话")
        self.assertEqual(eng.ledger.decisions["渠道"],"短信")
        apply(eng,user="取消",updates=[dict(edit,op="INVALIDATE",target_id=next(iter(entries(eng.ledger))),
                                             value="",evidence="取消")])
        self.assertFalse(eng.ledger.decisions)

    def maintain(self, mode):
        for i in range(10):
            apply(self.eng,updates=[dict(kind="secondary",topic="用户偏好",value=f"备选{i}")])
        self.store.save("s",self.eng)
        keys=list(entries(self.eng.ledger))
        def infer(**kwargs):
            if mode=="stale":
                with self.store.lock("s"):
                    newer=self.store.load("s")
                    newer.apply_user_decision(10,"confirm_pivot",new_core_purpose="用户新决定")
                    self.store.save("s",newer)
            if mode=="failed":
                raise TimeoutError()
            return Mock(parsed=MergePlan(merges=[Merge(keep=keys[0],archive=keys[1])]))
        with patch("core.store.make_default_judge_client") as mock:
            mock.return_value.generate_structured.side_effect=infer
            consolidate_idle(self.store,"s")
            consolidate_idle(self.store,"s")
            mock.return_value.generate_structured.assert_called_once()
        self.assertEqual(self.store.read_hook_state("s")["maintenance"]["status"],mode)
        final=self.store.load("s")
        self.assertEqual(len(final.ledger.goal.secondary),9 if mode=="complete" else 10)
        if mode=="stale":
            self.assertEqual(final.ledger.goal.core_purpose,"用户新决定")

    def test_merge(self):
        self.maintain("complete")

    def test_merge_after_decision(self):
        self.maintain("stale")

    def test_merge_timeout(self):
        self.maintain("failed")
