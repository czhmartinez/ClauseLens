"""系统设置 · LLM provider / 运行时开关。provider 可改（管理员），app 级开关仍只读。

2026-09-02 曾把写端点整层删掉，理由是「生产从没用过」+「落盘要挂 PVC = backend 有状态」。
现在写回 PG 不落盘，第一条不成立；接 AI 网关之后模型和 team 白名单会变，第二条也失效。
所以 provider 这半边回来了，**环境变量仍是默认值**（``provider_override`` 某列 NULL = 不覆盖），
没写过覆盖表的环境行为跟以前完全一样。app 级开关（agent/OCR/法宝…）没这个需求，仍只走环境变量。

``is_external`` 不开放改：它是红线2 脱敏逻辑的信任锚，按端点的真实归属声明式地填在环境变量里。
``COMPLIANT_TIER``（哪一档算合规）同理只在环境变量。界面能改的是那一档指向哪个端点。
api_key 只回脱敏尾号，绝不回明文。
"""
from __future__ import annotations

from app.request_tracing import traced

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.audit_log import write_audit
from app.config import get_settings
from app.core import app_settings
from app.api.features import FEATURE_KEYS, FEATURE_STATES, feature_state
from app.core.llm import provider_store
from app.core.roles import Role
from app.core.tools.pkulaw import gateway_tier_for_mcp
from app.db import get_db
from app.deps import CurrentUser, require_role
from app.models import AppSetting, FormCtypeMap, FormFieldMap, ProviderOverride
from app.services.form_alignment import FLAG_ROLES as FORM_FLAG_ROLES, ROLES as FORM_FIELD_ROLES
from app.services.integration_match import known_types

router = APIRouter(prefix="/settings", tags=["settings"])

_TIER_LABEL = {
    "local": "本地（涉密/海外敏感只走这里）",
    "domestic": "国产 API（一般国内主力）",
    "frontier": "前沿 API（脱敏后/非敏感）",
    "adversarial": "对抗复核异构档（挑战者/猎人专用；未配置=同构，涉密+外部档自动回退合规端点）",
}


def _mask(key: str) -> str:
    if not key:
        return ""
    return "****" + key[-4:] if len(key) >= 4 else "****"


_OVERRIDABLE = ("base_url", "model", "api_key", "api_style", "timeout_seconds",
                "max_retries", "no_cache", "enabled", "use_gateway_key")


def _view(tier: str, db: Session | None = None) -> dict:
    p = provider_store.resolve(tier, with_key=False)
    over = provider_store.overrides_of(tier, db)
    row = db.get(ProviderOverride, tier) if db is not None else None
    return {
        "tier": tier,
        "label": _TIER_LABEL.get(tier, tier),
        "name": p.name,
        "base_url": p.base_url,
        "model": p.model,
        "api_style": p.api_style,
        "is_external": p.is_external,
        "enabled": p.enabled,
        "timeout_seconds": p.timeout_seconds,
        "max_retries": p.max_retries,
        "has_key": bool(p.api_key),
        "key_hint": _mask(p.api_key),          # 脱敏尾号；绝不回明文 key
        "no_cache": p.no_cache,
        "use_gateway_key": bool(over.get("use_gateway_key")),
        # 哪几项来自覆盖表、哪几项还是环境变量 —— 界面要能一眼看出改过什么
        "overridden": sorted(k for k in over if k in _OVERRIDABLE),
        "locked_external": tier == "local",    # 本地档 is_external 锁死 False（红线2）
        "version": row.version if row is not None else 0,
    }


@router.get("/providers")
@traced
def list_providers(db: Session = Depends(get_db), _: CurrentUser = Depends(require_role(Role.ADMIN))):
    return {"providers": [_view(t, db) for t in provider_store.TIERS]}


class ProviderPatch(BaseModel):
    """一档的覆盖值。**没送的字段不动，送 null 的字段清掉覆盖回落环境变量**。

    api_key 因此可以安全省略：界面只拿得到脱敏尾号，不填就是不改。
    """

    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    api_style: Literal["chat", "responses", "anthropic"] | None = None
    timeout_seconds: float | None = Field(default=None, gt=0, le=3600)
    max_retries: int | None = Field(default=None, ge=0, le=10)
    no_cache: bool | None = None
    enabled: bool | None = None
    use_gateway_key: bool | None = None
    expected_version: int


