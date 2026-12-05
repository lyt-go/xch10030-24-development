"""统一资源接口：查询、导出、登记和动作按模块 key 分派到领域服务。
新增跨模块聚合查询端点 /api/cross/。"""
from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.schemas import ActionResult, ActionPayload, EntryPayload, PageResult
from app.services import service_for
from app.services import cross_module as cross
from app.services import training_flow
from app.store import store

router = APIRouter(prefix="/api", tags=["业务资源"])

# 跨模块查询路由（固定路径，无需prefix，由main.py的include_router指定）
cross_router = APIRouter(tags=["跨模块聚合"])

# 标准学习签收 / 补考 / 考位流转动作路由
workflow_router = APIRouter(prefix="/api/workflow", tags=["标准学习与补考"])


def require_service(module: str):
    service = service_for(module)
    if service is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{module}")
    return service


@router.get("/{module}", response_model=PageResult[dict])
def list_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> PageResult[dict]:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if (key in service.LIST_FIELDS or key in service.FIELD_ALIASES) and value.strip()
    }
    items, total = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=page, size=size)
    return PageResult(items=items, total=total, page=page, size=size)


@router.get("/{module}/export")
def export_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> StreamingResponse:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, _ = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=1, size=1_000_000)
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["id", *service.LIST_FIELDS, "status"])
    for item in items:
        values = [item.get("id"), *(item.get(field, "") for field in service.LIST_FIELDS),
                  item.get("status", "")]
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in values
        ])
    return StreamingResponse(
        iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{module}.csv"'},
    )


@router.get("/{module}/{entry_id}", response_model=dict)
def get_entry(module: str, entry_id: int) -> dict[str, Any]:
    service = require_service(module)
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"{service.ENTITY} {entry_id} 不存在或已归档")
    return entry


@router.post("/{module}", response_model=ActionResult)
def create_entry(module: str, payload: EntryPayload) -> ActionResult:
    service = require_service(module)
    entry, missing = service.create_entry(payload.values)
    if missing:
        return ActionResult(ok=False, message=f"缺少必填字段：{'、'.join(missing)}")
    return ActionResult(ok=True, message=f"{service.ENTITY}已登记", entry=entry)


@router.post("/{module}/{entry_id}/actions", response_model=ActionResult)
def run_action(module: str, entry_id: int, payload: ActionPayload) -> ActionResult:
    service = require_service(module)
    result = service.perform(entry_id, payload.action.strip(),
                             values=payload.values, remark=payload.remark)
    return ActionResult(ok=result["ok"], message=result["message"], entry=result.get("entry"))


# ── 标准勘误 / 学习签收 / 补考考位 动作端点 ──────────────────────


@workflow_router.get("/errata/{errata_id}/impact")
def errata_impact(errata_id: int) -> dict[str, Any]:
    """查看勘误影响到的人：受影响工艺内逐人列出是否已有新学习证明。"""
    return training_flow.errata_impact(errata_id)


@workflow_router.post("/errata/{errata_id}/publish")
def publish_errata(errata_id: int) -> ActionResult:
    """发布勘误并按人下发学习签收（幂等，可重复执行补登送达记录）。"""
    result = training_flow.publish_errata(errata_id)
    return ActionResult(ok=result["ok"], message=result["message"])


@workflow_router.get("/acknowledgments")
def acknowledgments(
    learner: str | None = Query(default=None),
    standard_no: str | None = Query(default=None),
    version: str | None = Query(default=None),
    group: str | None = Query(default=None),
) -> dict[str, Any]:
    """按人回查已学条款与当时的签发版本，同时返回送达记录。"""
    return training_flow.acknowledgment_records(
        learner=learner, standard_no=standard_no, version=version, group=group)


