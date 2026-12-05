"""标准学习签收与补考安排的回归测试。

每个用例使用独立的 SQLite 文件：先设置 WORKBENCH_DB 再导入 app，
避免与开发库或其它用例串数据。
"""
from __future__ import annotations

import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

_TMP = tempfile.TemporaryDirectory()
os.environ["WORKBENCH_DB"] = str(Path(_TMP.name) / "test.sqlite3")
os.environ.setdefault("WORKBENCH_TODAY", "2026-12-05")

from app.services import training_flow as flow  # noqa: E402


class TrainingFlowCase(unittest.TestCase):
    def setUp(self) -> None:
        # 每个用例前重建一份种子库，保证断言相互独立。
        db_path = Path(os.environ["WORKBENCH_DB"])
        db_path.unlink(missing_ok=True)
        import app.store as store_module

        store_module.store = store_module.Store()
        flow.store = store_module.store

    # ── 勘误与逐人送达 ──────────────────────────────────────────

    def test_errata_publish_delivers_each_affected_learner(self) -> None:
        result = flow.publish_errata(1)
        self.assertTrue(result["ok"])
        issued = {item["学习者"] for item in result["issued"]}
        self.assertEqual(issued, {"乙", "丁"})
        self.assertIn("甲", {item["学习者"] for item in result["skipped"]})
        self.assertIn("丙", {item["学习者"] for item in result["skipped"]})
        # 每人一条逐人送达记录
        deliveries = flow.delivery_records(errata="CW-2026-01")["items"]
        acked = {row["签收单号"] for row in deliveries}
        self.assertIn("ACK-2026-1203-B", acked)
        self.assertIn("ACK-2026-1203-D", acked)

    def test_errata_publish_is_idempotent(self) -> None:
        flow.publish_errata(1)
        first = flow.delivery_records(errata="CW-2026-01")["total"]
        flow.publish_errata(1)
        second = flow.delivery_records(errata="CW-2026-01")["total"]
        self.assertEqual(first, second)

    def test_makeup_candidates_only_affected_without_proof(self) -> None:
        candidates = flow.makeup_candidates(1)
        self.assertEqual({row["学习者"] for row in candidates["items"]}, {"乙", "丁"})
        excluded = {row["学习者"] for row in candidates["excluded"]}
        self.assertIn("甲", excluded)

    # ── 学习签收幂等 ────────────────────────────────────────────

    def test_partial_clause_submission_keeps_obligation(self) -> None:
        result = flow.submit_ack(2, clauses="5.2")
        self.assertFalse(result["applied"])
        self.assertEqual(result["missing"], ["6.3"])
        self.assertEqual(result["obligation"]["status"], "待学习")

    def test_ack_submission_credits_once(self) -> None:
        first = flow.submit_ack(2, clauses="5.2；6.3")
        self.assertTrue(first["applied"])
        self.assertEqual(first["抵用次数"], 1)
        second = flow.submit_ack(2, clauses="5.2；6.3")
        self.assertTrue(second["duplicate"])
        self.assertFalse(second["applied"])
        self.assertEqual(second["ack"]["抵用次数"], 1)

    def test_old_version_ack_does_not_erase_new_obligation(self) -> None:
        # 乙的 V1.0 签收已确认；重复提交不会抵用新版本义务。
        old = flow.submit_ack(1)
        self.assertTrue(old["duplicate"])
        page = flow.registration_page("乙")
        self.assertEqual(page["summary"]["未完成学习义务"], 1)
        self.assertEqual(page["obligations"][0]["status"], "待学习")

    def test_partial_then_full_submission(self) -> None:
        partial = flow.submit_ack(2, clauses="5.2")
        self.assertFalse(partial["applied"])
        self.assertEqual(partial["obligation"]["status"], "待学习")
        full = flow.submit_ack(2, clauses="5.2；6.3")
        self.assertTrue(full["applied"])
        self.assertEqual(full["obligation"]["status"], "已确认")

    def test_incremental_clause_submissions_credit_once(self) -> None:
        first = flow.submit_ack(2, clauses="5.2")
        self.assertFalse(first["applied"])
        second = flow.submit_ack(2, clauses="6.3")
        self.assertTrue(second["applied"])
        self.assertEqual(second["ack"]["抵用次数"], 1)
        third = flow.submit_ack(2, clauses="5.2；6.3")
        self.assertTrue(third["duplicate"])
        self.assertFalse(third["applied"])
        self.assertEqual(third["ack"]["抵用次数"], 1)

    def test_paper_ack_only_adds_delivery(self) -> None:
        result = flow.submit_paper_ack(1, signed_on="2026-12-05")
        self.assertTrue(result["ok"])
        self.assertEqual(result["credited"], 0)
        self.assertEqual(result["delivery"]["送达渠道"], "馆外纸质")
        holds = flow.registration_page("乙")["holds"]
        self.assertEqual(len(holds), 1)
        self.assertEqual(holds[0]["场次编号"], "S-01")

    # ── 补考安排与考位 ─────────────────────────────────────────

    def test_default_arrangement_keeps_original_session(self) -> None:
        result = flow.arrange_makeup(1)
        self.assertTrue(result["ok"])
        self.assertEqual(result["holds"], ["S-01"])
        self.assertEqual(result["request"]["已选场次"], "")
        self.assertEqual(result["request"]["安排场次"], "S-01")

    def test_transfer_to_second_session_releases_original(self) -> None:
        result = flow.arrange_makeup(1, chosen_session="S-02")
        self.assertTrue(result["ok"])
        self.assertEqual(result["holds"], ["S-02"])
        self.assertEqual(result["release"]["released"]["status"], "已释放")
        promoted = result["release"]["promoted"]
        self.assertEqual(promoted["学习者"], "丙")
        self.assertEqual(promoted["status"], "已占位")
        self.assertIn("等座转正", result["release"]["notice"]["通知类型"])

    def test_learner_never_holds_two_sessions(self) -> None:
        flow.arrange_makeup(1, chosen_session="S-02")
        holds = [row for row in flow.booking_overview(learner="乙")["items"]
                 if row.get("是否占位")]
        self.assertEqual(len(holds), 1)
        self.assertEqual(holds[0]["场次编号"], "S-02")

    def test_duplicate_booking_does_not_double_count(self) -> None:
        # 乙 已在 S-01 占位：再约 S-02 应被拒绝，回约 S-01 只返回已有占位。
        conflict = flow.submit_booking("乙", "S-02")
        self.assertFalse(conflict["ok"])
        self.assertEqual(conflict["status"], "占位冲突")
        same = flow.submit_booking("乙", "S-01")
        self.assertTrue(same["duplicate"])
        holds = [row for row in flow.booking_overview(learner="乙")["items"]
                 if row.get("是否占位")]
        self.assertEqual(len(holds), 1)

    def test_release_notifies_waitlisted_learner(self) -> None:
        result = flow.release_booking(1, reason="原名额释放")
        self.assertTrue(result["ok"])
        self.assertEqual(result["promoted"]["学习者"], "丙")
        self.assertEqual(result["promotion_notice"]["接收人"], "丙")
        session = next(row for row in flow.session_overview() if row["场次编号"] == "S-01")
        self.assertEqual(session["剩余"], 0)
        self.assertEqual(session["等座人数"], 0)

    def test_waitlist_is_idempotent(self) -> None:
        first = flow.waitlist_request("丙", "S-01")
        self.assertTrue(first["ok"])
        second = flow.waitlist_request("丙", "S-01")
        self.assertTrue(second["duplicate"])
        self.assertEqual(second["booking"]["排队序号"], first["booking"]["排队序号"])

    # ── 两名学员的报名页 ───────────────────────────────────────

    def test_registration_pages_reflect_single_release(self) -> None:
        flow.release_booking(1, reason="乙释放原场")
        yi = flow.registration_page("乙")
        bing = flow.registration_page("丙")
        self.assertEqual(yi["summary"]["占位场次数"], 0)
        self.assertEqual(yi["original_short_session"]["can_claim"], False)
        self.assertEqual(bing["summary"]["占位场次数"], 1)
        self.assertEqual(bing["original_short_session"]["can_claim"], True)
        self.assertEqual([row["场次编号"] for row in bing["this_week_testable"]], ["S-01"])

    def test_registration_week_scope_excludes_next_week(self) -> None:
        page = flow.registration_page("乙")
        self.assertEqual(page["summary"]["本周实际可考场次"], ["S-01"])
        self.assertNotIn("S-02", page["summary"]["本周实际可考场次"])

    # ── 真实补考内容与旧凭证 ───────────────────────────────────

    def test_retest_content_follows_acknowledgment(self) -> None:
        content = flow.retest_content("乙")
        self.assertTrue(content["需要补考"])
        self.assertEqual(content["考核内容"], "5.2；6.3")
        self.assertEqual(len(content["实践依据"]), 2)
        flow.submit_ack(2, clauses="5.2；6.3")
        after = flow.retest_content("乙")
        self.assertFalse(after["需要补考"])
        self.assertEqual(after["判定"], "无需补考")

    def test_old_credentials_query_by_original_group(self) -> None:
        rows = flow.credentials(group="馆外班")["items"]
        self.assertEqual({row["学习者"] for row in rows}, {"乙", "丁"})
        self.assertTrue(all(row["班组"] == "馆外班" for row in rows))

    def test_training_schedule_only_for_unproven(self) -> None:
        result = flow.schedule_makeup_training(1)
        self.assertEqual({row["学习者"] for row in result["created"]}, {"乙", "丁"})
        again = flow.schedule_makeup_training(1)
        self.assertEqual(again["created"], [])


if __name__ == "__main__":
    unittest.main()