@router.patch("/providers/{tier}")
@traced
def patch_provider(tier: str, body: ProviderPatch, db: Session = Depends(get_db),
                   user: CurrentUser = Depends(require_role(Role.ADMIN))):
    """改一档的生效配置。全清（每项都送 null）= 完全回落环境变量。"""
    if tier not in provider_store.TIERS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"未知档位：{tier}")
    patch = body.model_dump(exclude_unset=True)
    expected_version = patch.pop("expected_version", None)
    if not patch:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="没有要改的字段")
    # 走网关时 key 由后端按当前用户取，覆盖表里那把永远用不上 —— 顺手清掉，
    # 免得界面上留着一个看起来生效、实际早已不参与的值。
    if patch.get("use_gateway_key"):
        patch["api_key"] = None

    row = db.get(ProviderOverride, tier)
    try:
        if row is None:
            if expected_version != 0:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="模型配置已被他人更新，请刷新后重试")
            db.add(ProviderOverride(tier=tier, version=1, updated_by=user.name, **patch))
        else:
            changed = db.execute(
                update(ProviderOverride)
                .where(ProviderOverride.tier == tier, ProviderOverride.version == expected_version)
                .values(**patch, updated_by=user.name, version=expected_version + 1)
            )
            if changed.rowcount != 1:
                db.rollback()
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="模型配置已被他人更新，请刷新后重试")
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="模型配置已被他人更新，请刷新后重试") from exc
    write_audit(db, kind="provider_change", action=f"patch:{tier}", user_id=user.name, ai_or_human="human",
                verdict={k: ("***" if k == "api_key" and v else v) for k, v in patch.items()})

    provider_store.reload_overrides(db)   # 否则这一次响应回的是写之前的值
    return _view(tier, db)


@router.post("/providers/{tier}/test")
@traced
def test_provider(tier: str, _: CurrentUser = Depends(require_role(Role.ADMIN))):
    """对该档生效 provider 发一个极小请求探活，返回连通性结果（不依赖敏感合同）。"""
    if tier not in provider_store.TIERS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"未知档位：{tier}")
    try:
        # resolve 也进 try：这一档若配了走网关而管理员没有统一登录映射，取 key 会抛 —— 那也是
        # 一条要如实告诉他的"连不上"，不该变成 500。
        p = provider_store.resolve(tier, get_settings())
        client = provider_store.client_for(p)
        r = client.probe()   # 探活不发真实补全：经网关会计费/进缓存/进 spend log
        return {"ok": r["ok"], "tier": tier, "model": p.model, "base_url": p.base_url, "api_style": p.api_style,
                "how": r["how"], "detail": r["detail"][:300]}
    except Exception as exc:  # noqa: BLE001 — 探活失败如实回错，不抛 500
        return {"ok": False, "tier": tier, "detail": str(exc)[:300]}


# ---- App 级开关：智能体编排 / 联网查法条 / 法宝 / OCR…（管理员可改，落 app_setting 表）----

def _pkulaw_via_gateway(s) -> bool:
    """设置页警告条用：法宝走网关，没勾「经 AI 网关取 key」开了也调不成。"""
    return gateway_tier_for_mcp(s) is not None


