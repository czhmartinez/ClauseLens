"""友空间集成 API —— 统一登录（接本组织用户中心）+ 合同导入。

- ``POST /integration/review``：无状态内规审查 stub（T7.5 既有，保留不动）。
- ``POST /integration/exchange``：用户中心签的一次性 ``sso_ticket`` → 本系统 access_token。
  身份由用户中心裁定，本服务只验签（见 ``app/core/user_center.py``）。
- ``POST /integration/forms/query``：按 pkBo + pkBoins 取友空间表单（合同名称/附件/关注人）。
- ``POST /integration/forms/import``：表单按钮进来时，直接把表单附件导成待审合同
  （queryFormData → 下载 → 复用下面那条导入管线），省掉让用户再上传一遍。
- ``POST /integration/contracts/import``：跳转前导入合同（text 或 base64 文件，走既有解析管线，
  敏感度照常分级路由——红线2 不旁路），可选同步跑内规审查落 ReviewRecord。

原先这里有一套自己发明的 SSO（``/integration/sso/token`` + 本地一次性票 + 手工建
``external_user_id`` 映射），2026-08-31 整体删除，改接本组织用户中心。
"""
from __future__ import annotations

from app.request_tracing import traced

import base64
import binascii
import hashlib
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.contracts import _out, _parse_upload, _persist
from app.api.review import _gate_dict, _lock_contract, _persist_internal, _require_held, _rule_dict
from app.audit.audit_log import write_audit
from app.core import llm_key, yonyou_form
from app.core import user_center as uc
from app.core.llm.router import Sensitivity, route
from app.core.parsing.extractor import extract
from app.core.parsing.models import ExtractedFacts, ParsedDocument
from app.core.roles import Role
from app.core.security import create_access_token
from app.db import get_db
from app.deps import CurrentUser, get_chat, get_current_user, require_role
from app.models import Contract, UserAccount
from app.services.internal_review import review_internal
from app.services import form_alignment, standard_signals
from app.services.form_attachments import companions, import_companions
from app.services.integration_match import form_ctype
from app.services.review_serialization import contract_aux
from app.services.review_service import review_internal_step

router = APIRouter(prefix="/integration", tags=["integration"])

class IntegrationReviewIn(BaseModel):
    text: str
    ctype: str | None = None
    sensitivity: str = "一般国内"
    relation: str | None = None


@router.post("/review")
@traced
def integration_review(body: IntegrationReviewIn, db: Session = Depends(get_db),
                       user: CurrentUser = Depends(get_current_user), chat=Depends(get_chat)):
    """无状态内规体检：一份文本进、结论出，**不落库**（无 contract_id / review_id）。

    没有记录不等于没有痕迹 —— 这个口会真跑 LLM（花钱、按人计额度），所以留一条审计，
    否则调多少次、谁调的都查不出来。合同正文不进审计，只记长度。
    """
    facts = extract(ParsedDocument(blocks=body.text.splitlines(), source="text"))
    try:
        sens = Sensitivity(body.sensitivity)
    except ValueError:
        sens = Sensitivity.GENERAL
    internal = review_internal(db, body.ctype or "", facts, facts.full_text, relation=body.relation, sensitivity=sens, chat=chat)
    write_audit(db, kind="integration", action="stateless_review", user_id=user.name,
                ai_or_human="ai", verdict={"ctype": body.ctype, "sensitivity": sens.value,
                                           "text_len": len(body.text),
                                           "gate": internal.gate.status if internal.gate else None,
                                           "rules": len(internal.rules)})
    return {
        "matched_category": internal.matched_category,
        "internal_gate": internal.gate.status if internal.gate else None,
        "rules": [{"rule_id": r.rule_id, "name": r.name, "status": r.status.value,
                   "severity": r.severity.value, "reason": r.reason} for r in internal.rules],
        "note": "无状态契约 stub（v3 联调）；入参/出参/鉴权待与信息化部门、用友实施方确认。",
    }


