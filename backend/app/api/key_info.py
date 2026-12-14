"""关键信息提炼 API（审批填报）：GET 只读缓存 + POST compute 显式提炼 + PUT 人工修订。

数据落点：``Contract.extracted_facts``（JSONType，无 schema 迁移）的
``approval_fields`` / ``summary`` / ``key_info_meta`` 三个 key；与既有抽取字段共存。
GET 永不触发 LLM（页面加载只探测状态）；提炼是显式用户动作（POST compute），
对齐分步审查「按钮触发 + 显示真实用时」口径。红线2：LLM 补抽经
``select_provider(sensitivity)``（服务层内部），涉密走合规端点。
红线3：LLM 失败/输出非法 → 服务层诚实降级（meta.note），本层如实透传不修饰。
"""
from __future__ import annotations

from app.request_tracing import traced

import time
from contextlib import contextmanager
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.audit.audit_log import write_audit
from app.core.contract_lock import ContractBusy, ContractWork, HeavyBusy, LockLost, is_contract_work_running
from app.api.features import require_feature
from app.core.access import visible_contract
from app.core.llm.router import Sensitivity
from app.core.parsing.models import ExtractedFacts
from app.db import get_db, release_conn
from app.deps import CurrentUser, assert_can_view, get_current_user
from app.models import Contract
from app.services.deadlines import build_ics, derive_deadlines
from app.services import financial_assessment
from app.services.opinion_templates import catalog as opinion_catalog
from app.services.key_info_service import (
    APPROVAL_FIELD_SCHEMAS, build_summary, family_for_ctype, format_approval_text, llm_fill_approval_fields,
)

router = APIRouter(prefix="/contracts", tags=["key-info"],
                   dependencies=[Depends(require_feature("feature_key_info"))])

# chat 注入点（测试 stub）：patch 本属性即可替代真实 LLM；None = 走 select_provider+LLMClient。
chat_override = None


class KeyInfoVersionConflict(Exception):
    """基于旧版本保存关键信息，不能覆盖后来人的修改。"""


def _save_key_info(db: Session, c: Contract, raw: dict, expected_version: int) -> None:
    """用条件 UPDATE 落审批信息；不用 Redis，跨副本也不会出现最后写入者覆盖。"""
    result = db.execute(
        update(Contract)
        .where(Contract.id == c.id, Contract.key_info_version == expected_version)
        .values(extracted_facts=raw, key_info_version=expected_version + 1)
    )
    if result.rowcount != 1:
        db.rollback()
        raise KeyInfoVersionConflict()
    db.commit()
    db.refresh(c)


def _sensitivity(value: str | None) -> Sensitivity:
    try:
        return Sensitivity(value or "")
    except ValueError:
        return Sensitivity.GENERAL


def _get_contract(db: Session, contract_id: int, user) -> Contract:
    """取合同并校验归属（决策层全局；业务岗仅本人上传，越权 404）。"""
    return visible_contract(db, contract_id, user)


def _response(db: Session, c: Contract, payload: dict, *, computed: bool) -> dict:
    operation = ((c.extracted_facts or {}).get("key_info_meta") or {}).get("operation")
    processing = ({k: operation[k] for k in ("kind", "stage", "started_at")}
                  if operation and is_contract_work_running(c.id, operation.get("token")) else None)
    opinion = financial_assessment.present(db, c) if financial_assessment.applicable(db, c) else None
    approval_text = format_approval_text(payload) if computed and not processing else ""
    if approval_text and opinion:
        if opinion["state"] in ("ready", "needs_review"):
            approval_text += f"\n\n【财务审批意见·{opinion['status']}】\n{opinion['text']}"
        else:
            approval_text += "\n\n【财务审批意见】尚未形成有效意见，请完成财务审核。"
    return {
        "contract_id": c.id,
        "filename": c.filename,
        "ctype": c.ctype,
        "sensitivity": c.sensitivity,
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "computed": computed,
        **payload,
        "approval_text": approval_text,
        "financial_opinion": opinion,
        "processing": processing,
    }


@contextmanager
def _operation(db: Session, c: Contract, kind: str, *, expected_version: int | None = None):
    """同一把合同锁覆盖字段与财务意见，进度与失效标记先落库供切页后读取。"""
    work = ContractWork(c.id)
    try:
        with work:
            db.refresh(c, with_for_update=True)
            if expected_version is not None and c.key_info_version != expected_version:
                raise KeyInfoVersionConflict()
            raw = dict(c.extracted_facts or {})
            meta = dict(raw.get("key_info_meta") or {})
            meta["operation"] = {"token": work.lock.token, "kind": kind,
                "stage": "financial_opinion" if kind == "financial" else "key_info",
                "started_at": datetime.now(timezone.utc).isoformat()}
            raw["key_info_meta"] = meta
            if raw.get("financial_assessment"):
                raw["financial_assessment"] = {**raw["financial_assessment"], "input_signature": None}
            _save_key_info(db, c, raw, c.key_info_version)
            yield work
    except (ContractBusy, LockLost) as exc:
        raise HTTPException(409, str(exc)) from exc
    except HeavyBusy as exc:
        raise HTTPException(503, str(exc)) from exc
    except KeyInfoVersionConflict as exc:
        raise HTTPException(409, "合同信息或规则已更新，请刷新后重试；本次未完成的财务意见不会沿用旧结果") from exc