def _app_view(db: Session) -> dict:
    s = get_settings()
    # P-B：agent 熔断状态（只读）。agent_mode=off 时无熔断器（NoneBackend 不计）。
    circuit = None
    if s.agent_mode != "off":
        from app.core.agent.circuit_breaker import get_circuit_breaker
        circuit = get_circuit_breaker(s.agent_mode).snapshot()
    # 红线2 的那颗螺丝：涉密/海外敏感/含商业秘密到底发去哪一档，只由 COMPLIANT_TIER 决定，
    # 而它此前在界面上完全看不见 —— 管理员既核对不了、也无从向法务交代。只读展示，改仍走环境变量。
    compliant = provider_store.resolve(s.compliant_tier, with_key=False)
    versions = {key: 0 for key in app_settings.OVERRIDABLE}
    for row in db.query(AppSetting.key, AppSetting.version).all():
        versions[row.key] = row.version
    return {
        "legacy_upstream_adapter_enabled": s.legacy_upstream_adapter_enabled,
        "compliant_tier": s.compliant_tier,
        "compliant_endpoint": {"name": compliant.name, "base_url": compliant.base_url,
                               "model": compliant.model, "is_external": compliant.is_external,
                               "enabled": compliant.enabled, "has_key": bool(compliant.api_key)},
        "agent_mode": s.agent_mode,
        "agent_internal": getattr(s, "agent_internal", False),
        "agent_legal": getattr(s, "agent_legal", False),
        "law_search_enabled": s.law_search_enabled,
        "pkulaw_enabled": getattr(s, "pkulaw_enabled", False),
        "pkulaw_via_gateway": _pkulaw_via_gateway(s),
        "ocr_enabled": s.ocr_enabled,
        "text_repair_enabled": getattr(s, "text_repair_enabled", True),
        "text_restructure_enabled": getattr(s, "text_restructure_enabled", True),
        "case_search_enabled": getattr(s, "case_search_enabled", False),
        "adversarial_review": getattr(s, "adversarial_review", False),
        "semantic_gate_enabled": getattr(s, "semantic_gate_enabled", True),
        "ner_enabled": getattr(s, "ner_enabled", True),
        "ner_model_download": getattr(s, "ner_model_download", False),
        "group_entity_keywords": list(getattr(s, "group_entity_keywords", []) or []),
        "agent_circuit": circuit,
        # 哪些键是界面上改过的（其余来自环境变量）——管理员得能一眼看出"这是我改的"还是
        # "这是部署给的"，否则排查"为什么线上是这个行为"只能靠猜。
        "overridden": sorted(app_settings.active().keys()),
        "versions": versions,
        "overridable": sorted(app_settings.OVERRIDABLE.keys()),
        "agent_modes": ["off", "openai_sdk", "claude_sdk"],
        "agent_mode_label": {
            "off": "关闭（确定性流水线，默认）",
            "openai_sdk": "OpenAI Agents SDK（模型端点经分级路由）",
            "claude_sdk": "Claude Agent SDK（须 Anthropic 协议端点）",
        },
        # 功能可见性：状态 + 可选项 + 展示名（设置页渲染用；前端入口渲染走 GET /features）
        "features": {
            key: {"state": feature_state(key), **meta}
            for key, meta in FEATURE_KEYS.items()
        },
        "feature_states": list(FEATURE_STATES),
        "feature_state_label": {
            "all": "全员可用",
            "staff": "仅内部岗（管理员/法务/财务）",
            "off": "关闭",
        },
    }


@router.get("/app")
@traced
def get_app_settings(db: Session = Depends(get_db), _: CurrentUser = Depends(require_role(Role.ADMIN))):
    return _app_view(db)


class AppSettingsPatch(BaseModel):
    """运行时开关（``None`` = 这一项不改）。

    名单与 ``core/app_settings.OVERRIDABLE`` 一致，**``compliant_tier`` 不在其中** ——
    涉密/海外敏感发去哪一档是红线2 的信任锚，不接受来自网页的修改。
    """

    agent_mode: str | None = None
    agent_internal: bool | None = None
    agent_legal: bool | None = None
    law_search_enabled: bool | None = None
    pkulaw_enabled: bool | None = None
    case_search_enabled: bool | None = None
    ocr_enabled: bool | None = None
    adversarial_review: bool | None = None
    company_verify_enabled: bool | None = None
    multimodal_enabled: bool | None = None
    text_repair_enabled: bool | None = None       # 文本修复（AI 修复 OCR/错别字，数字/日期类待人工确认）
    text_restructure_enabled: bool | None = None  # 正文重构（PDF 版式打散 → LLM 还原顺序/断句，不改字）
    semantic_gate_enabled: bool | None = None     # L2 语义闸（本地嵌入，仅升档提示不改判）
    ner_enabled: bool | None = None               # L1 本地 NER（all_external 脱敏档补裸实体召回）
    ner_model_download: bool | None = None        # L1 NER 模型下载（默认关=只用已缓存模型）
    group_entity_keywords: list[str] | None = None  # 集团主体名录（判定我方买卖方向 / 收付款字段）
    # 功能可见性三档（all=全员 / staff=仅内部岗 / off=关闭）
    feature_draft: Literal["all", "staff", "off"] | None = None
    feature_compare: Literal["all", "staff", "off"] | None = None
    feature_key_info: Literal["all", "staff", "off"] | None = None
    feature_revision: Literal["all", "staff", "off"] | None = None
    feature_copilot: Literal["all", "staff", "off"] | None = None
    feature_attachments: Literal["all", "staff", "off"] | None = None
    expected_versions: dict[str, int]


