import tempfile
import unittest
from pathlib import Path

from support import Intake


class IntakeTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.engine = Intake(Path(self.folder.name) / "test.sqlite")
        self.seq = 0

    def tearDown(self):
        self.folder.cleanup()

    def send(self, text, sender="test-user", images=None):
        self.seq += 1
        return self.engine.process(sender, str(self.seq), text, images or [])

    def test_v9_collects_only_missing_fields(self):
        reply = self.send("首次V9礼包，游戏id：1001000001")
        self.assertIn("V9截图", reply)
        self.assertNotIn("游戏id", reply)
        reply = self.send("", images=[{"url": "https://example.invalid/image.png"}])
        self.assertIn("人工核实", reply)
        self.assertNotIn("发了", reply)
        self.assertIsNone(self.send("谢谢"))
        self.assertEqual(len(self.engine.cases()[0]["messages"]), 2)

    def test_no_duplicate_reply_on_repeated_question(self):
        self.assertTrue(self.send("V9礼包怎么领取"))
        self.assertIsNone(self.send("V9礼包怎么领取"))

    def test_duplicate_event_is_not_processed_twice(self):
        first = self.engine.process("user", "same-id", "V9礼包", [])
        self.assertTrue(first)
        self.assertIsNone(self.engine.process("user", "same-id", "V9礼包", []))

    def test_players_are_isolated(self):
        self.send("V9礼包，id：1001000001", sender="one")
        reply = self.send("V9礼包", sender="two")
        self.assertIn("游戏id", reply)
        self.assertEqual(len(self.engine.cases()), 2)

    def test_soul_policy_boundary_and_no_approval(self):
        reply = self.send("想换魂石，游戏id1001000001，区服1001，200个夜枭换100个剑姬和100个绯")
        for text in ("888", "充值券", "超过200", "剑姬", "绯", "夜枭", "在线", "充值档位截图"):
            self.assertIn(text, reply)
        self.assertNotIn("置换成功", reply)
        self.assertNotIn("游戏id发我", reply)

    def test_compensation_policy_and_partial_materials(self):
        reply = self.send("旧账号清理补偿，原角色id：1001000001，原区服1001")
        self.assertIn("长期有效", reply)
        self.assertIn("一笔", reply)
        self.assertIn("新角色", reply)
        self.assertNotIn("原角色id发我", reply)

    def test_unsupported_exchange(self):
        self.assertEqual(self.send("S自选神器换圣辉召唤师精魄"), "不支持这种置换。")

    def test_identity_is_honest(self):
        self.assertIn("自动客服", self.send("你是不是AI"))

    def test_thanks_with_new_question_is_not_ignored(self):
        self.assertIn("首次达到V9", self.send("谢谢，V9礼包怎么领取"))

    def test_conflicting_role_pauses_case(self):
        self.send("V9礼包，id：1001000001")
        self.assertIn("不一致", self.send("id：1001000002"))
        self.assertEqual(self.engine.cases()[0]["status"], "paused")
        self.assertIsNone(self.send("V9礼包"))

    def test_send_failure_is_held_without_retry(self):
        self.send("V9礼包")
        self.engine.delivery("test-user", "1", False)
        self.assertIsNone(self.send("V9礼包"))
        self.assertEqual(self.engine.cases()[0]["status"], "send_failed")

    def test_queue_survives_restart(self):
        self.send("V9礼包，id：1001000001")
        fresh = Intake(self.engine.path)
        self.assertIn("V9礼包", fresh.cases()[0]["messages"][0]["text"])
        reply = fresh.process("test-user", "next", "", [{"url": "https://example.invalid/a.png"}])
        self.assertIn("人工核实", reply)

    def test_multi_topic_not_auto_approved(self):
        self.assertIn("多个申请", self.send("V9礼包和魂石置换都要"))

    def test_labelled_id_from_prior_message_is_retained(self):
        self.send("游戏id：1001000001，区服1001")
        reply = self.send("V9礼包")
        self.assertNotIn("游戏id", reply)

    def test_marking_done_does_not_send_anything(self):
        self.send("V9礼包")
        case_id = self.engine.cases()[0]["id"]
        self.engine.mark(case_id, "done")
        self.assertEqual(self.engine.cases(), [])


if __name__ == "__main__":
    unittest.main()