def _finish_meta(raw: dict, started: float) -> None:
    meta = dict(raw.get("key_info_meta") or {})
    meta.pop("operation", None)
    meta["workflow_duration_ms"] = int((time.perf_counter() - started) * 1000)
    raw["key_info_meta"] = meta


def _generate_financial(db: Session, c: Contract, work: ContractWork, user, started: float) -> dict:
    prepared = financial_assessment.context(db, c)
    expected = c.key_info_version
    t0 = time.perf_counter()
    opinion = financial_assessment.generate(db, c, prepared)
    if not work.still_held():
        raise LockLost(c.id)
    db.expire_all()
    db.refresh(c, with_for_update=True)
    if c.key_info_version != expected or financial_assessment.context(db, c)[3] != prepared[3]:
        raise KeyInfoVersionConflict()
    raw = dict(c.extracted_facts or {})
    opinion["duration_ms"] = int((time.perf_counter() - t0) * 1000)
    raw["financial_assessment"] = opinion
    _finish_meta(raw, started)
    _save_key_info(db, c, raw, expected)
    write_audit(db, kind="contract", action="financial_opinion_compute", user_id=user.name,
                contract_id=c.id, ai_or_human="ai", verdict={"state": opinion["state"],
                "model": opinion["model"], "input_signature": opinion["input_signature"]})
    return opinion


def _deadlines_payload(c: Contract) -> list[dict]:
    """关键日期推导（1.4）：锚点取 extracted_facts 的 sign/expire_date，纯日历算术，不调 LLM。"""
    raw = c.extracted_facts or {}
    anchors = {"expire_date": raw.get("expire_date"), "sign_date": raw.get("sign_date")}
    from datetime import date as _date

    def _to_date(v):
        if isinstance(v, str):
            try:
                return _date.fromisoformat(v)
            except ValueError:
                return None
        return v if isinstance(v, _date) else None

    parsed = {k: _to_date(v) for k, v in anchors.items()}
    return [
        {"label": d.label, "absolute_date": d.absolute_date.isoformat(),
         "anchor": d.anchor.isoformat(), "direction": d.direction,
         "offset": d.offset, "unit": d.unit, "quote": d.quote}
        for d in derive_deadlines(c.full_text or "", parsed)
    ]


def _compute_and_persist(db: Session, c: Contract, *, keep_manual: list[dict] | None = None,
                         still_held=None) -> dict:
    """现算关键信息并写回 extracted_facts（approval_fields/summary/key_info_meta）。

    真实计时落 ``meta.duration_ms``（持久化在 key_info_meta，前端显示「用时」，
    对齐分步审查口径；下次 GET 缓存仍可读上次用时）。"""
    expected_version = c.key_info_version
    t0 = time.perf_counter()
    raw = dict(c.extracted_facts or {})
    facts = ExtractedFacts(**{k: v for k, v in raw.items()
                              if k not in ("approval_fields", "summary", "key_info_meta")})
    ctype, full_text, filename = c.ctype, facts.cleaned_text or c.full_text or "", c.filename
    source_sensitivity = c.sensitivity
    sensitivity = _sensitivity(c.sensitivity)
    release_conn(db)
    payload = llm_fill_approval_fields(
        ctype=ctype, facts=facts, full_text=full_text,
        sensitivity=sensitivity, filename=filename,
        chat=chat_override, keep_manual=keep_manual,
    )
    payload["meta"]["duration_ms"] = int((time.perf_counter() - t0) * 1000)
    if still_held is not None and not still_held():
        raise LockLost(c.id)
    # 模型调用期间附件可独立接入；按最新行合并审批字段，避免覆盖新附件。
    db.refresh(c, with_for_update=True)
    raw = dict(c.extracted_facts or {})
    if (c.ctype != ctype or c.sensitivity != source_sensitivity or
            (raw.get("cleaned_text") or c.full_text or "") != full_text):
        raise KeyInfoVersionConflict()
    raw["approval_fields"] = payload["fields"]
    raw["summary"] = payload["summary"]
    payload["meta"] = {**payload["meta"], "version": expected_version + 1}
    operation = (raw.get("key_info_meta") or {}).get("operation")
    if operation:
        payload["meta"]["operation"] = {**operation, "stage": "financial_opinion"}
    raw["key_info_meta"] = payload["meta"]
    _save_key_info(db, c, raw, expected_version)
    return payload