# ---- 统一登录：用户中心签的一次性票 → 本系统 access_token ----------------------
#
# 这里**不实现 SSO**，只做一次转换。身份从头到尾是用户中心定的：
#
#   友空间按钮 → 用户中心 /api/yonyou/enter（换 userId、查工号、算准入）
#              → 回跳本系统 /intake?...&sso_ticket=<一次性票>
#   本系统前端 → POST /integration/exchange（把票原样递进来）
#   本系统后端 → 拿票去用户中心换 token → **本地验签** → 签一枚本系统的 access_token
#
# 2026-08-31 换掉了原先自己发明的那套（/integration/sso/token + 本地一次性票 +
# 手工建 external_user_id 映射）。理由：身份该只有一个来源；两套并存意味着两套密钥、
# 两处吊销、以及"从哪进来的人权限不一样"这种排查噩梦。


def _local_role(payload: dict) -> str:
    """用户中心 ``apps`` claim 里的角色 → 本系统角色（``core/roles.Role``）。

    用户中心那个下拉只有三档（``""``=普通用户 / ``admin`` / ``viewer``，见其 admin.html），
    角色字符串由业务系统各自解释；这里也认中文原值，将来用户中心直接配「法务」即可生效。

    命中多条授权时角色是**并集**（按部门给普通用户 + 按工号提管理员），所以先看有没有
    admin，别被列表顺序左右。认不出来的一律 ``业务`` —— 不放行，不是不管。
    """
    roles = uc.app_roles(payload)
    if "admin" in roles or Role.ADMIN.value in roles:
        return Role.ADMIN.value
    known = {r.value for r in Role}
    return next((r for r in roles if r in known), Role.BUSINESS.value)


class ExchangeIn(BaseModel):
    ticket: str
    src: Literal["wecom", "yonyou"] = "yonyou"


@router.post("/exchange")
@traced
def exchange_ticket(body: ExchangeIn, db: Session = Depends(get_db)):
    """前端持 URL 里的 ``sso_ticket`` 换本系统 access_token。

    票是一次性的，所以**必须服务端换**：让前端直接打用户中心的话，票被消费掉，
    后端就再也验不了这个人是谁了。

    账号自动建：准入名单在用户中心（友空间那侧的 ``yy_*``），能拿着有效票走到这儿的人
    就是已经被放行的人。还要求管理员在本系统手工建一遍映射的话，等于把名单维护成了两处
    —— 而这正是这次对接要消灭的东西。新账号默认「业务」角色，要调整在本系统改。
    """
    try:
        payload = uc.exchange_ticket(body.ticket, src=body.src)
    except uc.UserCenterError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail) from exc

    external_id = str(payload.get("sub") or "").strip()
    if not external_id:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="用户中心返回的身份缺少 sub")

    identity_source = body.src
    display = str(payload.get("name") or "").strip() or external_id
    user = db.execute(select(UserAccount).where(
        UserAccount.identity_source == identity_source,
        UserAccount.external_user_id == external_id,
    )).scalar_one_or_none()
    if user is None:
        # 同来源的同一人并发首次登录必须串行；同名显示账户也要串行。
        _lock_sso_provision(db, identity_source, external_id, display)
        user = db.execute(select(UserAccount).where(
            UserAccount.identity_source == identity_source,
            UserAccount.external_user_id == external_id,
        )).scalar_one_or_none()
    role = _local_role(payload)
    # 工号只做对账用（AI 网关按它记账算额度），连接键仍是 external_user_id。
    # 跟 role 一样每次登录对齐：通讯录后来把工号补上了，他下次进来这里就跟着更新。
    employee_no = str(payload.get("employee_no") or "").strip() or None
    canonical_employee_no = (
        str(payload.get("work_no") or "").strip() or None
        if identity_source == "wecom"
        else employee_no
    )
    if user is None:
        user = UserAccount(name=_unique_account_name(db, display), role=role,
                           identity_source=identity_source, external_user_id=external_id,
                           employee_no=employee_no, canonical_employee_no=canonical_employee_no)
        db.add(user)
        db.commit()
        db.refresh(user)
        write_audit(db, kind="integration", action="sso_auto_provision", user_id=user.name,
                    ai_or_human="human", verdict={"external_user_id": external_id,
                                                  "employee_no": employee_no, "src": identity_source,
                                                  "role": user.role})
    elif (user.role != role or user.employee_no != employee_no
          or user.canonical_employee_no != canonical_employee_no):
        # 角色**每次登录都跟用户中心对齐**，不是只在建号那一刻取一次：
        # 在用户中心「权限管理」给某人单独加一条 yy_user/yy_emp 授权挑「管理员」，
        # 他下次从友空间进来就是管理员；取消同理会掉回业务。名单只维护在用户中心一处。
        before, user.role = user.role, role
        before_emp, user.employee_no = user.employee_no, employee_no
        user.canonical_employee_no = canonical_employee_no
        db.commit()
        write_audit(db, kind="integration", action="sso_role_sync", user_id=user.name,
                    ai_or_human="human", verdict={"external_user_id": external_id,
                                                  "from": before, "to": role,
                                                  "employee_no_from": before_emp,
                                                  "employee_no_to": employee_no, "src": identity_source})

    # 不再在这里预热用友 token（2026-09-02）：本服务改用自己的 X-Service-Token 随时自取，
    # 不必趁登录那一刻借用户的 session token（见 core/user_center.py 的说明）。

    # 顺手在 AI 网关那边把这个人建出来（建 user、入 yonyou team、发 key），让 team 名单
    # 反映「谁有本系统权限」，而不是「谁用过 AI」。
    # **失败不阻断登录**：网关挂了、权限还没配、用户中心抖一下，都不该让人登不进来。
    # 走的也是服务令牌，不借用户那枚 session token（它在 exchange_ticket 里已经丢了）。
    llm_key.warm_on_login(external_id, src=identity_source)

    access_token = create_access_token(user.name, user.role)
    write_audit(db, kind="integration", action="sso_exchange", user_id=user.name,
                ai_or_human="human", verdict={"external_user_id": external_id})
    return {"access_token": access_token, "token_type": "bearer",
            "role": user.role, "name": user.name}