@workflow_router.post("/acknowledgments/{ack_id}/submit")
def submit_ack(ack_id: int, payload: EntryPayload) -> ActionResult:
    """提交学习签收；重复提交幂等，不重复抵用、不冲销未学的新义务。"""
    values = payload.values
    result = training_flow.submit_ack(
        ack_id,
        clauses=values.get("已学条款") or values.get("确认条款"),
        learner=values.get("学习者"),
        delivery=values.get("送达方式"),
    )
    return ActionResult(ok=result["ok"], message=result["message"])


@workflow_router.post("/acknowledgments/{ack_id}/paper")
def submit_paper_ack(ack_id: int, payload: EntryPayload = EntryPayload()) -> ActionResult:
    """补交馆外纸质签收；只补逐人送达记录，不影响考位与学习抵用。"""
    values = payload.values
    result = training_flow.submit_paper_ack(
        ack_id,
        signed_on=values.get("纸质签收日期"),
        learner=values.get("学习者"),
    )
    return ActionResult(ok=result["ok"], message=result["message"])


@workflow_router.get("/deliveries")
def deliveries(
    ack_code: str | None = Query(default=None),
    learner: str | None = Query(default=None),
    errata: str | None = Query(default=None),
) -> dict[str, Any]:
    """标准勘误逐人送达记录。"""
    return training_flow.delivery_records(ack_code=ack_code, learner=learner, errata=errata)


@workflow_router.get("/makeup-candidates")
def makeup_candidates(errata_id: int | None = Query(default=None)) -> dict[str, Any]:
    """补训名单：仅原受影响工艺且尚缺新学习证明的学员。"""
    return training_flow.makeup_candidates(errata_id)


@workflow_router.post("/makeup-candidates/schedule")
def schedule_makeup_training(errata_id: int | None = Query(default=None),
                            training_date: str | None = Query(default=None)) -> ActionResult:
    """把补训名单落到技艺培训记录；已确认新学习证明的学员不安排。"""
    result = training_flow.schedule_makeup_training(
        errata_id=errata_id, training_date=training_date)
    return ActionResult(ok=result["ok"], message=result["message"])


@workflow_router.get("/retest-content")
def retest_content(learner: str = Query(...)) -> dict[str, Any]:
    """从学习签收推导真实还需补考的条款，并给出实践与旧凭证依据。"""
    return training_flow.retest_content(learner)


@workflow_router.get("/credentials")
def credentials(group: str | None = Query(default=None),
                learner: str | None = Query(default=None)) -> dict[str, Any]:
    """旧考核凭证按原班组回查。"""
    return training_flow.credentials(group=group, learner=learner)


@workflow_router.post("/makeup-requests")
def submit_makeup_request(payload: EntryPayload) -> ActionResult:
    """登记补考请求，允许两场但不会一次占两个考位。"""
    result = training_flow.submit_makeup_request(payload.values)
    return ActionResult(ok=result["ok"], message=result["message"])


@workflow_router.post("/makeup-requests/{request_id}/arrange")
def arrange_makeup(request_id: int, payload: EntryPayload = EntryPayload()) -> ActionResult:
    """自动安排：未追加选择则继续占用原场；显式选择另一场则释放原场并转场。"""
    values = payload.values
    result = training_flow.arrange_makeup(
        request_id,
        chosen_session=values.get("场次编号") or values.get("安排场次"),
    )
    return ActionResult(ok=result["ok"], message=result["message"])


@workflow_router.get("/sessions")
def sessions() -> dict[str, Any]:
    """两场考试场次的容量、占位与等座情况。"""
    views = training_flow.session_overview()
    return {"items": views, "total": len(views)}


@workflow_router.get("/bookings")
def bookings(learner: str | None = Query(default=None),
             session_code: str | None = Query(default=None)) -> dict[str, Any]:
    """按学员或场次查看预约与占位。"""
    return training_flow.booking_overview(learner=learner, session_code=session_code)


@workflow_router.post("/bookings")
def create_booking(payload: EntryPayload) -> ActionResult:
    """学员提交预约；满员则进入等座，不会重复排队或重复占位。"""
    values = payload.values
    result = training_flow.submit_booking(
        str(values.get("学习者") or ""),
        str(values.get("场次编号") or ""),
        source=str(values.get("来源") or "正常预约"),
        request_code=str(values.get("补考请求") or ""),
    )
    return ActionResult(ok=result["ok"], message=result["message"])


