"""标准学习签收、补考安排与考位流转的跨模块业务逻辑。

集中处理四类必须原子完成的动作：
- 勘误发布后按“受版本影响的工艺 + 尚缺新学习证明”逐人下发学习签收；
- 学习签收提交的幂等判定（重复提交不重复抵用，也不冲销未学的新义务）；
- 补考请求自动安排（默认保留原场，显式选择时转场且只占一个考位）；
- 原场释放后的等座转正与逐人通知。

坐席数量不单独存字段，始终由预约记录里的“是否占位”实时汇总，避免容量与
报名状态两份数据对不上。
"""
from __future__ import annotations

import os
from datetime import date, timedelta
from typing import Any, Iterable

from app.store import store

ACK_MODULE = "standard_ack"
OBLIGATION_MODULE = "learning_obligation"
BOOKING_MODULE = "exam_booking"
SESSION_MODULE = "exam_session"
REQUEST_MODULE = "makeup_request"
NOTICE_MODULE = "training_notice"
DELIVERY_MODULE = "delivery_record"
PROFILE_MODULE = "learner_profile"
ERRATA_MODULE = "standard_errata"
VERSION_MODULE = "standard_version"
PRACTICE_MODULE = "practice_record"
CREDENTIAL_MODULE = "exam_credential"
TRAINING_MODULE = "skill_training"

DEFAULT_SCENARIO_DATE = "2026-12-05"
CLOSED_BOOKING_STATUSES = {"已释放", "已转场", "已取消"}


# ── 基础工具 ─────────────────────────────────────────────────────


def scenario_today() -> date:
    """场景基准日；可用 WORKBENCH_TODAY 覆盖，便于回放与验收。"""
    raw = os.environ.get("WORKBENCH_TODAY", DEFAULT_SCENARIO_DATE)
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return date.fromisoformat(DEFAULT_SCENARIO_DATE)


def _today_iso() -> str:
    return scenario_today().isoformat()


def _now_stamp() -> str:
    return f"{_today_iso()} {scenario_today().strftime('%H:%M')}"


def _week_bounds(reference: date | None = None) -> tuple[date, date]:
    ref = reference or scenario_today()
    monday = ref - timedelta(days=ref.weekday())
    return monday, monday + timedelta(days=6)


def _split_terms(value: Any) -> list[str]:
    if not value:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value).replace("；", ";").replace("，", ";").replace(",", ";")
    return [part.strip() for part in text.split(";") if part.strip()]


def _term_key(term: str) -> tuple:
    parts = []
    for chunk in str(term).split("."):
        parts.append((0, int(chunk)) if chunk.isdigit() else (1, chunk))
    return tuple(parts)


def _join_terms(terms: Iterable[str]) -> str:
    return "；".join(sorted({term for term in terms if term}, key=_term_key))


def _normalise_clauses(raw: Any) -> list[str]:
    return _split_terms(raw)


def _rows(module: str) -> list[dict[str, Any]]:
    return list(store.rows(module))


def _find(module: str, entry_id: int) -> dict[str, Any] | None:
    return next((row for row in store.rows(module) if row.get("id") == entry_id), None)


def _find_by(module: str, field: str, value: Any) -> dict[str, Any] | None:
    return next((row for row in store.rows(module) if row.get(field) == value), None)


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def _next_code(rows: list[dict[str, Any]], field: str, prefix: str) -> str:
    serials = []
    for row in rows:
        text = str(row.get(field, ""))
        digits = "".join(ch for ch in text if ch.isdigit())
        if digits:
            serials.append(int(digits[-4:]))
    return f"{prefix}{max(serials, default=0) + 1:04d}"


def _profile(learner: str) -> dict[str, Any] | None:
    return _find_by(PROFILE_MODULE, "学习者", learner)


def _session(session_code: str) -> dict[str, Any] | None:
    return _find_by(SESSION_MODULE, "场次编号", session_code)


def _session_label(row: dict[str, Any]) -> str:
    return f"{row.get('场次编号')}（{row.get('日期')} {row.get('时间段')}）"


def _is_hold(booking: dict[str, Any]) -> bool:
    return bool(booking.get("是否占位")) and booking.get("status") not in CLOSED_BOOKING_STATUSES


def _holds_for(learner: str, bookings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in bookings if row.get("学习者") == learner and _is_hold(row)]


def _active_hold(learner: str, bookings: list[dict[str, Any]]) -> dict[str, Any] | None:
    holds = _holds_for(learner, bookings)
    return holds[0] if holds else None


def _session_stats(session: dict[str, Any], bookings: list[dict[str, Any]]) -> dict[str, Any]:
    code = session.get("场次编号")
    held = [row for row in bookings if row.get("场次编号") == code and _is_hold(row)]
    waiting = [row for row in bookings
               if row.get("场次编号") == code
               and row.get("status") == "等座中"
               and not row.get("是否占位")]
    capacity = int(session.get("容量") or 0)
    reserved = int(session.get("预留新考位") or 0)
    remaining = max(capacity - len(held), 0)
    return {
        "场次编号": code,
        "容量": capacity,
        "预留新考位": reserved,
        "已占位": len(held),
        "剩余": remaining,
        "等座人数": len(waiting),
        "占位学员": [row.get("学习者") for row in held],
        "等座学员": [row.get("学习者") for row in waiting],
    }