class FormQueryIn(BaseModel):
    pk_bo: str
    pk_boins: str
    app_source: str = ""


def _log_form_access(db: Session, form: dict, user: CurrentUser, pk_boins: str) -> None:
    """谁从哪张表单取了合同 —— 记一笔。

    这里**不做归属校验**（2026-09-08 拍板）。曾按"发起人 + 关注人"拦过一道，代价是
    **审批人一律 403**：准入在用户中心配的是 `yy_all:*` → 普通用户（全员可进本系统），
    而审批人既不是发起人、也未必在 `gzr_*` 关注人里 —— 正常流程里点「AI审核合同」就被
    自己拦下了。友空间没有"某人能否看某表单"的查询接口，补不出正确的放行集合。

    改按能力凭证认：``pk_boins`` 是友空间在按钮 URL 上发给这个人的实例 id（uuid），
    别人的那一串一般拿不到，所以"持有 id"本身就是授权信号，越权要先猜中 uuid。
    这条审计是那道闸拆掉之后剩下的问责手段（``/forms/import`` 另有 import_contract 一条）。
    """
    write_audit(db, kind="integration", action="form_access", user_id=user.name,
                ai_or_human="human",
                verdict={"pk_boins": pk_boins, "creator": form.get("creator"),
                         "title": form.get("title")})


@router.post("/forms/query")
@traced
def query_form(body: FormQueryIn, db: Session = Depends(get_db),
               user: CurrentUser = Depends(get_current_user)):
    """按 ``pk_bo`` + ``pk_boins`` 取友空间表单数据（合同名称 / 附件 / 关注人）。

    表单按钮跳进来时这两个 id 就在 URL 上，前端原样传回来即可。要登录；持有 ``pk_boins``
    即视为已授权，取用记审计（为什么不再做归属校验见 ``_log_form_access``）。

    **只读，不落库**：要不要把附件拉下来建成待审合同，由调用方再决定
    （走现成的 ``/integration/contracts/import``）。

    额外回一个 ``contract_filename``：挑文件的规矩（优先未签署原件）只在服务端一处，
    前端别抄一份；``None`` = 表单里没传合同。``companion_filenames`` 是解析时会一并接入附件核对的
    其余文件，与 ``/forms/import`` 实际接入的同一份清单。``form_ctype`` 是该审批单模板对照的合同类型
    （设置页维护），落地即可预选；``None`` = 未配置。
    """
    try:
        form = yonyou_form.query_form(body.pk_bo, body.pk_boins, body.app_source)
    except uc.UserCenterError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
    _log_form_access(db, form, user, body.pk_boins)
    f = yonyou_form.pick_contract_file(form["files"])
    return {**form, "contract_filename": f["name"] if f else None,
            "companion_filenames": [c["name"] for c in companions(form["files"], f)] if f else [],
            "form_ctype": form_ctype(db, body.pk_bo)}