def _cached_payload(c: Contract) -> dict | None:
    """已提炼缓存（含人工修订值）；未提炼返回 None。"""
    raw = c.extracted_facts or {}
    if raw.get("approval_fields") is None:
        return None
    meta = dict(raw.get("key_info_meta") or {"ctype": c.ctype, "llm_used": False, "note": ""})
    meta["version"] = c.key_info_version
    meta.pop("operation", None)
    return {
        "fields": raw["approval_fields"],
        "summary": build_summary(raw["approval_fields"], ctype=c.ctype, filename=c.filename,
                                 facts=ExtractedFacts.model_validate(raw)),
        "meta": meta,
    }


def _uncached_payload(c: Contract) -> dict:
    """未提炼占位：fields 空、meta 只给纯代码可得信息（族/类型），不调 LLM。"""
    return {
        "fields": [],
        "summary": "",
        "meta": {"ctype": c.ctype, "family": family_for_ctype(c.ctype), "llm_used": False, "note": "", "version": c.key_info_version},
    }


@router.get("/{contract_id}/key-info")
@traced
def get_key_info(
    contract_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """读审批关键信息（**只读**，永不触发 LLM）：已提炼返回缓存（computed=true）；
    未提炼返回占位（computed=false，fields 空）——提炼走显式 ``POST …/compute``。"""
    c = _get_contract(db, contract_id, user)
    payload = _cached_payload(c)
    if payload is None:
        return _response(db, c, _uncached_payload(c), computed=False)
    return _response(db, c, payload, computed=True)


class KeyInfoCompute(BaseModel):
    refresh: bool = False   # True=重算并保留人工字段；False=复用有效结果，补齐财务审核
    # 接入页解析后直接提炼时，类型可能只在前端选定、尚未落库（以前要等内规审查才写回）。
    ctype: str | None = None


class OpinionCompute(KeyInfoCompute):
    template_id: int | None = None
    overrides: dict[str, str] | None = None
    expected_version: int | None = None


@router.get('/{contract_id}/opinion-templates')
@traced
def opinion_choices(contract_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    c = _get_contract(db, contract_id, user)
    return {**opinion_catalog(db, c.ctype), 'selection': (c.extracted_facts or {}).get('opinion_selection', {})}


@router.post("/{contract_id}/financial-opinion/compute")
@traced
def compute_financial_opinion(contract_id: int, body: OpinionCompute | None = None,
                              db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    c = _get_contract(db, contract_id, user)
    if not financial_assessment.applicable(db, c):
        raise HTTPException(422, "当前合同分类尚未配置财务审批模板")
    selection_changed = body is not None and bool(body.model_fields_set.intersection({'template_id', 'overrides'}))
    if selection_changed:
        if body.expected_version is None:
            raise HTTPException(422, '修改模板或字段时须携带当前合同信息版本，请刷新后重试')
        choices = opinion_catalog(db, c.ctype)
        selected_id = body.template_id if 'template_id' in body.model_fields_set else (c.extracted_facts or {}).get('opinion_selection', {}).get('template_id')
        selected = next((t for t in choices['templates'] if t['id'] == selected_id), None)
        if selected_id is not None and selected is None:
            raise HTTPException(422, '请选择当前分类下启用的已发布模板')
        if body.overrides and (not selected or not set(body.overrides).issubset(f['key'] for f in selected['fields'])):
            raise HTTPException(422, '修订字段必须属于所选模板')
    cached = financial_assessment.present(db, c)
    if not selection_changed and not (body and body.refresh) and cached.get("state") in ("ready", "needs_review"):
        return cached
    started = time.perf_counter()
    with _operation(db, c, "financial", expected_version=body.expected_version if body else None) as work:
        if selection_changed:
            raw = dict(c.extracted_facts or {})
            previous = raw.get('opinion_selection', {})
            overrides = body.overrides if body.overrides is not None else previous.get('overrides', {}) if previous.get('template_id') == selected_id else {}
            raw['opinion_selection'] = {'template_id': selected_id, 'overrides': overrides}
            _save_key_info(db, c, raw, c.key_info_version)
        return _generate_financial(db, c, work, user, started)


@router.post("/{contract_id}/key-info/compute")
@traced
def compute_key_info(
    contract_id: int,
    body: KeyInfoCompute | None = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """显式提炼字段并完成适用的财务审核；刷新保留人工字段并重跑两步。"""
    c = _get_contract(db, contract_id, user)
    refresh = bool(body and body.refresh)
    requested = ((body.ctype if body else None) or "").strip()
    # 类型变了，旧提炼结果的字段表与财务意见口径都不再适用，不能复用。
    ctype_changed = bool(requested) and requested != (c.ctype or "")
    if not refresh and not ctype_changed:
        cached = _cached_payload(c)
        if cached is not None and (not financial_assessment.applicable(db, c) or
                                  financial_assessment.present(db, c)["state"] in ("ready", "needs_review")):
            return _response(db, c, cached, computed=True)
    started = time.perf_counter()
    with _operation(db, c, "compute") as work:
        if ctype_changed:
            c.ctype = requested
            db.commit()
        keep = (c.extracted_facts or {}).get("approval_fields")
        if refresh or ctype_changed or keep is None:
            _compute_and_persist(db, c, keep_manual=keep, still_held=work.still_held)
        if financial_assessment.applicable(db, c):
            _generate_financial(db, c, work, user, started)
        else:
            raw = dict(c.extracted_facts or {})
            _finish_meta(raw, started)
            _save_key_info(db, c, raw, c.key_info_version)
        return _response(db, c, _cached_payload(c), computed=True)


class KeyInfoUpdate(BaseModel):
    fields: dict[str, str]
    expected_version: int


@router.put("/{contract_id}/key-info")
@traced
def update_key_info(
    contract_id: int,
    body: KeyInfoUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """人工修订关键信息：更新对应字段 value、source 置 "manual"；写审计留痕。"""
    c = _get_contract(db, contract_id, user)
    schema = APPROVAL_FIELD_SCHEMAS[family_for_ctype(c.ctype)]
    if not set(body.fields).intersection(f["key"] for f in schema):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="没有可更新的字段（key 不在当前字段表中）")
    started = time.perf_counter()
    with _operation(db, c, "save", expected_version=body.expected_version) as work:
        if (c.extracted_facts or {}).get("approval_fields") is None:
            _compute_and_persist(db, c, still_held=work.still_held)
        raw = dict(c.extracted_facts or {})
        fields = [dict(f) for f in raw["approval_fields"]]
        edited = []
        for f in fields:
            if f["key"] in body.fields:
                f["value"] = body.fields[f["key"]].strip()
                f["source"] = "manual"
                f["missing"] = not bool(f["value"])
                edited.append(f["key"])
        raw["approval_fields"] = fields
        raw["summary"] = build_summary(fields, ctype=c.ctype, filename=c.filename,
                                       facts=ExtractedFacts.model_validate(raw))
        if financial_assessment.applicable(db, c):
            raw["key_info_meta"] = {**raw["key_info_meta"], "operation": {
                **raw["key_info_meta"]["operation"], "stage": "financial_opinion"}}
        else:
            _finish_meta(raw, started)
        _save_key_info(db, c, raw, c.key_info_version)
        write_audit(db, kind="contract", action="key_info_edit", user_id=user.name,
                    contract_id=c.id, ai_or_human="human",
                    verdict={"contract_id": c.id, "edited_keys": edited})
        if financial_assessment.applicable(db, c):
            _generate_financial(db, c, work, user, started)
        return _response(db, c, _cached_payload(c), computed=True)


@router.get("/{contract_id}/deadlines")
@traced
def get_deadlines(
    contract_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """关键日期推导（1.4）：从「到期前 N 天/个月」条款推导绝对日期。

    纯代码日历算术（红线1），锚点缺失的条款不给猜测日期（宁缺不编）。
    """
    c = _get_contract(db, contract_id, user)
    return {"contract_id": c.id, "deadlines": _deadlines_payload(c)}


@router.get("/{contract_id}/deadlines.ics")
@traced
def download_deadlines_ics(
    contract_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """关键日期 .ics 日历导出（1.4）：可导入 Outlook/系统日历，当日提醒。"""
    from fastapi.responses import Response

    c = _get_contract(db, contract_id, user)
    raw = c.extracted_facts or {}
    from datetime import date as _date

    def _to_date(v):
        if isinstance(v, str):
            try:
                return _date.fromisoformat(v)
            except ValueError:
                return None
        return v if isinstance(v, _date) else None

    anchors = {"expire_date": _to_date(raw.get("expire_date")), "sign_date": _to_date(raw.get("sign_date"))}
    deadlines = derive_deadlines(c.full_text or "", anchors)
    if not deadlines:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="无可推导的关键日期（缺锚点日期或无相对日期条款）")
    ics = build_ics(deadlines, calendar_name=f"合同关键日期·{c.filename or contract_id}")
    return Response(
        content=ics.encode("utf-8"),
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="deadlines_{contract_id}.ics"'},
    )