@workflow_router.post("/bookings/{booking_id}/release")
def release_booking(booking_id: int, payload: EntryPayload = EntryPayload()) -> ActionResult:
    """释放考位，并把等座第一人转正且逐人通知。"""
    result = training_flow.release_booking(
        booking_id, reason=str(payload.values.get("释放原因") or "学员申请释放"))
    return ActionResult(ok=result["ok"], message=result["message"])


@workflow_router.post("/waitlist")
def waitlist(payload: EntryPayload) -> ActionResult:
    """等座学员提交预约请求；已在队列中则返回原序号。"""
    values = payload.values
    result = training_flow.waitlist_request(
        str(values.get("学习者") or ""),
        str(values.get("场次编号") or "S-01"),
    )
    return ActionResult(ok=result["ok"], message=result["message"])


@workflow_router.get("/registration/{learner}")
def registration_page(learner: str, week_of: str | None = Query(default=None)) -> dict[str, Any]:
    """学员报名页：本周实际可考场次、原短场可领取状态、占位与通知。"""
    return training_flow.registration_page(learner, week_of=week_of)


@workflow_router.post("/demo/reset")
def reset_demo(module: str | None = Query(default=None)) -> ActionResult:
    """把示例数据复位，便于反复演示“勘误发布—签收—补考—释放”的完整链路。"""
    try:
        names = store.reset(module)
    except KeyError:
        return ActionResult(ok=False, message=f"未知业务模块：{module}")
    return ActionResult(ok=True, message=f"已复位 {len(names)} 个模块的示例数据")


@workflow_router.get("/snapshot")
def workflow_snapshot(learner: str | None = Query(default=None)) -> dict[str, Any]:
    """一次取齐签收、义务、场次、预约与通知，便于核对两人页面。"""
    return training_flow.training_flow_snapshot(learner=learner)


# ── 跨模块聚合查询端点 ──────────────────────────────────────────────


@cross_router.get("/restore-chain")
def restore_chain(artifact_id: str | None = Query(default=None)) -> dict[str, Any]:
    """主修复链路：文物 → 病害评估 → 材料分析 → 修复方案 → 修复实施 → 修复验收"""
    return cross.artifact_restore_chain(artifact_id)


@cross_router.get("/restore-pipeline")
def restore_pipeline() -> dict[str, Any]:
    """修复管线全景统计"""
    return cross.restore_pipeline_status()


@cross_router.get("/preventive")
def preventive_chain(area: str | None = Query(default=None)) -> dict[str, Any]:
    """预防性保护链路：环境监控 → 虫霉防治 → 文物预警"""
    return cross.preventive_protection_chain(area)


@cross_router.get("/exhibition")
def exhibition_chain(exhibit_name: str | None = Query(default=None)) -> dict[str, Any]:
    """展览管理链路：展览筹划 → 外借 → 运输 → 保险"""
    return cross.exhibition_chain(exhibit_name)


@cross_router.get("/digitize-research")
def digitize_research_chain(artifact_id: str | None = Query(default=None)) -> dict[str, Any]:
    """数字化研究链路：数字化项目 → 文物 → 学术成果"""
    return cross.digitization_research_chain(artifact_id)


@cross_router.get("/management")
def management_aggregate(year: str | None = Query(default=None)) -> dict[str, Any]:
    """综合管理看板：培训 + 设备校准 + 标准 + 年报"""
    return cross.management_aggregate(year)


@cross_router.get("/health")
def system_health() -> dict[str, Any]:
    """全系统健康检查面板"""
    return cross.system_health_panel()


@cross_router.get("/snapshot")
def cross_snapshot() -> dict[str, Any]:
    """全局跨模块数据快照，供前端仪表板使用"""
    return cross.cross_snapshot()