def _unique_account_name(db: Session, display: str) -> str:
    """``user_account.name`` 有唯一约束，重名的人（同名同姓）加序号避开。

    不用友空间 userId 当账号名 —— 那串 uuid 会出现在审计日志、审查记录的署名里，
    人看不懂。真正的身份键是 ``external_user_id``。
    """
    base = display[:56] or "用友用户"
    name = base
    n = 2
    while db.execute(select(UserAccount).where(UserAccount.name == name)).scalar_one_or_none():
        name = f"{base}#{n}"
        n += 1
    return name


def _lock_sso_provision(db: Session, identity_source: str, external_id: str, display: str) -> None:
    """串行化同来源身份或同一展示名的首次建号（跨多个服务副本也有效）。"""
    if db.bind is None or db.bind.dialect.name != "postgresql":
        return
    subjects = sorted({
        f"contract-review:sso:{identity_source}:external:{external_id}",
        f"contract-review:sso:name:{display[:56] or '用友用户'}",
    })
    for subject in subjects:
        key = int.from_bytes(hashlib.sha256(subject.encode("utf-8")).digest()[:8], "big", signed=True)
        db.execute(text("select pg_advisory_xact_lock(:key)"), {"key": key})


# ---- 合同导入（跳转前由友空间后端调用，Bearer 正式 token）----

class IntegrationImportIn(BaseModel):
    text: str | None = None              # 合同纯文本（与 file_base64 二选一）
    file_base64: str | None = None       # 合同文件 base64（docx/pdf/txt，走与 /contracts/upload 一致管线）
    filename: str | None = None
    content_type: str | None = None      # 提示用（解析按 filename 后缀，与上传一致）
    ctype: str | None = None
    # None = 由本系统自动定档（只升不降：密级标识 / 本地语义闸）；传了值则以传入为准，永不降级。
    sensitivity: str | None = None
    auto_review: bool = False            # True=同步跑内规审查并落 ReviewRecord，返回 review_id
    depth: str = "初筛"                  # auto_review 的审查深度
    # 制式合同：is_standard=true 时优先用 template_code 精准匹配；未传 code 则按类型/名称自动匹配，
    # 匹配不到按非标全量审查（响应 template_auto 说明原因，不静默）。
    is_standard: bool = False
    template_code: str | None = None
    # 归属人（友空间 userId）：服务账号代用户导入时必传——合同与审查记录归属到真实使用者，
    # 否则按「业务岗只看本人上传」的读接口边界，当事人登录后会看不到自己刚导入的合同。
    # 缺省 = 归属调用者本人（兼容无服务账号、以用户 token 直调的旧接法）。
    owner_external_user_id: str | None = None
    # 同一份合同识别：友空间合同单据号（建议必传；修订版沿用同一单据号）。未传时按正文精确指纹兜底。
    biz_key: str | None = None
    # 默认：命中「已审过、可复用」的同一份合同 → 不落新合同、不重跑，contract_id/review_id 指回原合同
    # 与原审查并标 reused=true（各审批环节拿到同一份结论）。True = 强制按本次输入新建并审查。
    force_review: bool = False


def _dup_aux(db, contract_id: int) -> dict:
    """命中既有合同时的顾问字段（类型方向提示）；合同已不存在则不带。"""
    con = db.get(Contract, contract_id)
    return {"ctype_warning": contract_aux(con)["ctype_warning"]} if con is not None else {}