@router.put("/app")
@traced
def put_app_settings(body: AppSettingsPatch, db: Session = Depends(get_db),
                     user: CurrentUser = Depends(require_role(Role.ADMIN))):
    """改运行时开关，保存即生效（本副本立刻，其他副本在它的下一个请求）。

    2026-09-02 这个端点被删过（配置只认环境变量），2026-09-08 随 provider 热改一起回来：
    法宝刚接上、agent 编排开关本身就是为了对比效果做的，每试一次都要改 deploy 仓加滚动
    重启，等于不试。环境变量仍是默认值，这张表只存覆盖。

    留痕：每次改都写审计（谁、把哪几个开关改成了什么）—— 这些开关会改变"合同内容发给谁"
    的行为面（联网检索、法宝、agent 编排），事后必须查得出是谁开的。
    """
    fields = body.model_dump(exclude_unset=True, exclude_none=True, exclude={"expected_versions"})
    if not fields:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="没有要改的字段")
    if "group_entity_keywords" in fields:
        # 名录为空等于识别不到任何集团主体（全部合同方向未知），拒绝；去空白/去重后落库
        kws = list(dict.fromkeys(k.strip() for k in fields["group_entity_keywords"] if k and k.strip()))
        if not kws or any(len(k) > 30 for k in kws):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail="集团主体名录至少保留 1 个关键字，单个关键字不超过 30 字")
        fields["group_entity_keywords"] = kws
    try:
        written = app_settings.save(db, fields, expected_versions=body.expected_versions, user=user.name)
    except app_settings.InvalidSetting as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except app_settings.VersionConflict as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    write_audit(db, kind="settings", action="patch:app", user_id=user.name,
                ai_or_human="human", verdict=dict(written))
    return _app_view(db)


# ---- 友空间审批单模板 → 合同类型对照（表单入口落地即预选类型）----

class FormCtypeIn(BaseModel):
    form_name: str = Field(min_length=1, max_length=128)
    ctype: str


def _form_ctype_list(db: Session) -> list[dict]:
    rows = db.execute(select(FormCtypeMap).order_by(FormCtypeMap.form_name)).scalars().all()
    return [{"pk_bo": r.pk_bo, "form_name": r.form_name, "ctype": r.ctype,
             "updated_by": r.updated_by, "updated_at": r.updated_at.isoformat() if r.updated_at else None}
            for r in rows]


@router.get("/form-ctypes")
@traced
def list_form_ctypes(db: Session = Depends(get_db), _: CurrentUser = Depends(require_role(Role.ADMIN))):
    return _form_ctype_list(db)


@router.put("/form-ctypes/{pk_bo}")
@traced
def put_form_ctype(pk_bo: str, body: FormCtypeIn, db: Session = Depends(get_db),
                   user: CurrentUser = Depends(require_role(Role.ADMIN))):
    """新增或改一条对照（按模板编号覆盖）。类型须是本系统已有类型。"""
    pk_bo, form_name = pk_bo.strip(), body.form_name.strip()
    if not pk_bo or len(pk_bo) > 64 or not form_name:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="审批单名称与模板编号必填")
    if body.ctype not in known_types():
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"「{body.ctype}」不是本系统的合同类型")
    row = db.get(FormCtypeMap, pk_bo)
    before = {"form_name": row.form_name, "ctype": row.ctype} if row else None
    if row is None:
        row = FormCtypeMap(pk_bo=pk_bo, form_name=form_name, ctype=body.ctype, updated_by=user.name)
        db.add(row)
    else:
        row.form_name, row.ctype, row.updated_by = form_name, body.ctype, user.name
    db.commit()
    write_audit(db, kind="settings", action="put:form_ctype", user_id=user.name, ai_or_human="human",
                verdict={"pk_bo": pk_bo, "before": before, "after": {"form_name": form_name, "ctype": body.ctype}})
    return _form_ctype_list(db)