def _waiting_sorted(session_code: str, bookings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    waiting = [row for row in bookings
               if row.get("场次编号") == session_code
               and row.get("status") == "等座中"
               and not row.get("是否占位")]
    return sorted(waiting, key=lambda row: (int(row.get("排队序号") or 0), int(row.get("id") or 0)))


def _is_affected(learner: str) -> bool:
    return any(row.get("学习者") == learner and row.get("status") == "待学习"
               for row in _rows(OBLIGATION_MODULE))


# ── 通知与逐人送达 ───────────────────────────────────────────────


def _add_notice(notices: list[dict[str, Any]], *, learner: str, kind: str,
                content: str, session_code: str = "", ack_code: str = "",
                note: str = "", delivered: bool = True) -> dict[str, Any]:
    notice = {
        "id": _next_id(notices),
        "status": "已送达" if delivered else "待送达",
        "pending": not delivered,
        "abnormal": False,
        "通知编号": _next_code(notices, "通知编号", "N-"),
        "接收人": learner,
        "通知类型": kind,
        "通知内容": content,
        "关联场次": session_code,
        "关联签收": ack_code,
        "创建时间": _now_stamp(),
        "送达时间": _now_stamp() if delivered else "",
        "备注说明": note,
    }
    notices.append(notice)
    return notice


def _delivery_key(ack_code: str, channel: str) -> str:
    tag = "PAPER" if "纸质" in channel else "SYS"
    return f"DL-{ack_code}-{tag}"


def _ensure_delivery(deliveries: list[dict[str, Any]], ack: dict[str, Any], *,
                     channel: str, sent_on: str, status: str,
                     note: str = "") -> dict[str, Any]:
    key = _delivery_key(str(ack.get("签收单号")), channel)
    existing = next((row for row in deliveries if row.get("送达单号") == key), None)
    if existing:
        if status == "已送达" and existing.get("送达状态") != "已送达":
            existing["送达状态"] = "已送达"
            existing["送达时间"] = _now_stamp()
        return existing
    delivery = {
        "id": _next_id(deliveries),
        "status": "已送达" if status == "已送达" else "待送达",
        "pending": status != "已送达",
        "abnormal": False,
        "送达单号": key,
        "签收单号": ack.get("签收单号"),
        "学习者": ack.get("学习者"),
        "班组": ack.get("所属班组"),
        "标准编号": ack.get("标准编号"),
        "标准版本": ack.get("标准版本"),
        "版本快照": ack.get("版本快照"),
        "送达渠道": channel,
        "下发日期": sent_on,
        "送达状态": status,
        "送达时间": _now_stamp() if status == "已送达" else "",
        "备注说明": note or "逐人送达记录",
    }
    deliveries.append(delivery)
    return delivery


# ── 勘误发布：逐人下发学习签收 ──────────────────────────────────


def _proof_acks_from_rows(learner: str, errata: dict[str, Any],
                          acks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    required = set(_split_terms(errata.get("受影响条款")))
    return [
        row for row in acks
        if row.get("学习者") == learner
        and row.get("标准版本") == errata.get("新版本")
        and row.get("签收状态") == "已确认"
        and required.issubset(set(_split_terms(row.get("确认条款"))))
    ]


def _proof_acks(learner: str, errata: dict[str, Any]) -> list[dict[str, Any]]:
    """能证明“已学过勘误后新版本”的已确认签收。"""
    return _proof_acks_from_rows(learner, errata, _rows(ACK_MODULE))


def _obligation_for(learner: str, errata: dict[str, Any],
                    obligations: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    rows = obligations if obligations is not None else _rows(OBLIGATION_MODULE)
    return next((row for row in rows
                 if row.get("学习者") == learner
                 and row.get("标准版本") == errata.get("新版本")
                 and row.get("标准编号") == errata.get("标准编号")), None)


def _snapshot_for(errata: dict[str, Any]) -> str:
    for snapshot in _rows(VERSION_MODULE):
        if (snapshot.get("版本") == errata.get("新版本")
                and snapshot.get("标准编号") == errata.get("标准编号")):
            return snapshot.get("快照编号", "")
    return ""


def _new_ack_code(acks: list[dict[str, Any]], learner: str) -> str:
    base = f"ACK-{scenario_today().strftime('%Y%m%d')}-{learner}"
    existing = {row.get("签收单号") for row in acks}
    if base not in existing:
        return base
    index = 2
    while f"{base}-{index}" in existing:
        index += 1
    return f"{base}-{index}"


def errata_impact(errata_id: int) -> dict[str, Any]:
    errata = _find(ERRATA_MODULE, errata_id)
    if errata is None:
        return {"ok": False, "message": f"勘误 {errata_id} 不存在"}
    affected_process = errata.get("受影响工艺", "")
    impacts = []
    for learner_row in _rows(PROFILE_MODULE):
        if learner_row.get("所属工艺") != affected_process:
            continue
        proofs = _proof_acks(learner_row.get("学习者"), errata)
        impacts.append({
            "学习者": learner_row.get("学习者"),
            "所属工艺": learner_row.get("所属工艺"),
            "班组": learner_row.get("班组"),
            "已有新学习证明": bool(proofs),
            "新版本签收": [row.get("签收单号") for row in proofs],
        })
    return {
        "ok": True,
        "errata": errata,
        "受影响工艺": affected_process,
        "受影响条款": _split_terms(errata.get("受影响条款")),
        "学员": impacts,
    }


def publish_errata(errata_id: int, issued_on: str | None = None) -> dict[str, Any]:
    """发布勘误，并给受影响且缺新学习证明的人逐人下发学习签收（可重复执行以补登送达）。"""
    issued_on = issued_on or _today_iso()
    with store.transaction(ERRATA_MODULE, ACK_MODULE, OBLIGATION_MODULE,
                           DELIVERY_MODULE, NOTICE_MODULE, PROFILE_MODULE) as records:
        errata = next((row for row in records[ERRATA_MODULE] if row.get("id") == errata_id), None)
        if errata is None:
            return {"ok": False, "message": f"勘误 {errata_id} 不存在"}
        required = _split_terms(errata.get("受影响条款"))
        if not required:
            return {"ok": False, "message": "勘误未标注受影响条款，无法生成学习义务"}
        affected_process = errata.get("受影响工艺", "")
        acks = records[ACK_MODULE]
        obligations = records[OBLIGATION_MODULE]
        deliveries = records[DELIVERY_MODULE]
        notices = records[NOTICE_MODULE]
        profiles = records[PROFILE_MODULE]

        # 先补齐存量签收的逐人送达记录：已发勘误最容易缺的就是这一层。
        for existing_ack in acks:
            if existing_ack.get("签收状态") == "待送达" and not existing_ack.get("下发日期"):
                continue
            _ensure_delivery(
                deliveries, existing_ack,
                channel=existing_ack.get("送达方式") or "馆内系统",
                sent_on=(existing_ack.get("下发日期")
                         or existing_ack.get("签收日期") or issued_on),
                status="已送达", note="存量签收补登逐人送达记录",
            )

        issued, skipped = [], []
        for profile in profiles:
            if profile.get("所属工艺") != affected_process:
                continue
            learner = profile.get("学习者")
            proofs = _proof_acks_from_rows(learner, errata, acks)
            obligation = _obligation_for(learner, errata, obligations)
            if proofs:
                for proof in proofs:
                    _ensure_delivery(deliveries, proof,
                                     channel=proof.get("送达方式") or "馆内系统",
                                     sent_on=proof.get("下发日期") or issued_on,
                                     status="已送达", note="勘误逐人送达记录")
                skipped.append({"学习者": learner, "原因": "已有勘误后新版本学习证明"})
                continue
            if obligation and obligation.get("status") == "已确认":
                skipped.append({"学习者": learner, "原因": "学习义务已确认"})
                continue

            if obligation is None:
                obligation = {
                    "id": _next_id(obligations),
                    "status": "待学习", "pending": True, "abnormal": False,
                    "义务编号": _next_code(obligations, "义务编号", "OB-"),
                    "学习者": learner,
                    "所属班组": profile.get("班组", ""),
                    "所属工艺": affected_process,
                    "标准编号": errata.get("标准编号"),
                    "标准版本": errata.get("新版本"),
                    "应学条款": _join_terms(required),
                    "已确认条款": "",
                    "来源勘误": errata.get("勘误编号"),
                    "截止日期": "2026-12-31",
                    "备注说明": "勘误发布后自动生成，仅缺新学习证明",
                }
                obligations.append(obligation)

            ack = next((row for row in acks
                        if row.get("学习者") == learner
                        and row.get("标准版本") == errata.get("新版本")
                        and row.get("标准编号") == errata.get("标准编号")), None)
            created_ack = False
            if ack is None:
                ack = {
                    "id": _next_id(acks),
                    "status": "已送达", "pending": True, "abnormal": False,
                    "签收单号": _new_ack_code(acks, learner),
                    "学习者": learner,
                    "所属班组": profile.get("班组", ""),
                    "标准编号": errata.get("标准编号"),
                    "标准版本": errata.get("新版本"),
                    "版本快照": _snapshot_for(errata),
                    "送达方式": "馆内系统",
                    "签收状态": "已送达",
                    "下发日期": issued_on,
                    "签收日期": "",
                    "确认条款": "",
                    "条款数": 0,
                    "纸质签收状态": "未收到",
                    "纸质签收日期": "",
                    "来源勘误": errata.get("勘误编号"),
                    "抵用次数": 0,
                    "备注说明": "勘误后新版本学习签收",
                }
                acks.append(ack)
                created_ack = True
            else:
                ack["送达方式"] = ack.get("送达方式") or "馆内系统"
                ack["下发日期"] = ack.get("下发日期") or issued_on
                if ack.get("签收状态") == "待送达":
                    ack["签收状态"] = "已送达"
                    ack["status"] = "已送达"
                    ack["pending"] = True

            delivery = _ensure_delivery(
                deliveries, ack, channel=ack.get("送达方式") or "馆内系统",
                sent_on=ack.get("下发日期") or issued_on, status="已送达",
                note="勘误发布后逐人下发",
            )
            if created_ack:
                _add_notice(
                    notices, learner=learner, kind="学习签收下发",
                    content=(f"标准勘误 {errata.get('勘误编号')} 已发布，"
                             f"{errata.get('标准编号')} {errata.get('新版本')} 学习签收 "
                             f"{ack.get('签收单号')} 已下发，应学条款 {_join_terms(required)}。"),
                    ack_code=ack.get("签收单号"), note="逐人下发新版本学习签收",
                )
            issued.append({
                "学习者": learner,
                "签收单号": ack.get("签收单号"),
                "送达单号": delivery.get("送达单号"),
                "学习义务": obligation.get("义务编号"),
                "是否新建签收": created_ack,
            })

        errata["status"] = "已发布"
        errata["pending"] = False
        errata["发布日期"] = errata.get("发布日期") or issued_on
        return {
            "ok": True,
            "message": f"勘误 {errata.get('勘误编号')} 已发布，已向 {len(issued)} 名受影响学员逐人下发学习签收",
            "errata": dict(errata),
            "issued": issued,
            "skipped": skipped,
        }


def issue_learning_acks(errata_id: int) -> dict[str, Any]:
    """补登逐人送达记录；不重复生成签收，不改变已有抵用。"""
    return publish_errata(errata_id)


def publish_errata_by_ack(ack_id: int) -> dict[str, Any]:
    """从签收单反查来源勘误再发布，保证下发签收只走一条链路。"""
    ack = _find(ACK_MODULE, ack_id)
    if ack is None:
        return {"ok": False, "message": f"签收单 {ack_id} 不存在"}
    errata = next((row for row in _rows(ERRATA_MODULE)
                   if row.get("勘误编号") == ack.get("来源勘误")), None)
    if errata is None:
        return {"ok": True,
                "message": "该签收单无关联勘误，已保持逐人送达状态",
                "issued": [], "skipped": []}
    return publish_errata(errata["id"])


# ── 学习签收提交（幂等、不冲销新义务） ──────────────────────────


def submit_ack(ack_id: int, clauses: Any = None, learner: str | None = None,
               delivery: str | None = None) -> dict[str, Any]:
    """逐人提交学习签收。

    - 同一张签收重复提交幂等，`抵用次数`最多 +1；
    - 只有签收版本与未学义务版本一致且条款齐全时才抵用；
    - 旧版本签收或部分条款的提交不会消掉新版本未学习义务。
    """
    with store.transaction(ACK_MODULE, OBLIGATION_MODULE, DELIVERY_MODULE,
                           NOTICE_MODULE) as records:
        acks = records[ACK_MODULE]
        obligations = records[OBLIGATION_MODULE]
        deliveries = records[DELIVERY_MODULE]
        notices = records[NOTICE_MODULE]
        ack = next((row for row in acks if row.get("id") == ack_id), None)
        if ack is None:
            return {"ok": False, "message": f"签收单 {ack_id} 不存在"}
        if learner and ack.get("学习者") != learner:
            return {"ok": False, "message": f"签收单 {ack_id} 不属于学员 {learner}"}
        if delivery and not ack.get("送达方式"):
            ack["送达方式"] = delivery

        if ack.get("签收状态") == "已确认" and int(ack.get("抵用次数") or 0) >= 1:
            _ensure_delivery(deliveries, ack, channel=ack.get("送达方式") or "馆内系统",
                             sent_on=ack.get("下发日期") or _today_iso(), status="已送达")
            return {
                "ok": True, "applied": False, "duplicate": True,
                "message": (f"签收单 {ack.get('签收单号')} 已确认，重复提交不重复抵用；"
                            f"学习义务保持不变"),
                "ack": dict(ack),
            }

        requested = _normalise_clauses(clauses) or _split_terms(ack.get("确认条款"))
        obligation = _obligation_for(ack.get("学习者"), {
            "新版本": ack.get("标准版本"),
            "标准编号": ack.get("标准编号"),
        }, obligations)
        if obligation is not None:
            required = set(_split_terms(obligation.get("应学条款")))
        else:
            required = set(_split_terms(ack.get("确认条款")))

        ack["确认条款"] = _join_terms(set(_split_terms(ack.get("确认条款"))) | set(requested))
        ack["条款数"] = len(_split_terms(ack.get("确认条款")))
        # 按“累计已确认条款”判断，分次提交 5.2 再提交 6.3 也能在第二次完成抵用。
        confirmed = set(_split_terms(ack.get("确认条款")))
        missing = sorted(required - confirmed, key=_term_key)

        if missing:
            ack["status"] = "已送达"
            ack["pending"] = True
            return {
                "ok": True, "applied": False, "duplicate": False,
                "message": (f"已记录已学条款 {ack['确认条款'] or '—'}，仍缺 {_join_terms(missing)}；"
                            f"新学习义务未抵用"),
                "missing": missing, "ack": dict(ack),
                "obligation": dict(obligation) if obligation else None,
            }

        if obligation is None:
            # 没有对应新义务：只登记签收，不产生任何抵用。
            ack["status"] = "已确认"
            ack["pending"] = False
            ack["签收状态"] = "已确认"
            ack["签收日期"] = ack.get("签收日期") or _today_iso()
            ack["抵用次数"] = max(int(ack.get("抵用次数") or 0), 1)
            _ensure_delivery(deliveries, ack, channel=ack.get("送达方式") or "馆内系统",
                             sent_on=ack.get("下发日期") or _today_iso(), status="已送达")
            return {
                "ok": True, "applied": False, "duplicate": False,
                "message": "签收已登记；该版本没有未学习义务，本次不产生抵用",
                "ack": dict(ack),
            }

        if ack.get("标准版本") != obligation.get("标准版本"):
            ack["status"] = "已送达"
            ack["pending"] = True
            return {
                "ok": True, "applied": False, "duplicate": False,
                "message": (f"签收版本 {ack.get('标准版本')} 与未学义务版本 "
                            f"{obligation.get('标准版本')} 不一致，未冲抵新义务"),
                "ack": dict(ack), "obligation": dict(obligation),
            }

        obligation_terms = set(_split_terms(obligation.get("应学条款")))
        ack["status"] = "已确认"
        ack["pending"] = False
        ack["签收状态"] = "已确认"
        ack["签收日期"] = ack.get("签收日期") or _today_iso()
        ack["抵用次数"] = int(ack.get("抵用次数") or 0) + 1
        ack["确认条款"] = _join_terms(obligation_terms)
        ack["条款数"] = len(obligation_terms)
        obligation["已确认条款"] = _join_terms(obligation_terms)
        obligation["status"] = "已确认"
        obligation["pending"] = False
        _ensure_delivery(deliveries, ack, channel=ack.get("送达方式") or "馆内系统",
                         sent_on=ack.get("下发日期") or _today_iso(), status="已送达")
        _add_notice(
            notices, learner=ack.get("学习者"), kind="学习签收确认",
            content=(f"签收单 {ack.get('签收单号')} 已确认 {ack['确认条款']}，"
                     f"学习义务 {obligation.get('义务编号')} 已完成。"),
            ack_code=ack.get("签收单号"),
        )
        return {
            "ok": True, "applied": True, "duplicate": False,
            "message": f"签收已确认，学习义务 {obligation.get('义务编号')} 完成，抵用 1 次",
            "ack": dict(ack), "obligation": dict(obligation),
            "credited": 1, "抵用次数": ack["抵用次数"],
        }


def submit_paper_ack(ack_id: int, signed_on: str | None = None,
                     learner: str | None = None) -> dict[str, Any]:
    """补交馆外纸质签收：只补逐人送达/纸质凭证，不动考位与学习抵用。"""
    with store.transaction(ACK_MODULE, DELIVERY_MODULE, NOTICE_MODULE) as records:
        ack = next((row for row in records[ACK_MODULE] if row.get("id") == ack_id), None)
        if ack is None:
            return {"ok": False, "message": f"签收单 {ack_id} 不存在"}
        if learner and ack.get("学习者") != learner:
            return {"ok": False, "message": f"签收单 {ack_id} 不属于学员 {learner}"}
        if ack.get("纸质签收状态") == "已收到":
            delivery = _ensure_delivery(
                records[DELIVERY_MODULE], ack, channel="馆外纸质",
                sent_on=ack.get("纸质签收日期") or _today_iso(), status="已送达")
            return {
                "ok": True, "duplicate": True,
                "message": "纸质签收已登记，重复补交不重复记录",
                "ack": dict(ack), "delivery": dict(delivery),
            }

        ack["纸质签收状态"] = "已收到"
        ack["纸质签收日期"] = signed_on or _today_iso()
        delivery = _ensure_delivery(
            records[DELIVERY_MODULE], ack, channel="馆外纸质",
            sent_on=ack["纸质签收日期"], status="已送达",
            note="原名额受理后补交馆外纸质签收",
        )
        _add_notice(
            records[NOTICE_MODULE], learner=ack.get("学习者"), kind="纸质签收补交",
            content=(f"签收单 {ack.get('签收单号')} 的馆外纸质签收已于 "
                     f"{ack['纸质签收日期']} 补交登记；原考位与学习义务不受影响。"),
            ack_code=ack.get("签收单号"), note="仅补逐人送达记录",
        )
        return {
            "ok": True, "duplicate": False,
            "message": f"已补登 {ack.get('签收单号')} 的馆外纸质签收，原考位保持不变",
            "ack": dict(ack), "delivery": dict(delivery), "credited": 0,
        }


def acknowledgment_records(learner: str | None = None, standard_no: str | None = None,
                           version: str | None = None, group: str | None = None) -> dict[str, Any]:
    """已学条款与签发版本同时回查；附带学习义务与逐人送达记录。"""
    acks = _rows(ACK_MODULE)
    if learner:
        acks = [row for row in acks if row.get("学习者") == learner]
    if standard_no:
        acks = [row for row in acks if row.get("标准编号") == standard_no]
    if version:
        acks = [row for row in acks if row.get("标准版本") == version]
    if group:
        acks = [row for row in acks if row.get("所属班组") == group]

    items = []
    for ack in acks:
        snapshot = next((row for row in _rows(VERSION_MODULE)
                         if row.get("快照编号") == ack.get("版本快照")), None)
        obligation = next((row for row in _rows(OBLIGATION_MODULE)
                           if row.get("学习者") == ack.get("学习者")
                           and row.get("标准版本") == ack.get("标准版本")
                           and row.get("标准编号") == ack.get("标准编号")), None)
        deliveries = [row for row in _rows(DELIVERY_MODULE)
                      if row.get("签收单号") == ack.get("签收单号")]
        items.append({
            **ack,
            "版本快照记录": snapshot,
            "学习义务": obligation,
            "送达记录": deliveries,
        })
    return {"items": items, "total": len(items),
            "message": "签收条款与签发版本一并返回，可逐人回查"}


# ── 补考请求与考位安排 ───────────────────────────────────────────


def _pick_default_session(request: dict[str, Any], sessions: list[dict[str, Any]]) -> str:
    allowed = _split_terms(request.get("允许场次"))
    for code in allowed:
        if any(row.get("场次编号") == code for row in sessions):
            return code
    return allowed[0] if allowed else ""


def _release_hold_locked(bookings: list[dict[str, Any]],
                         notices: list[dict[str, Any]],
                         booking: dict[str, Any], reason: str) -> dict[str, Any]:
    """事务内释放占位，并把该场次第一位（且未在别处占位）的等座学员转正通知。"""
    session_code = booking.get("场次编号")
    booking["是否占位"] = False
    booking["status"] = "已释放"
    booking["pending"] = False
    booking["释放日期"] = _today_iso()
    booking["备注说明"] = (str(booking.get("备注说明") or "") + f"；{reason}").strip("；")
    _add_notice(
        notices, learner=booking.get("学习者"), kind="考位释放",
        content=f"{session_code} 考位已释放（{reason}）。",
        session_code=session_code, note="释放确认",
    )

    session = _session(session_code)
    if session is None:
        return {"released": booking, "promoted": None, "notice": None}
    if _session_stats(session, bookings)["剩余"] <= 0:
        return {"released": booking, "promoted": None, "notice": None}

    promoted = None
    for candidate in _waiting_sorted(session_code, bookings):
        if _holds_for(candidate.get("学习者"), bookings):
            continue  # 已在其他场次占位者不重复转正
        promoted = candidate
        break
    if promoted is None:
        return {"released": booking, "promoted": None, "notice": None}

    promoted["status"] = "已占位"
    promoted["是否占位"] = True
    promoted["pending"] = False
    promoted["转正日期"] = _today_iso()
    promoted["排队序号"] = 0
    promoted["备注说明"] = "原场释放后自动等座转正"
    notice = _add_notice(
        notices, learner=promoted.get("学习者"), kind="等座转正",
        content=(f"原短场 {session_code} 已释放一个考位，您已从等座转为已占位，"
                 f"考试时间 {session.get('日期')} {session.get('时间段')}，"
                 f"地点 {session.get('地点')}。"),
        session_code=session_code, note="原场释放必须明确通知等座学员",
    )
    for index, row in enumerate(_waiting_sorted(session_code, bookings), start=1):
        row["排队序号"] = index
    return {"released": dict(booking), "promoted": dict(promoted), "notice": dict(notice)}


def _create_booking_locked(bookings: list[dict[str, Any]], learner: str,
                           session: dict[str, Any], *, source: str,
                           request_code: str = "", status: str = "已占位") -> dict[str, Any]:
    booking = {
        "id": _next_id(bookings),
        "status": status, "pending": False, "abnormal": False,
        "预约编号": _next_code(bookings, "预约编号", "B-"),
        "学习者": learner,
        "场次编号": session.get("场次编号"),
        "场次类型": session.get("场次类型"),
        "来源": source,
        "补考请求": request_code,
        "排队序号": 0,
        "预约时间": _today_iso(),
        "是否占位": True,
        "备注说明": "",
    }
    bookings.append(booking)
    return booking


def arrange_makeup(request_id: int, chosen_session: str | None = None,
                   note: str = "") -> dict[str, Any]:
    """按补考请求自动安排考位。

    - 未指定场次：保持/恢复原场占位，不额外占用专场；
    - 显式指定另一场：原场释放、等座转正并通知，再转入专场，全程只占一个位置。
    """
    with store.transaction(REQUEST_MODULE, BOOKING_MODULE, SESSION_MODULE,
                           NOTICE_MODULE, OBLIGATION_MODULE) as records:
        requests = records[REQUEST_MODULE]
        bookings = records[BOOKING_MODULE]
        notices = records[NOTICE_MODULE]
        sessions = records[SESSION_MODULE]
        request = next((row for row in requests if row.get("id") == request_id), None)
        if request is None:
            return {"ok": False, "message": f"补考请求 {request_id} 不存在"}

        learner = request.get("学习者")
        allowed = _split_terms(request.get("允许场次"))
        target = (chosen_session or "").strip()
        if target and target not in allowed:
            return {"ok": False,
                    "message": f"场次 {target} 不在该补考请求允许的场次 {request.get('允许场次')} 内"}

        # 兜底：同一学员若历史多占位，只保留最早一个。
        holds = _holds_for(learner, bookings)
        for extra in holds[1:]:
            _release_hold_locked(bookings, notices, extra, "同一学员多占位清理")
        current = _active_hold(learner, bookings)

        if not target:
            target = (request.get("安排场次") or "").strip()
            if target not in allowed:
                target = _pick_default_session(request, sessions)
            if not target:
                return {"ok": False, "message": "补考请求未给出可安排的场次"}
            session = next((row for row in sessions if row.get("场次编号") == target), None)
            if session is None:
                return {"ok": False, "message": f"场次 {target} 不存在"}
            if current and current.get("场次编号") != target:
                if _session_stats(session, bookings)["剩余"] <= 0:
                    return {"ok": False,
                            "message": f"原场 {target} 已满，未释放现有考位；请等待等座或改选专场"}
                _release_hold_locked(bookings, notices, current, "按补考请求恢复原场")
                current = None
            if current is None:
                if _session_stats(session, bookings)["剩余"] <= 0:
                    return {"ok": False,
                            "message": f"原场 {target} 已满，无法自动占位；请等待释放或改选允许场次"}
                current = _create_booking_locked(
                    bookings, learner, session, source="补考安排",
                    request_code=request.get("请求编号"), status="已占位")
            request["安排场次"] = target
            request["已选场次"] = ""
            request["status"] = "已受理"
            request["pending"] = False
            _add_notice(
                notices, learner=learner, kind="补考安排",
                content=(f"补考请求 {request.get('请求编号')} 已按原场 "
                         f"{_session_label(session)} 安排；另一场仍在允许范围内，"
                         f"但当前只占用一个考位。"),
                session_code=target, note=note or "未追加选择，继续占用原场",
            )
            return {
                "ok": True,
                "message": f"已继续占用原场 {target}，未转入另一场，未重复占位",
                "request": dict(request), "booking": dict(current),
                "holds": [row.get("场次编号") for row in _holds_for(learner, bookings)],
            }

        session = next((row for row in sessions if row.get("场次编号") == target), None)
        if session is None:
            return {"ok": False, "message": f"场次 {target} 不存在"}
        current = _active_hold(learner, bookings)
        if current and current.get("场次编号") == target:
            request["安排场次"] = target
            request["已选场次"] = target
            request["status"] = "已受理"
            request["pending"] = False
            return {
                "ok": True, "message": f"已保持 {target} 占位，无需转场",
                "request": dict(request), "booking": dict(current), "holds": [target],
            }
        if _session_stats(session, bookings)["剩余"] <= 0:
            return {"ok": False,
                    "message": f"专场 {target} 已无空位，未释放原场，仍保持原安排"}

        release_result = None
        if current:
            release_result = _release_hold_locked(bookings, notices, current, f"转入专场 {target}")
        booking = _create_booking_locked(
            bookings, learner, session, source="补考转入",
            request_code=request.get("请求编号"), status="已占位")
        request["已选场次"] = target
        request["安排场次"] = target
        request["status"] = "已受理"
        request["pending"] = False
        _add_notice(
            notices, learner=learner, kind="转入专场",
            content=(f"补考请求 {request.get('请求编号')} 已转入专场 "
                     f"{_session_label(session)}；原场考位已释放，当前只占用一个考位。"),
            session_code=target,
        )
        return {
            "ok": True,
            "message": f"已转入 {target}，原场已释放，当前只占一个考位",
            "request": dict(request), "booking": dict(booking),
            "release": release_result,
            "holds": [row.get("场次编号") for row in _holds_for(learner, bookings)],
        }


def submit_makeup_request(payload: dict[str, Any]) -> dict[str, Any]:
    """登记补考请求；默认继续占用原场，不因“允许两场”就占两个考位。"""
    learner = str(payload.get("学习者") or "").strip()
    if not learner:
        return {"ok": False, "message": "缺少学习者"}
    profile = _profile(learner)
    if profile is None:
        return {"ok": False, "message": f"学员 {learner} 不在学员档案中"}
    allowed = _normalise_clauses(payload.get("允许场次"))
    if not allowed:
        return {"ok": False, "message": "缺少允许场次"}
    with store.transaction(REQUEST_MODULE, BOOKING_MODULE) as records:
        requests = records[REQUEST_MODULE]
        bookings = records[BOOKING_MODULE]
        existing = next((row for row in requests
                         if row.get("学习者") == learner
                         and row.get("status") in ("已受理", "安排中")), None)
        if existing:
            # 已受理请求不重复生成；只追加允许范围，不动已占考位。
            merged = _join_terms(set(_split_terms(existing.get("允许场次"))) | set(allowed))
            existing["允许场次"] = merged
            if payload.get("本周完成"):
                existing["本周完成"] = True
            return {
                "ok": True, "duplicate": True,
                "message": f"学员 {learner} 的补考请求已存在，未重复生成，未改变已占考位",
                "request": dict(existing),
                "holds": [row.get("场次编号") for row in _holds_for(learner, bookings)],
            }
        request = {
            "id": _next_id(requests),
            "status": "安排中", "pending": True, "abnormal": False,
            "请求编号": _next_code(requests, "请求编号", "R-"),
            "学习者": learner,
            "班组": profile.get("班组", ""),
            "本周完成": bool(payload.get("本周完成", False)),
            "允许场次": _join_terms(allowed),
            "已选场次": "",
            "安排场次": "",
            "实践项数": int(payload.get("实践项数") or 0),
            "实践依据": _join_terms(_split_terms(payload.get("实践依据"))),
            "考核内容": _join_terms(_split_terms(payload.get("考核内容"))),
            "提交日期": _today_iso(),
            "备注说明": payload.get("备注说明") or "",
        }
        requests.append(request)
        return {
            "ok": True, "duplicate": False,
            "message": f"补考请求 {request.get('请求编号')} 已登记",
            "request": dict(request),
            "holds": [row.get("场次编号") for row in _holds_for(learner, bookings)],
        }


# ── 考试预约、等座与释放 ─────────────────────────────────────────


def submit_booking(learner: str, session_code: str, source: str = "正常预约",
                   request_code: str = "") -> dict[str, Any]:
    with store.transaction(BOOKING_MODULE, SESSION_MODULE, NOTICE_MODULE) as records:
        bookings = records[BOOKING_MODULE]
        notices = records[NOTICE_MODULE]
        session = next((row for row in records[SESSION_MODULE]
                        if row.get("场次编号") == session_code), None)
        if session is None:
            return {"ok": False, "message": f"场次 {session_code} 不存在"}

        hold = _active_hold(learner, bookings)
        if hold and hold.get("场次编号") == session_code:
            return {
                "ok": True, "duplicate": True, "status": "已占位",
                "message": f"学员 {learner} 已占用 {session_code}，无需重复预约",
                "booking": dict(hold), "session": _session_stats(session, bookings),
            }
        if hold and hold.get("场次编号") != session_code:
            return {
                "ok": False, "status": "占位冲突",
                "message": (f"学员 {learner} 已占用 {hold.get('场次编号')}，"
                            f"同一时间只能占用一个考位；请先释放或走补考转入"),
                "booking": dict(hold),
            }

        existing_wait = next((row for row in bookings
                              if row.get("学习者") == learner
                              and row.get("场次编号") == session_code
                              and row.get("status") == "等座中"
                              and not row.get("是否占位")), None)
        stats = _session_stats(session, bookings)
        if existing_wait:
            return {
                "ok": True, "duplicate": True, "status": "等座中",
                "message": (f"学员 {learner} 已在 {session_code} 等座，"
                            f"当前排队序号 {existing_wait.get('排队序号')}；"
                            f"原场满员，暂不能领取"),
                "booking": dict(existing_wait), "session": stats,
            }
        if stats["剩余"] <= 0:
            queue = len(_waiting_sorted(session_code, bookings)) + 1
            booking = {
                "id": _next_id(bookings),
                "status": "等座中", "pending": True, "abnormal": False,
                "预约编号": _next_code(bookings, "预约编号", "B-"),
                "学习者": learner,
                "场次编号": session_code,
                "场次类型": session.get("场次类型"),
                "来源": "等座预约" if source == "正常预约" else source,
                "补考请求": request_code,
                "排队序号": queue,
                "预约时间": _today_iso(),
                "是否占位": False,
                "备注说明": "原场满员，进入等座队列",
            }
            bookings.append(booking)
            _add_notice(
                notices, learner=learner, kind="等座登记",
                content=(f"{session_code} 原场已满，已登记等座，排队序号 {queue}；"
                         f"一旦有考位释放将立即通知，未释放前不能领取原短场。"),
                session_code=session_code,
            )
            return {
                "ok": True, "duplicate": False, "status": "等座中",
                "message": f"{session_code} 已满，学员 {learner} 已进入等座队列，序号 {queue}",
                "booking": dict(booking), "session": stats,
            }

        booking = _create_booking_locked(
            bookings, learner, session, source=source, request_code=request_code, status="已占位")
        _add_notice(
            notices, learner=learner, kind="预约成功",
            content=f"已预约 {_session_label(session)}，当前占用一个考位。",
            session_code=session_code,
        )
        return {
            "ok": True, "duplicate": False, "status": "已占位",
            "message": f"已预约 {session_code}",
            "booking": dict(booking), "session": _session_stats(session, bookings),
        }


def release_booking(booking_id: int, reason: str = "学员申请释放") -> dict[str, Any]:
    with store.transaction(BOOKING_MODULE, SESSION_MODULE, NOTICE_MODULE) as records:
        bookings = records[BOOKING_MODULE]
        notices = records[NOTICE_MODULE]
        booking = next((row for row in bookings if row.get("id") == booking_id), None)
        if booking is None:
            return {"ok": False, "message": f"预约 {booking_id} 不存在"}
        if not _is_hold(booking):
            return {"ok": False, "message": "该预约当前没有占位，无需释放"}
        result = _release_hold_locked(bookings, notices, booking, reason)
        message = f"{booking.get('学习者')} 的 {booking.get('场次编号')} 考位已释放"
        if result.get("promoted"):
            message += f"；{result['promoted'].get('学习者')} 已等座转正并收到通知"
        else:
            message += "；该场次暂无可转正的等座学员"
        return {
            "ok": True, "message": message,
            "released": result.get("released"),
            "promoted": result.get("promoted"),
            "promotion_notice": result.get("notice"),
        }


def waitlist_request(learner: str, session_code: str = "S-01") -> dict[str, Any]:
    """等座学员提交预约请求；已在队列中则返回原序号，不重复排队。"""
    return submit_booking(learner, session_code, source="等座预约")


# ── 学员报名页 ───────────────────────────────────────────────────


def _session_view(session: dict[str, Any], learner: str, bookings: list[dict[str, Any]],
                  allowed: set[str], week_start: date, week_end: date) -> dict[str, Any]:
    stats = _session_stats(session, bookings)
    code = session.get("场次编号")
    hold = next((row for row in bookings
                 if row.get("学习者") == learner and row.get("场次编号") == code and _is_hold(row)), None)
    waiting = next((row for row in bookings
                    if row.get("学习者") == learner
                    and row.get("场次编号") == code
                    and row.get("status") == "等座中"
                    and not row.get("是否占位")), None)
    try:
        session_day = date.fromisoformat(str(session.get("日期")))
    except ValueError:
        session_day = None
    in_week = bool(session_day and week_start <= session_day <= week_end)
    permitted = code in allowed or hold is not None or waiting is not None
    holds_elsewhere = [row for row in bookings
                       if row.get("学习者") == learner and _is_hold(row)
                       and row.get("场次编号") != code]
    can_take = in_week and permitted and (hold is not None or stats["剩余"] > 0)

    if hold is not None:
        can_claim, claim_reason = True, "本人已占位"
    elif waiting is not None and stats["剩余"] > 0:
        can_claim, claim_reason = True, "原场已出现空位，可申请等座转正"
    elif waiting is not None:
        can_claim, claim_reason = False, "原场满员且尚未释放，等座学员暂不能领取"
    elif code == "S-01" and stats["剩余"] > 0:
        can_claim, claim_reason = True, "原场仍有空位，可直接预约"
    elif code == "S-01":
        can_claim, claim_reason = False, "原场满员，需先登记等座"
    else:
        can_claim, claim_reason = False, "非原短场" if code != "S-01" else "不可领取"

    return {
        "场次编号": code,
        "场次类型": session.get("场次类型"),
        "考核内容": session.get("考核内容"),
        "日期": session.get("日期"),
        "时间段": session.get("时间段"),
        "地点": session.get("地点"),
        "标准编号": session.get("标准编号"),
        "标准版本": session.get("标准版本"),
        "容量": stats["容量"],
        "预留新考位": stats["预留新考位"],
        "已占位": stats["已占位"],
        "剩余": stats["剩余"],
        "等座人数": stats["等座人数"],
        "本周可考": can_take,
        "在本周内": in_week,
        "在允许范围": permitted,
        "已占位本人": hold is not None,
        "等座序号": int(waiting.get("排队序号") or 0) if waiting else 0,
        "可领取原短场": can_claim if code == "S-01" else None,
        "领取说明": claim_reason,
        "可申请": (permitted and stats["剩余"] > 0 and hold is None
                   and waiting is None and not holds_elsewhere),
        "冲突说明": ("已占用其他场次，不能同时占两个" if holds_elsewhere else ""),
    }


def registration_page(learner: str, week_of: str | None = None) -> dict[str, Any]:
    reference = date.fromisoformat(week_of) if week_of else scenario_today()
    week_start, week_end = _week_bounds(reference)
    profile = _profile(learner)
    if profile is None:
        return {"ok": False, "message": f"学员 {learner} 不在学员档案中"}
    bookings = _rows(BOOKING_MODULE)
    sessions = _rows(SESSION_MODULE)
    request = next((row for row in _rows(REQUEST_MODULE)
                    if row.get("学习者") == learner), None)
    allowed = set(_split_terms(request.get("允许场次"))) if request else set()
    if request is None:
        for row in bookings:
            if (row.get("学习者") == learner
                    and (row.get("是否占位") or row.get("status") == "等座中")):
                allowed.add(row.get("场次编号"))

    session_views = [_session_view(session, learner, bookings, allowed, week_start, week_end)
                     for session in sessions]
    this_week = [row for row in session_views if row["本周可考"]]
    holds = [row for row in bookings
             if row.get("学习者") == learner and _is_hold(row)]
    waiting = [row for row in bookings
               if row.get("学习者") == learner and row.get("status") == "等座中"
               and not row.get("是否占位")]
    obligations = [row for row in _rows(OBLIGATION_MODULE) if row.get("学习者") == learner]
    ack_items = acknowledgment_records(learner=learner)["items"]
    notices = [row for row in _rows(NOTICE_MODULE) if row.get("接收人") == learner]
    credentials = [row for row in _rows(CREDENTIAL_MODULE) if row.get("学习者") == learner]
    practices = [row for row in _rows(PRACTICE_MODULE) if row.get("学习者") == learner]

    original = next((row for row in session_views if row.get("场次编号") == "S-01"), None)
    original_hold = next((row for row in bookings
                          if row.get("场次编号") == "S-01" and _is_hold(row)
                          and row.get("学习者") == learner), None)
    return {
        "ok": True,
        "learner": learner,
        "班组": profile.get("班组"),
        "原班组": profile.get("原班组"),
        "所属工艺": profile.get("所属工艺"),
        "week": {"start": week_start.isoformat(), "end": week_end.isoformat(),
                 "today": scenario_today().isoformat()},
        "sessions": session_views,
        "this_week_testable": [
            {key: row[key] for key in
             ("场次编号", "日期", "时间段", "场次类型", "本周可考", "已占位本人", "剩余")}
            for row in this_week
        ],
        "this_week_testable_count": len(this_week),
        "original_short_session": {
            "场次编号": "S-01",
            "can_claim": original["可领取原短场"] if original else None,
            "reason": original["领取说明"] if original else "",
            "remaining": original["剩余"] if original else 0,
            "waiting_position": original["等座序号"] if original else 0,
            "held_by_me": original_hold is not None,
        } if original else None,
        "holds": [{"预约编号": row.get("预约编号"), "场次编号": row.get("场次编号"),
                   "status": row.get("status"), "是否占位": row.get("是否占位")} for row in holds],
        "waitlists": [{"预约编号": row.get("预约编号"), "场次编号": row.get("场次编号"),
                       "排队序号": row.get("排队序号"), "status": row.get("status")}
                      for row in waiting],
        "makeup_request": request,
        "allowed_sessions": sorted(allowed),
        "obligations": obligations,
        "acknowledgments": ack_items,
        "notifications": notices,
        "credentials": credentials,
        "practices": practices,
        "summary": {
            "占位场次数": len(holds),
            "等座场次数": len(waiting),
            "本周实际可考场次": [row["场次编号"] for row in this_week],
            "本周实际可考场次数": len(this_week),
            "未完成学习义务": sum(1 for row in obligations if row.get("status") == "待学习"),
        },
    }


# ── 补训名单、真实补考内容、旧凭证 ──────────────────────────────


def makeup_candidates(errata_id: int | None = None) -> dict[str, Any]:
    """只列“原受影响工艺 + 尚缺新学习证明”的补训对象；已确认者明确排除。"""
    errata_rows = _rows(ERRATA_MODULE)
    if errata_id is not None:
        errata_rows = [row for row in errata_rows if row.get("id") == errata_id]
    eligible, excluded = [], []
    for errata in errata_rows:
        if not errata.get("受影响工艺"):
            continue
        for profile in _rows(PROFILE_MODULE):
            learner = profile.get("学习者")
            if profile.get("所属工艺") != errata.get("受影响工艺"):
                continue
            obligation = _obligation_for(learner, errata)
            proofs = _proof_acks(learner, errata)
            if proofs or (obligation and obligation.get("status") == "已确认"):
                excluded.append({"学习者": learner, "原因": "已有新学习证明"})
                continue
            eligible.append({
                "学习者": learner,
                "班组": profile.get("班组"),
                "所属工艺": profile.get("所属工艺"),
                "勘误编号": errata.get("勘误编号"),
                "应学条款": obligation.get("应学条款") if obligation else _join_terms(
                    _split_terms(errata.get("受影响条款"))),
                "学习义务": obligation.get("义务编号") if obligation else "",
                "安排补训": True,
            })
    return {"items": eligible, "total": len(eligible), "excluded": excluded,
            "message": "仅原受影响工艺且尚缺新学习证明的学员进入补训名单"}


def retest_content(learner: str) -> dict[str, Any]:
    """从学习签收推真实剩余补考内容，而不是照搬培训记录里的旧考核结果。"""
    profile = _profile(learner)
    if profile is None:
        return {"ok": False, "message": f"学员 {learner} 不在学员档案中"}
    obligations = [row for row in _rows(OBLIGATION_MODULE)
                   if row.get("学习者") == learner]
    pending = [row for row in obligations if row.get("status") == "待学习"]
    needs: set[str] = set()
    for row in pending:
        needs |= set(_split_terms(row.get("应学条款"))) - set(_split_terms(row.get("已确认条款")))
    practices = [row for row in _rows(PRACTICE_MODULE)
                 if row.get("学习者") == learner and row.get("status") == "已核验"]
    acks = acknowledgment_records(learner=learner)["items"]
    request = next((row for row in _rows(REQUEST_MODULE)
                    if row.get("学习者") == learner), None)
    credentials = [row for row in _rows(CREDENTIAL_MODULE) if row.get("学习者") == learner]
    if needs:
        decision, reason = "需要补考", "新版本学习义务尚未确认"
    elif any(row.get("签收状态") == "已确认" for row in acks):
        decision, reason = "无需补考", "新版本学习签收已确认，无剩余条款"
    else:
        decision, reason = "待核验", "没有可用的新版本学习签收"
    return {
        "ok": True,
        "learner": learner,
        "班组": profile.get("班组"),
        "考核内容": _join_terms(needs),
        "需要补考": bool(needs),
        "判定": decision,
        "判定依据": reason,
        "学习义务": pending,
        "签收依据": [
            {"签收单号": row.get("签收单号"), "标准版本": row.get("标准版本"),
             "版本快照": row.get("版本快照"), "确认条款": row.get("确认条款"),
             "签收状态": row.get("签收状态")}
            for row in acks
        ],
        "实践依据": [
            {"实践编号": row.get("实践编号"), "实践项目": row.get("实践项目"),
             "班组": row.get("班组"), "核验结果": row.get("核验结果")}
            for row in practices
        ],
        "允许场次": _split_terms(request.get("允许场次")) if request else [],
        "补考请求": request.get("请求编号") if request else "",
        "旧凭证": credentials,
    }


def schedule_makeup_training(errata_id: int | None = None,
                             training_date: str | None = None) -> dict[str, Any]:
    """按补训名单生成培训记录；重复执行不重复生成。"""
    candidates = makeup_candidates(errata_id)["items"]
    if not candidates:
        return {"ok": True, "created": [], "message": "没有需要安排补训的学员"}
    created, existing = [], []
    with store.transaction(TRAINING_MODULE, OBLIGATION_MODULE) as records:
        trainings = records[TRAINING_MODULE]
        for candidate in candidates:
            learner = candidate["学习者"]
            topic = f"标准勘误补训 {candidate['勘误编号']}（{candidate['应学条款']}）"
            duplicate = next((row for row in trainings
                              if row.get("培训对象") == learner
                              and row.get("培训主题") == topic), None)
            if duplicate:
                existing.append({"学习者": learner, "培训记录": duplicate.get("id")})
                continue
            content = retest_content(learner)
            record = {
                "id": _next_id(trainings),
                "status": "待培训", "pending": True, "abnormal": False,
                "培训主题": topic,
                "培训对象": learner,
                "培训讲师": "标准管理组",
                "培训内容": content.get("考核内容") or candidate["应学条款"],
                "培训时长": "4学时",
                "考核结果": "待培训",
                "培训日期": training_date or _today_iso(),
                "备注说明": (f"仅原受影响工艺且尚缺新学习证明；"
                             f"学习义务 {candidate['学习义务']}"),
            }
            trainings.append(record)
            created.append({"学习者": learner, "培训记录": record["id"],
                            "培训主题": topic})
    return {"ok": True, "created": created, "existing": existing,
            "message": f"已为 {len(created)} 名学员安排补训，已确认新学习证明者不安排"}


def credentials(group: str | None = None, learner: str | None = None) -> dict[str, Any]:
    rows = _rows(CREDENTIAL_MODULE)
    if group:
        rows = [row for row in rows if row.get("班组") == group]
    if learner:
        rows = [row for row in rows if row.get("学习者") == learner]
    profiles = {row.get("学习者"): row for row in _rows(PROFILE_MODULE)}
    items = [
        {**row,
         "是否原班组": bool(profiles.get(row.get("学习者"))
                            and profiles[row.get("学习者")].get("班组") != row.get("班组"))}
        for row in rows
    ]
    return {"items": items, "total": len(items),
            "message": "旧考核凭证按班组回查，班组为凭证签发时的原班组"}


# ── 查询 ─────────────────────────────────────────────────────────


def session_overview() -> list[dict[str, Any]]:
    bookings = _rows(BOOKING_MODULE)
    return [{**session, **_session_stats(session, bookings)}
            for session in _rows(SESSION_MODULE)]


def booking_overview(learner: str | None = None, session_code: str | None = None) -> dict[str, Any]:
    rows = _rows(BOOKING_MODULE)
    if learner:
        rows = [row for row in rows if row.get("学习者") == learner]
    if session_code:
        rows = [row for row in rows if row.get("场次编号") == session_code]
    return {"items": rows, "total": len(rows)}


def delivery_records(ack_code: str | None = None, learner: str | None = None,
                     errata: str | None = None) -> dict[str, Any]:
    rows = _rows(DELIVERY_MODULE)
    if ack_code:
        rows = [row for row in rows if row.get("签收单号") == ack_code]
    if learner:
        rows = [row for row in rows if row.get("学习者") == learner]
    if errata:
        acks = [row for row in _rows(ACK_MODULE) if row.get("来源勘误") == errata]
        codes = {row.get("签收单号") for row in acks}
        rows = [row for row in rows if row.get("签收单号") in codes]
    return {"items": rows, "total": len(rows),
            "message": "标准勘误逐人送达记录"}


def training_flow_snapshot(learner: str | None = None) -> dict[str, Any]:
    """跨模块状态快照，便于一次核对签收、义务、场次和通知。"""
    return {
        "sessions": session_overview(),
        "bookings": booking_overview(learner=learner),
        "acknowledgments": acknowledgment_records(learner=learner),
        "obligations": [row for row in _rows(OBLIGATION_MODULE)
                        if not learner or row.get("学习者") == learner],
        "makeup_requests": [row for row in _rows(REQUEST_MODULE)
                            if not learner or row.get("学习者") == learner],
        "notifications": [row for row in _rows(NOTICE_MODULE)
                          if not learner or row.get("接收人") == learner],
        "deliveries": delivery_records(learner=learner),
        "errata": _rows(ERRATA_MODULE),
        "today": _today_iso(),
    }