@router.post("/contracts/import")
@traced
def import_contract(body: IntegrationImportIn, db: Session = Depends(get_db),
                    user: CurrentUser = Depends(get_current_user), chat=Depends(get_chat)):
    if not (body.text and body.text.strip()) and not body.file_base64:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="text 与 file_base64 至少提供一个")
    # 归属人解析（见字段注释）：找不到映射就诚实报错，不静默归到服务账号
    owner_name = user.name
    owner_user = user
    if (body.owner_external_user_id or "").strip():
        if user.role != Role.ADMIN.value:
            raise HTTPException(status_code=403, detail="Delegated legacy imports require an administrator.")
        owner = db.execute(
            select(UserAccount).where(UserAccount.identity_source == "yonyou",
                                      UserAccount.external_user_id == body.owner_external_user_id.strip())
        ).scalar_one_or_none()
        if owner is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                                detail=f"未映射的友空间账号：{body.owner_external_user_id}"
                                       "（请联系管理员建立映射）")
        owner_name = owner.name
        owner_user = CurrentUser(name=owner.name, role=owner.role, id=owner.id)
    # 制式模板在解析后按「code → 类型 → 名称」解析（需要正文与类型），见下方 resolve_template
    ocr_texts: list[str] = []
    scanned_pdf = False
    if body.file_base64:
        name = body.filename or "contract"
        try:
            data = base64.b64decode(body.file_base64)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail="file_base64 不是合法的 base64") from exc
        try:
            # 复用 /contracts/upload 同款解析管线（docx/pdf/txt；.doc 拒绝；扫描件 OCR 兜底）。
            parsed = _parse_upload(name, data, ocr_fallback=True)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail=f"文档解析失败：{exc}") from exc
        if parsed.source == "pdf-ocr":
            # 扫描件 PDF：OCR 文本作正文，标注待核对（红线1：OCR 不喂确定性执行器）。
            ocr_texts = list(parsed.blocks)
            scanned_pdf = True
    else:
        parsed = ParsedDocument(blocks=body.text.splitlines(), source="text")  # type: ignore[union-attr]

    # ---- 三项自动匹配（结果与来源写进响应，调用方可复核）----
    from app.services.integration_match import resolve_ctype, resolve_sensitivity, resolve_template

    full_text = "\n".join(parsed.blocks or [])
    sensitivity_value, sensitivity_source, sensitivity_reason = \
        resolve_sensitivity(body.sensitivity, full_text)
    try:
        sens_enum = Sensitivity(sensitivity_value)
    except ValueError:
        sensitivity_value, sensitivity_source, sensitivity_reason = "一般国内", "auto_default", "档位值非法，按一般国内"
        sens_enum = Sensitivity.GENERAL

    ctype, ctype_source, ctype_reason = resolve_ctype(
        db, body.ctype, full_text, sensitivity=sens_enum)

    # 文件带制式水印 = 认定制式的信号之一：没声明制式也按正文选范本（免不免审仍由比对决定）
    watermark = standard_signals.detect_watermark(db, body.filename or "contract", data) if body.file_base64 else None
    template, template_info = resolve_template(
        db, ctype=ctype, full_text=full_text,
        is_standard=body.is_standard or bool(watermark and watermark.get("found")),
        template_code=body.template_code)
    # 显式传错 code 仍要报错（不静默降级）；自动匹配失败只回退，不阻断
    if (body.template_code or "").strip() and template is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=template_info.get("reason") or "制式模板不可用")
    template_id: int | None = template.id if template is not None else None

    from app.services.contract_dedupe import find_duplicate, find_duplicate_for, text_fingerprint

    # 按归属人的可见范围查重（服务账号代导入时，合同 uploader 是归属人）。
    # 命中可复用的同一份合同 → 不落新合同、不重跑，直接指回原合同与原审查（force_review 可跳过）。
    if not body.force_review:
        pre = find_duplicate(db, owner_user, biz_key=body.biz_key,
                             fingerprint=text_fingerprint("\n".join(parsed.blocks or [])),
                             sensitivity=sensitivity_value, ctype=ctype, template_id=template_id)
        if pre and pre["reusable"]:
            write_audit(db, kind="integration", action="import_contract", user_id=user.name,
                        contract_id=pre["contract_id"], ai_or_human="human",
                        verdict={"review_id": pre["review_id"], "reused": True, "biz_key": body.biz_key,
                                 "matched_by": pre["matched_by"], "owner": owner_name})
            return {"contract_id": pre["contract_id"], "review_id": pre["review_id"], "reused": True,
                    "duplicate": pre, "biz_key": pre["biz_key"], "gate": {"status": pre["gate_status"]},
                    "ctype": ctype, "sensitivity": sensitivity_value, "template_id": template_id,
                    **_dup_aux(db, pre["contract_id"])}

    c = _persist(db, parsed=parsed, filename=body.filename, ctype=ctype,
                 sensitivity=sensitivity_value, uploader=owner_name,
                 ocr_texts=ocr_texts, scanned_pdf=scanned_pdf, template_id=template_id,
                 biz_key=body.biz_key)
    standard_signals.record(db, c.id, {
        "watermark": watermark, "form_flag": None,
        "manual": body.is_standard or bool((body.template_code or "").strip()),
        "template_auto": template_info, "notes": standard_signals.notes(watermark, None, template_info)})
    db.refresh(c)
    duplicate = find_duplicate_for(db, c, owner_user)
    out = _out(c, duplicate=duplicate).model_dump()
    resp: dict = {"contract_id": c.id, "facts": out["facts"], "notes": out["notes"],
                  "template_id": c.template_id,
                  # 三项自动匹配的来源与理由（调用方可复核；匹配不到会说明为什么）
                  "ctype": c.ctype, "ctype_source": ctype_source, "ctype_reason": ctype_reason,
                  "sensitivity": c.sensitivity, "sensitivity_source": sensitivity_source,
                  "sensitivity_reason": sensitivity_reason,
                  "template_auto": template_info,
                  "biz_key": c.biz_key, "duplicate": duplicate, "reused": False,
                  # 类型与我方买卖方向冲突 / 集团内部关联交易提示（友空间传入、自动匹配两个来源都校验；只提示不改类型）
                  "ctype_warning": out["ctype_warning"]}

    review_id: int | None = None
    if body.auto_review:
        # 复用分步审查第一步（内规）逻辑：判定/落库与 /review/{id}/internal 完全一致。
        # 制式合同：先与模板确定性 diff——零实质偏离时预置内容免审（仅确定性执行器照跑）。
        from app.services.template_deviation import resolve_contract_template
        template, deviation, template_note = resolve_contract_template(db, c)
        facts = ExtractedFacts.model_validate(c.extracted_facts or {})
        try:
            sensitivity = Sensitivity(c.sensitivity)
        except ValueError:
            sensitivity = Sensitivity.GENERAL
        lock = _lock_contract(c.id)
        try:
            internal = review_internal_step(db, ctype=c.ctype or "", facts=facts,
                                            full_text=c.full_text or "", relation=None,
                                            sensitivity=sensitivity, internal_chat=chat, deviation=deviation)
            _require_held(lock)
            review_id = _persist_internal(db, c.id, internal, depth=body.depth,
                                          route_model=route(sensitivity).tier.value,
                                          user=owner_name,
                                          template_snapshot=deviation.snapshot(template)
                                          if (template is not None and deviation is not None) else None)
            resp.update({
                "review_id": review_id,
                "gate": _gate_dict(internal.gate),
                "internal": [_rule_dict(r) for r in internal.rules],
                "deviation": ({**deviation.to_dict(),
                               "template": {"code": template.code, "name": template.name,
                                            "version": template.version}}
                              if deviation is not None else None),
                "template_note": template_note,
                "cross_clause_hints": contract_aux(c, facts)["cross_clause_hints"],
            })
        finally:
            lock.release()
    write_audit(db, kind="integration", action="import_contract", user_id=user.name,
                contract_id=c.id, ai_or_human="human",
                verdict={"review_id": review_id, "auto_review": body.auto_review,
                         "biz_key": c.biz_key,
                         "duplicate_of": duplicate["contract_id"] if duplicate else None,
                         "sensitivity": c.sensitivity, "sensitivity_source": sensitivity_source,
                         "ctype": c.ctype, "ctype_source": ctype_source,
                         "template_id": c.template_id, "template_matched_by": template_info.get("by"),
                         "owner": owner_name,
                         "is_standard": body.is_standard, "template_code": body.template_code})
    return resp


