"""标准勘误、学习签收、补考与考位相关模块的服务注册。

多数模块沿用基类的查询/登记/动作骨架；关键状态流转（签收、补考、考位）由
`training_flow` 在跨模块事务里完成，避免出现“列表改了状态、别处数据没跟上”。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import training_flow


class StandardVersionService(BaseModuleService):
    MODULE = "standard_version"
    ENTITY = "版本快照"
    LIST_FIELDS = ["快照编号", "标准编号", "标准名称", "版本", "签发日期",
                   "发布机构", "条款清单", "勘误编号", "适用范围", "备注说明"]
    REQUIRED_FIELDS = ["快照编号", "标准编号", "版本"]
    STATUS_ORDER = ["已签发", "已撤回"]
    ACTION_RULES = {"登记版本": "已签发", "撤回版本": "已撤回"}
    NEGATIVE_ACTIONS = []


class StandardErrataService(BaseModuleService):
    MODULE = "standard_errata"
    ENTITY = "标准勘误"
    LIST_FIELDS = ["勘误编号", "标准编号", "标准名称", "原版本", "新版本",
                   "受影响工艺", "受影响条款", "发布日期", "发布人", "备注说明"]
    REQUIRED_FIELDS = ["勘误编号", "标准编号", "新版本"]
    STATUS_ORDER = ["待发布", "已发布"]
    ACTION_RULES = {"登记勘误": "待发布", "发布勘误": "已发布"}
    NEGATIVE_ACTIONS = []

    def perform(self, entry_id, action, values=None, remark=None):
        if action == "发布勘误":
            result = training_flow.publish_errata(entry_id)
            entry = self.get_entry(entry_id)
            return {"ok": result["ok"], "message": result["message"], "entry": entry,
                    "result": result}
        return super().perform(entry_id, action, values, remark)


class StandardAckService(BaseModuleService):
    MODULE = "standard_ack"
    ENTITY = "学习签收单"
    LIST_FIELDS = ["签收单号", "学习者", "所属班组", "标准编号", "标准版本",
                   "版本快照", "送达方式", "签收状态", "下发日期", "签收日期",
                   "确认条款", "条款数", "纸质签收状态", "纸质签收日期",
                   "来源勘误", "抵用次数", "备注说明"]
    REQUIRED_FIELDS = ["学习者", "标准编号", "标准版本"]
    STATUS_ORDER = ["待送达", "已送达", "已确认"]
    ACTION_RULES = {"下发签收": "已送达", "提交签收": "已确认"}
    NEGATIVE_ACTIONS = []
    FIELD_ALIASES = {"learner": "学习者", "group": "所属班组", "version": "标准版本",
                     "standard_no": "标准编号"}

    def perform(self, entry_id, action, values=None, remark=None):
        values = values or {}
        if action in ("提交签收", "确认签收"):
            result = training_flow.submit_ack(
                entry_id,
                clauses=values.get("已学条款") or values.get("确认条款"),
                learner=values.get("学习者"),
                delivery=values.get("送达方式"),
            )
        elif action in ("补交纸质签收", "纸质签收"):
            result = training_flow.submit_paper_ack(
                entry_id,
                signed_on=values.get("纸质签收日期"),
                learner=values.get("学习者"),
            )
        elif action == "下发签收":
            result = training_flow.publish_errata_by_ack(entry_id)
        else:
            return super().perform(entry_id, action, values, remark)
        return {"ok": result["ok"], "message": result["message"],
                "entry": self.get_entry(entry_id), "result": result}


class LearningObligationService(BaseModuleService):
    MODULE = "learning_obligation"
    ENTITY = "学习义务"
    LIST_FIELDS = ["义务编号", "学习者", "所属班组", "所属工艺", "标准编号",
                   "标准版本", "应学条款", "已确认条款", "来源勘误",
                   "截止日期", "备注说明"]
    REQUIRED_FIELDS = ["学习者", "标准版本", "应学条款"]
    STATUS_ORDER = ["待学习", "已确认"]
    ACTION_RULES = {"确认学习": "已确认", "退回待学": "待学习"}
    NEGATIVE_ACTIONS = []


class LearnerProfileService(BaseModuleService):
    MODULE = "learner_profile"
    ENTITY = "学员档案"
    LIST_FIELDS = ["学习者", "班组", "原班组", "所属工艺", "在馆状态", "备注说明"]
    REQUIRED_FIELDS = ["学习者", "所属工艺"]
    STATUS_ORDER = ["在册", "停用"]
    ACTION_RULES = {"登记学员": "在册", "停用档案": "停用"}
    NEGATIVE_ACTIONS = []


class ExamSessionService(BaseModuleService):
    MODULE = "exam_session"
    ENTITY = "考试场次"
    LIST_FIELDS = ["场次编号", "场次类型", "考核内容", "标准编号", "标准版本",
                   "日期", "时间段", "地点", "容量", "预留新考位", "关联原场", "备注说明"]
    REQUIRED_FIELDS = ["场次编号", "日期"]
    STATUS_ORDER = ["开放预约", "已满员", "已结束"]
    ACTION_RULES = {"开放场次": "开放预约", "结束场次": "已结束"}
    NEGATIVE_ACTIONS = []


class ExamBookingService(BaseModuleService):
    MODULE = "exam_booking"
    ENTITY = "考试预约"
    LIST_FIELDS = ["预约编号", "学习者", "场次编号", "场次类型", "来源",
                   "补考请求", "排队序号", "预约时间", "是否占位", "备注说明"]
    REQUIRED_FIELDS = ["学习者", "场次编号"]
    STATUS_ORDER = ["等座中", "已占位", "已释放", "已转场"]
    ACTION_RULES = {"确认占位": "已占位", "转入等座": "等座中", "释放考位": "已释放"}
    NEGATIVE_ACTIONS = []
    FIELD_ALIASES = {"learner": "学习者", "session_code": "场次编号"}

    def perform(self, entry_id, action, values=None, remark=None):
        if action == "释放考位":
            result = training_flow.release_booking(entry_id, remark or "学员申请释放")
            return {"ok": result["ok"], "message": result["message"],
                    "entry": self.get_entry(entry_id), "result": result}
        return super().perform(entry_id, action, values, remark)


class MakeupRequestService(BaseModuleService):
    MODULE = "makeup_request"
    ENTITY = "补考请求"
    LIST_FIELDS = ["请求编号", "学习者", "班组", "本周完成", "允许场次",
                   "已选场次", "安排场次", "实践项数", "实践依据",
                   "考核内容", "提交日期", "备注说明"]
    REQUIRED_FIELDS = ["学习者", "允许场次"]
    STATUS_ORDER = ["安排中", "已受理", "已完成"]
    ACTION_RULES = {"受理请求": "已受理", "完成补考": "已完成", "重新安排": "安排中"}
    NEGATIVE_ACTIONS = []
    FIELD_ALIASES = {"learner": "学习者", "week_done": "本周完成"}

    def perform(self, entry_id, action, values=None, remark=None):
        values = values or {}
        if action in ("受理请求", "重新安排", "安排考位"):
            chosen = values.get("场次编号") or values.get("安排场次") or ""
            result = training_flow.arrange_makeup(entry_id, chosen_session=chosen or None)
            return {"ok": result["ok"], "message": result["message"],
                    "entry": self.get_entry(entry_id), "result": result}
        return super().perform(entry_id, action, values, remark)


class PracticeRecordService(BaseModuleService):
    MODULE = "practice_record"
    ENTITY = "实践记录"
    LIST_FIELDS = ["实践编号", "学习者", "班组", "实践项目", "实践地点",
                   "核验结果", "核验日期", "关联标准", "备注说明"]
    REQUIRED_FIELDS = ["学习者", "实践项目"]
    STATUS_ORDER = ["待核验", "已核验", "需补做"]
    ACTION_RULES = {"核验通过": "已核验", "退回补做": "需补做"}
    NEGATIVE_ACTIONS = []


class ExamCredentialService(BaseModuleService):
    MODULE = "exam_credential"
    ENTITY = "考核凭证"
    LIST_FIELDS = ["凭证编号", "学习者", "班组", "考核项目", "关联标准",
                   "成绩", "签发日期", "备注说明"]
    REQUIRED_FIELDS = ["凭证编号", "学习者"]
    STATUS_ORDER = ["有效", "已撤销"]
    ACTION_RULES = {"登记凭证": "有效", "撤销凭证": "已撤销"}
    NEGATIVE_ACTIONS = []


class TrainingNoticeService(BaseModuleService):
    MODULE = "training_notice"
    ENTITY = "培训通知"
    LIST_FIELDS = ["通知编号", "接收人", "通知类型", "通知内容", "关联场次",
                   "关联签收", "创建时间", "送达时间", "备注说明"]
    REQUIRED_FIELDS = ["接收人", "通知内容"]
    STATUS_ORDER = ["待送达", "已送达", "已读"]
    ACTION_RULES = {"发送通知": "已送达", "标记已读": "已读"}
    NEGATIVE_ACTIONS = []


class DeliveryRecordService(BaseModuleService):
    MODULE = "delivery_record"
    ENTITY = "送达记录"
    LIST_FIELDS = ["送达单号", "签收单号", "学习者", "班组", "标准编号",
                   "标准版本", "版本快照", "送达渠道", "下发日期",
                   "送达状态", "送达时间", "备注说明"]
    REQUIRED_FIELDS = ["签收单号", "学习者"]
    STATUS_ORDER = ["待送达", "已送达"]
    ACTION_RULES = {"确认送达": "已送达", "退回重送": "待送达"}
    NEGATIVE_ACTIONS = []


SERVICES: dict[str, BaseModuleService] = {
    "standard_version": StandardVersionService(),
    "standard_errata": StandardErrataService(),
    "standard_ack": StandardAckService(),
    "learning_obligation": LearningObligationService(),
    "learner_profile": LearnerProfileService(),
    "exam_session": ExamSessionService(),
    "exam_booking": ExamBookingService(),
    "makeup_request": MakeupRequestService(),
    "practice_record": PracticeRecordService(),
    "exam_credential": ExamCredentialService(),
    "training_notice": TrainingNoticeService(),
    "delivery_record": DeliveryRecordService(),
}