@router.delete("/form-ctypes/{pk_bo}")
@traced
def delete_form_ctype(pk_bo: str, db: Session = Depends(get_db),
                      user: CurrentUser = Depends(require_role(Role.ADMIN))):
    row = db.get(FormCtypeMap, pk_bo)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="该审批单没有对照记录")
    before = {"form_name": row.form_name, "ctype": row.ctype}
    db.delete(row)
    db.commit()
    write_audit(db, kind="settings", action="delete:form_ctype", user_id=user.name, ai_or_human="human",
                verdict={"pk_bo": pk_bo, "before": before})
    return _form_ctype_list(db)


# ---- 友空间表单字段编码 → 三方对齐用途（表单 · 合同 · 附件对齐时从表单取哪个字段）----

class FormFieldIn(BaseModel):
    field_name: str = Field(min_length=1, max_length=64)
    role: str
    match_value: str | None = Field(default=None, max_length=64)   # 是否类用途：表示「是」的存储值


def _form_field_view(db: Session) -> dict:
    order = [*FORM_FIELD_ROLES, *FORM_FLAG_ROLES]
    rows = sorted(db.execute(select(FormFieldMap)).scalars().all(),
                  key=lambda r: (order.index(r.role) if r.role in order else len(order), r.column_code))
    return {
        "roles": [*({"key": k, "rule": no, "label": label, "flag": False} for k, (no, label, _) in FORM_FIELD_ROLES.items()),
                  *({"key": k, "rule": "", "label": label, "flag": True} for k, label in FORM_FLAG_ROLES.items())],
        "items": [{"column_code": r.column_code, "field_name": r.field_name, "role": r.role,
                   "match_value": r.match_value,
                   "updated_by": r.updated_by, "updated_at": r.updated_at.isoformat() if r.updated_at else None}
                  for r in rows],
    }


@router.get("/form-fields")
@traced
def list_form_fields(db: Session = Depends(get_db), _: CurrentUser = Depends(require_role(Role.ADMIN))):
    return _form_field_view(db)


@router.put("/form-fields/{column_code}")
@traced
def put_form_field(column_code: str, body: FormFieldIn, db: Session = Depends(get_db),
                   user: CurrentUser = Depends(require_role(Role.ADMIN))):
    """新增或改一条字段对照（按字段编码覆盖）。只影响此后从友空间接入的表单取值。"""
    code, field_name = column_code.strip(), body.field_name.strip()
    if not code or len(code) > 64 or not field_name:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="字段编码与字段名称必填")
    if body.role not in FORM_FIELD_ROLES and body.role not in FORM_FLAG_ROLES:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="请选择对齐用途")
    match_value = (body.match_value or "").strip() or None
    if body.role in FORM_FLAG_ROLES and not match_value:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="请填写表示「是」的取值")
    if body.role not in FORM_FLAG_ROLES:
        match_value = None
    row = db.get(FormFieldMap, code)
    before = {"field_name": row.field_name, "role": row.role, "match_value": row.match_value} if row else None
    if row is None:
        db.add(FormFieldMap(column_code=code, field_name=field_name, role=body.role, match_value=match_value,
                            updated_by=user.name))
    else:
        row.field_name, row.role, row.match_value, row.updated_by = field_name, body.role, match_value, user.name
    db.commit()
    write_audit(db, kind="settings", action="put:form_field", user_id=user.name, ai_or_human="human",
                verdict={"column_code": code, "before": before,
                         "after": {"field_name": field_name, "role": body.role, "match_value": match_value}})
    return _form_field_view(db)


@router.delete("/form-fields/{column_code}")
@traced
def delete_form_field(column_code: str, db: Session = Depends(get_db),
                      user: CurrentUser = Depends(require_role(Role.ADMIN))):
    row = db.get(FormFieldMap, column_code)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="该字段没有对照记录")
    before = {"field_name": row.field_name, "role": row.role}
    db.delete(row)
    db.commit()
    write_audit(db, kind="settings", action="delete:form_field", user_id=user.name, ai_or_human="human",
                verdict={"column_code": column_code, "before": before})
    return _form_field_view(db)