class FormImportIn(BaseModel):
    pk_bo: str
    pk_boins: str
    app_source: str = ""
    ctype: str | None = None
    sensitivity: str = "一般国内"          # 照常走分级路由（红线2 不旁路）
    auto_review: bool = False
    depth: str = "初筛"
    is_standard: bool = False              # 制式合同：与 /contracts/import 同款两字段，原样透传
    template_code: str | None = None


@router.post("/forms/import")
@traced
def import_from_form(body: FormImportIn, db: Session = Depends(get_db),
                     user: CurrentUser = Depends(get_current_user), chat=Depends(get_chat)):
    """友空间表单按钮进来的人：合同直接从表单附件带进系统，**不用再自己上传一遍**。

    三步都在服务端：``queryFormData`` 取附件 → 下载 → 交给 ``import_contract`` 这同一条
    解析/落库管线（是调它本人，不是抄一份）。前端拿 ``contract_id`` 走既有的断点续审载入。

    ``access_token`` 全程不出后端；与 ``/forms/query`` 同口径（持 ``pk_boins`` 即放行 + 记审计）。
    """
    try:
        form = yonyou_form.query_form(body.pk_bo, body.pk_boins, body.app_source)
        _log_form_access(db, form, user, body.pk_boins)
        f = yonyou_form.pick_contract_file(form["files"])
        if f is None:
            # 表单里根本没传合同（还没上传就点了按钮）—— 这不是错误，是"没有可带的文件"。
            # 回 contract_id=null，前端照常落到手动上传那一页，别弹红条吓人。
            return {"contract_id": None, "title": form["title"], "filename": None,
                    "creator": form["creator"], "watchers": form["watchers"]}
        data = yonyou_form.download_file(f["url"])
    except uc.UserCenterError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail) from exc
    # 调用方没指定类型时按审批单模板对照预选；对照也没有，才落到 resolve_ctype 的内容判定
    mapped = None if body.ctype else form_ctype(db, body.pk_bo)
    # 表单「是否使用标准模板」选「是」= 认定制式的信号之一
    flag = form_alignment.standard_flag(db, form["raw"])
    resp = import_contract(
        IntegrationImportIn(file_base64=base64.b64encode(data).decode("ascii"),
                            filename=f["name"] or f"{form['title'] or '友空间合同'}.pdf",
                            content_type=f["content_type"] or None,
                            ctype=body.ctype or (mapped and mapped["ctype"]), sensitivity=body.sensitivity,
                            auto_review=body.auto_review, depth=body.depth,
                            is_standard=body.is_standard or (flag or {}).get("value") == "是",
                            template_code=body.template_code,
                            # 表单实例即「这份合同」：各审批环节从同一张表单进来，按它识别同一份合同、
                            # 复用同一份审查结论（见 services/contract_dedupe）。
                            biz_key=body.pk_boins),
        db=db, user=user, chat=chat)
    if mapped and "ctype_source" in resp:
        resp.update(ctype_source="form_template",
                    ctype_reason=f"友空间审批单「{mapped['form_name']}」对应「{mapped['ctype']}」")
    imported = import_companions(db, resp["contract_id"], form["files"], f, user.name)
    write_audit(db, kind="integration", action="form_attachments_import", user_id=user.name,
                contract_id=resp["contract_id"], ai_or_human="human", verdict=imported)
    # 三方对齐用的表单字段：每次从表单进来都按最新表单内容刷新（表单在提交前还会改）
    form_alignment.capture(db, resp["contract_id"], form["raw"])
    if not resp.get("reused"):
        standard_signals.add_form_flag(db, resp["contract_id"], flag)
    return {**resp, "attachments_import": imported, "title": form["title"], "filename": f["name"],
            "creator": form["creator"], "watchers": form["watchers"]}
