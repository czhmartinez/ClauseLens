"""合同接入 API（T7.1）。v1：粘贴文本；上传 docx/pdf/txt。"""
from __future__ import annotations

from app.request_tracing import traced

import json
import os
import tempfile
from app.request_tracing import TraceThreadPoolExecutor as ThreadPoolExecutor
from contextvars import ContextVar
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session, load_only

from app.config import get_settings
from app.core.access import contract_scope_conds, visible_contract
from app.core.contract_lock import ContractBusy, ContractLock
from app.core.llm.router import Sensitivity
from app.core.parsing import doc_parser, docx_parser, pdf_parser
from app.core.parsing.clause_splitter import split_clauses
from app.core.parsing.extractor import extract
from app.core.parsing.models import ExtractedFacts, ParsedDocument, TextRepair
from app.core.parsing.text_normalize import normalize_blocks
from app.core.roles import Role
from app.db import get_db, new_session_like, release_conn
from app.deps import CurrentUser, get_current_user
from app.models import AuditLog, Contract, ContractTemplate, CopilotMessage, CopilotSession, LegalRisk, ReviewRecord, RuleResult
from app.services import standard_signals
from app.services.contract_dedupe import find_duplicate, find_duplicate_for, normalize_biz_key, text_fingerprint

router = APIRouter(prefix="/contracts", tags=["contracts"])

# 数据处理事先声明（合规改造 2026-09-18）：合同含对手方主体/价格/签章/经办人个人信息等
# 第三方数据，且会按敏感度路由至 LLM 处理。处理第三方数据的合法性基础在「上传人已获得授权/
# 属履约必要」，系统不能默认承担「上传人无授权」的风险——故接入前须上传人显式确认本声明，
# 确认动作落审计哈希链留痕（谁、何时、对哪份合同、声明确认=true）。版本号用于日后修订重确认。
DATA_NOTICE_VERSION = "v1.0"
DATA_NOTICE_TEXT = (
    "我已确认：本合同含第三方（伙伴主体、法定代表人、经办人）的主体信息、价格、签章及个人信息；"
    "本人上传并提交 AI 审查已获授权或属履行该合同所必需；"
    "系统将按所选敏感度把合同文本路由至相应 LLM 处理（涉密/海外敏感仅走合规端点），"
    "并留存合同全文及审查记录；"
    "本人对所上传数据的来源合法性、授权范围及敏感度选择负责。"
)


class ContractCreate(BaseModel):
    text: str
    filename: str | None = None
    ctype: str | None = None
    sensitivity: str = "一般国内"
    # 粘贴 Word 表格的原文 HTML（可选）。后端 sanitize 白名单 → 还原表格行 blocks 给 extractor，
    # 同时把 sanitize 后的 HTML 落 Contract.original_html，让审查页 / 修订页右栏保留表格视觉。
    # R-001：仅作"事实抽取的文本预处理"，确定性执行器仍只读 full_text 纯文本。
    source_html: str | None = None
    # 制式合同标记（可选）：显式定向选择模板 id，审查时与该模板确定性 diff，预置内容内规免审。
    template_id: int | None = None
    # 业务识别号（可选）：合同编号 / 友空间单据号，用于识别同一份合同、避免重复审查。
    biz_key: str | None = None
    # 数据处理事先声明确认（合规改造）：必须为 true 才落库；确认动作写审计留痕。
    data_notice_accepted: bool = False


def _check_template(db: Session, template_id: int | None) -> int | None:
    """制式模板校验：不存在/已停用 → 422 诚实报错（创建时不拦，审查时才发现就晚了）。"""
    if template_id is None:
        return None
    t = db.get(ContractTemplate, template_id)
    if t is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"制式合同模板不存在：id={template_id}")
    if not t.is_active:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"制式合同模板「{t.name}」已停用，请改选其他模板或按非标合同审查")
    return template_id


class ContractOut(BaseModel):
    id: int
    filename: str | None
    ctype: str | None
    sensitivity: str
    n_clauses: int
    n_parties: int
    has_amounts: bool
    notes: list[str]
    # 解析内容预览用的要素摘要（主体/价税/日期/份数/保证金），供接入页右栏「解析内容预览」展示。
    facts: dict | None = None
    # 合同类型建议（方案A）：用户未指定类型时，LLM 看内容推荐最匹配类型+理由，供确认（不替人拍板）。
    suggested_ctype: str | None = None
    suggested_ctype_reason: str | None = None
    # 合同类型与我方买卖方向冲突 / 集团内部关联交易的提示（R-03，纯代码，只提示不改类型）；
    # 分别校验当前类型（用户手选 / 友空间传入）与 AI 建议类型。
    ctype_warning: str | None = None
    suggested_ctype_warning: str | None = None
    # 制式合同模板标记（None=非标合同）
    template_id: int | None = None
    # 制式认定信号（水印、表单「是否使用范本」、自动选范本结果与矛盾提示），见 services/standard_signals
    standard_signals: dict | None = None
    # 敏感度误标兜底提示（确定性检测）：密级信号强于所选档位时的强提示文案；一致/无信号为 None。
    sensitivity_warning: str | None = None
    biz_key: str | None = None
    # 已审查过的同一份合同（services/contract_dedupe.find_duplicate）；None=未命中
    duplicate: dict | None = None


def _sensitivity(value: str | None) -> Sensitivity:
    try:
        return Sensitivity(value)
    except ValueError:
        return Sensitivity.GENERAL


# 本次请求里的 OCR 截断/页范围信息：_parse_upload / _ocr_scanned_pdf 写入，_persist 取用。
# 用 ContextVar 传递而不改这两个函数的返回签名，让 integration 等直接调 _parse_upload 的入口
# 也能把「OCR 只识别了前 N 页」的告警带进合同 facts（正文里不放提示文字）。
_ocr_info_var: ContextVar[dict | None] = ContextVar("upload_ocr_info", default=None)


def _take_ocr_info() -> dict | None:
    info = _ocr_info_var.get()
    _ocr_info_var.set(None)
    return info


def _pdf_report_to_ocr_info(rep: dict) -> dict | None:
    """pdf_parser 的混排扫描页报告 → ocr_info（没有扫描页返回 None）。"""
    pages = rep.get("scan_pages") or []
    if not pages:
        return None
    skipped = rep.get("ocr_skipped_pages") or []
    return {"kind": "pdf", "mixed_pages": pages, "truncated": bool(rep.get("ocr_truncated")),
            "unavailable": bool(rep.get("ocr_unavailable")), "skipped_pages": skipped,
            "total": rep.get("total_pages") or 0, "done": len(pages) - len(skipped)}


def _apply_ocr_info(facts: ExtractedFacts, info: dict | None) -> None:
    """OCR 范围告警：结构化字段 + 一条人话 note（前端按 ocr_truncated / ocr_total_pages 告警）。"""
    if not info:
        return
    facts.ocr_truncated = bool(info.get("truncated"))                                        # type: ignore[attr-defined]
    facts.ocr_total_pages = info.get("total") if info.get("kind") == "pdf" else None         # type: ignore[attr-defined]
    total, done = info.get("total") or 0, info.get("done") or 0
    if info.get("kind") == "docx_images":
        if info.get("truncated"):
            facts.notes.append(f"文档内嵌图片共 {total} 张，仅 OCR 前 {done} 张（单次上限），其余未识别，请人工核对原件。")
        return
    mixed = info.get("mixed_pages") or []
    if mixed and info.get("unavailable"):
        facts.notes.append(f"第 {'、'.join(map(str, mixed))} 页为扫描页，但本地 OCR 不可用，该页内容未识别，请人工核对原件。")
    elif mixed:
        facts.notes.append(f"第 {'、'.join(map(str, mixed))} 页为扫描页，已本地 OCR 并入正文（可能误识别），请对照原件核对。")
    if info.get("truncated"):
        skipped = info.get("skipped_pages") or []
        tail = f"第 {'、'.join(map(str, skipped))} 页" if skipped else f"其余 {max(total - done, 0)} 页"
        facts.notes.append(f"OCR 仅识别 {done} 页（单次上限），文档共 {total} 页，{tail}未识别，审查未覆盖这部分内容，请人工核对原件。")


_UNSET = object()


@traced
def _semantic_hint(sensitivity: str, text: str):
    if not get_settings().semantic_gate_enabled:
        return None
    from app.core.parsing.semantic_gate import semantic_sensitivity_hint

    return semantic_sensitivity_hint(sensitivity, text or "")


@traced
def _suggest_for_text(text: str, sensitivity: str) -> tuple[str | None, str | None]:
    """合同类型建议（只看正文前 1500 字，纯 LLM 调用，不碰 DB，可放线程里跑）。"""
    if not (text or "").strip():
        return None, None
    from app.core.rules.ctype_match import load_ctype_index
    from app.core.rules.ctype_suggester import suggest_ctype

    candidates = list(load_ctype_index().get("unambiguous", {}).keys())
    sug = suggest_ctype(text, candidates, sensitivity=_sensitivity(sensitivity))
    return (sug.ctype, sug.reason) if sug else (None, None)


@traced
def _extract_parallel(parsed: ParsedDocument, sensitivity: str, ctype: str | None, want_suggest: bool):
    """要素抽取与语义闸、合同类型建议并发（三者互不依赖输出）：返回 (facts, 语义提示, 类型建议或 _UNSET)。

    语义闸与类型建议吃的是规范化后的正文；抽取若做了正文重构（full_text 变了），并发结果作废，
    语义闸串行重算、类型建议留给 _suggest_ctype_if_unspecified 按终稿正文补算——结果与串行完全一致。
    线程里只放无 DB 的纯计算/LLM 调用；Session 写回都在调用方主线程。
    """
    s = get_settings()
    sens = _sensitivity(sensitivity)
    want_sug = want_suggest and not ctype
    pool_size = max(0, s.upload_parallel_workers - 1)       # 主线程自己跑抽取，占一路并发
    if pool_size and (want_sug or s.semantic_gate_enabled):
        pre_text = split_clauses(normalize_blocks(
            parsed.blocks, merge_wrapped=parsed.source in ("pdf", "pdf-ocr"))[0])[0]
        from app.core.llm import provider_store

        with ThreadPoolExecutor(max_workers=pool_size) as ex:
            # 类型建议在线程里调模型：LLM 作用域（按人取网关 key）得带进线程，否则走网关的档静默失败。
            f_sug = ex.submit(provider_store.scoped(_suggest_for_text), pre_text, sensitivity) if want_sug else None
            f_sem = ex.submit(_semantic_hint, sensitivity, pre_text)
            facts = extract(parsed, use_llm=True, sensitivity=sens)
        if facts.full_text == pre_text:
            return facts, f_sem.result(), (f_sug.result() if f_sug else _UNSET)
        return facts, _semantic_hint(sensitivity, facts.full_text), _UNSET
    facts = extract(parsed, use_llm=True, sensitivity=sens)
    return facts, _semantic_hint(sensitivity, facts.full_text), _UNSET


@traced
def _persist(db, *, parsed, filename, ctype, sensitivity, uploader, ocr_texts=None,
             original_html: str | None = None, scanned_pdf: bool = False,
             template_id: int | None = None, biz_key: str | None = None,
             fingerprint_text: str | None = None, ocr_info: dict | None = None,
             prefetch_ctype_suggestion: bool = False,
             upstream_key: str | None = None, upstream_submission: dict | None = None,
             normalized_form_fields: dict | None = None) -> Contract:
    # _check_template 等前置读可能把事务开着；抽取 LLM ~10s，不能攥着连接。
    release_conn(db)
    # 接入热路径：正则优先 + LLM 补缺（涉密/海外敏感由路由硬约束走本地，红线2）。
    # 抽取与 L2 语义闸、合同类型建议并发（见 _extract_parallel），DB 写回仍在本线程。
    facts, sem, suggestion = _extract_parallel(parsed, sensitivity, ctype, prefetch_ctype_suggestion)
    taken = _take_ocr_info()          # 无论是否显式传入都清掉，避免残留到同一上下文的下一次落库
    _apply_ocr_info(facts, ocr_info if ocr_info is not None else taken)
    # 图片 OCR 文本仅作顾问信息：落 facts.ocr_texts，**不并入 full_text、不参与确定性抽取**（红线1）。
    if ocr_texts:
        facts.ocr_texts = list(ocr_texts)
        facts.notes.append(f"图片 OCR 识别到 {len(ocr_texts)} 段文字（本地 OCR），仅供人工核对，未参与确定性判定。")
    if scanned_pdf:
        facts.scanned_pdf_ocr = True   # type: ignore[attr-defined]  # 日期等确定性规则据此提示“OCR 来源请核对”
        # 扫描件 PDF：正文来自本地 OCR（可能误识别）。价税/数量表仅在列关系可严格还原时进入
        # 确定性勾稽，其余要素由 AI 抽取（涉密走本地 红线2）；每条结论仍须人工核对原文（红线1）。
        # 页数截断由上面的 _apply_ocr_info 如实告知（结构化字段 + note），正文里不放提示文字。
        facts.notes.append(
            f"扫描件 PDF：无文本层，正文为本地 OCR 识别（{len(ocr_texts or [])} 页，可能误识别）。"
            "价税/数量表仅在可可靠结构化时自动勾稽；其余要素由 AI 抽取，"
            "确定性判定结果仍须核对原文后采信（红线1）。")
    c = Contract(
        filename=filename, ctype=ctype, sensitivity=sensitivity, full_text=facts.full_text,
        original_html=original_html, template_id=template_id,
        # 指纹取原始输入（默认解析出的文本块）而非 full_text：PDF 正文经 LLM 重构，两次上传可能不同
        biz_key=normalize_biz_key(biz_key),
        text_sha256=text_fingerprint(fingerprint_text if fingerprint_text is not None else "\n".join(parsed.blocks or [])),
        clauses=[cl.model_dump() for cl in facts.raw_clauses],
        extracted_facts=facts.model_dump(mode="json"), uploader=uploader,
    )
    # 敏感度误标兜底（确定性关键词，红线1 同源）：密级信号强于所选档位时强提示——只提示不改判，
    # 提示落 notes 持久化（审查页/历史可见），并透出 ContractOut.sensitivity_warning 供前端醒目展示。
    from app.core.parsing.sensitivity_hint import sensitivity_warning

    c._sensitivity_warning = sensitivity_warning(sensitivity, facts.full_text or "")  # type: ignore[attr-defined]
    # L2 语义闸（§3.1 落地）：L0 正则之外的灰色地带补强——本地嵌入（红线2 不出境）+质心分类，
    # 只在「语义判别严格严于所选档位」时追加升档提示；只升档不降档（业务拍板权在人）。
    # 置信不足/嵌入不可用 → 返回 None 静默降级回 L0，不挡主流程。涉密场景同样本地，零外部调用。
    if sem is not None and sem.suggested_upgrade:
        sem_note = f"🧠 语义复核（L2）：{sem.reason}（{sem.backend} 本地判别，仅供人工复核档位，不自动改判）"
        c._sensitivity_warning = (  # type: ignore[attr-defined]
            (c._sensitivity_warning + "\n" if c._sensitivity_warning else "") + sem_note)  # type: ignore[attr-defined]
    if c._sensitivity_warning:  # type: ignore[attr-defined]
        facts.notes.append(c._sensitivity_warning)  # type: ignore[attr-defined]
        c.extracted_facts = facts.model_dump(mode="json")
    c.upstream_key = upstream_key
    c.upstream_submission = upstream_submission
    if normalized_form_fields is not None:
        c.extracted_facts = {**(c.extracted_facts or {}), "form_fields": normalized_form_fields}
    db.add(c)
    db.commit()
    db.refresh(c)
    c._facts = facts  # type: ignore[attr-defined]
    if suggestion is not _UNSET:
        c._suggest_result = suggestion  # type: ignore[attr-defined]
    return c


def _facts_summary(f) -> dict:
    """要素摘要（解析内容预览）：只取展示用字段，原始全量仍在 extracted_facts。"""
    repairs = getattr(f, "text_repairs", None) or []
    return {
        "parties": [
            {"role": p.role, "name": p.name, "tax_id": p.tax_id, "legal_rep": p.legal_rep}
            for p in f.parties
        ],
        "amounts": f.amounts.model_dump() if f.amounts else None,
        "sign_date": f.sign_date.isoformat() if f.sign_date else None,
        "expire_date": f.expire_date.isoformat() if f.expire_date else None,
        "copies": f.copies.model_dump() if f.copies else None,
        "deposit_ratio": f.deposit_ratio,
        "ocr_texts": list(f.ocr_texts),
        # 文本修复（AI 修复 OCR/错别字）：逐点可核对；cleaned 标记修复后全文是否已生效
        # （全文太大摘要不带，审查链路服务端自取 cleaned_text 优先）。
        "text_repairs": [r.model_dump() for r in repairs],
        "cleaned": bool(getattr(f, "cleaned_text", None)),
        # OCR 范围告警（前端按这两个键提示「只识别了前 N 页」）：截断时正文不含任何提示文字
        "ocr_truncated": bool(getattr(f, "ocr_truncated", False)),
        "ocr_total_pages": getattr(f, "ocr_total_pages", None),
    }


def _suggest_ctype_if_unspecified(c: Contract, ctype: str | None, sensitivity: str) -> tuple[str | None, str | None]:
    """用户未指定类型时给 LLM 建议（方案A）。指定了 / 无正文 / 失败 → (None, None) 不阻塞。"""
    if ctype:  # 用户已选类型，不越俎代庖
        return None, None
    pre = getattr(c, "_suggest_result", None)      # _persist 已与抽取并发算好（正文未被重构改动时）
    if pre is not None:
        return pre
    return _suggest_for_text(c.full_text, sensitivity)


def _out(c: Contract, suggested_ctype: str | None = None, suggested_ctype_reason: str | None = None,
         duplicate: dict | None = None) -> ContractOut:
    f = c._facts  # type: ignore[attr-defined]
    from app.core.parsing.party_direction import check_ctype_direction, resolve_party_direction

    direction = resolve_party_direction(f, getattr(f, "cleaned_text", None) or c.full_text or "")
    return ContractOut(id=c.id, filename=c.filename, ctype=c.ctype, sensitivity=c.sensitivity,
                       n_clauses=len(f.raw_clauses), n_parties=len(f.parties),
                       has_amounts=f.amounts is not None, notes=f.notes, facts=_facts_summary(f),
                       suggested_ctype=suggested_ctype, suggested_ctype_reason=suggested_ctype_reason,
                       ctype_warning=check_ctype_direction(c.ctype, direction),
                       suggested_ctype_warning=(check_ctype_direction(suggested_ctype, direction)
                                                if suggested_ctype != c.ctype else None),
                       template_id=c.template_id,
                       standard_signals=(c.extracted_facts or {}).get("standard_signals"),
                       sensitivity_warning=getattr(c, "_sensitivity_warning", None),
                       biz_key=c.biz_key, duplicate=duplicate)


def _upload_limit_bytes() -> int:
    return get_settings().max_upload_mb * 1024 * 1024


def enforce_upload_limit(data: bytes) -> bytes:
    """强制原始文件体积上限，供 multipart 与集成 base64 两条入口共用。"""
    limit = _upload_limit_bytes()
    if len(data) > limit:
        raise HTTPException(
            # 字面量而非 status 常量：starlette 把 HTTP_413_REQUEST_ENTITY_TOO_LARGE
            # 改名成 HTTP_413_CONTENT_TOO_LARGE 并弃用旧名，用字面量跨版本都对。
            status_code=413,
            detail=f"文件过大（{len(data) / 1024 / 1024:.1f} MB），单个文件上限 "
                   f"{get_settings().max_upload_mb} MB。请压缩、拆分后分批上传，或降低扫描分辨率。",
        )
    return data


def read_upload(file: UploadFile) -> bytes:
    """读取上传文件并强制体积上限（settings.max_upload_mb）。

    校验焊在应用侧而非网关：nginx / traefik / 直连三种入口行为一致，换部署形态不会静默失守。
    超限返回 413 + 中文 detail（前端 describeErr 直接透传给用户），而不是让 50MB 文件
    先进内存再在 OCR 阶段把进程拖垮。

    ⚠️ 这里仍是全量 read()——体积上限就是内存护栏，调大 max_upload_mb 前先算内存
    （单个扫描件请求峰值 ≈ 文件大小 + 渲染页图 + RapidOCR 常驻，见 config 注释）。
    """
    return enforce_upload_limit(file.file.read())


@traced
def _ocr_scanned_pdf(tmp_path: str) -> list[str]:
    """扫描件 PDF OCR 兜底（P1.4）：本地 RapidOCR 逐页识别。不可用/无字 → 空列表。

    页数上限截断信息（truncated / 总页数）写入 ContextVar，由 _persist 落到 facts；正文只含识别文字。
    页数上限用 ``ocr_max_pages``（不是 docx 内嵌图片张数上限 ``ocr_max_images``，两者语义无关）。
    """
    from app.core.ocr import get_ocr_engine, ocr_pdf_pages

    info: dict = {}
    texts = ocr_pdf_pages(tmp_path, get_ocr_engine(get_settings()),
                          max_pages=get_settings().ocr_max_pages, info=info)
    if info:
        _ocr_info_var.set({"kind": "pdf", "truncated": info["truncated"],
                           "total": info["total_pages"], "done": info["ocr_pages"]})
    return texts


@traced
def _ocr_docx(data: bytes) -> tuple[list[str], dict | None]:
    """docx 内嵌图片 OCR：返回 (文本, ocr_info)。先滤小图再封顶，超出部分如实告警而非静默丢弃。"""
    from app.core.ocr import get_ocr_engine, ocr_docx_images

    s = get_settings()
    info: dict = {}
    texts = ocr_docx_images(data, get_ocr_engine(s), min_bytes=s.ocr_min_image_bytes,
                            max_images=s.ocr_max_images, info=info)
    if not info:
        return texts, None
    return texts, {"kind": "docx_images", "truncated": info["truncated"],
                   "total": info["total_images"], "done": info["ocr_images"]}


@traced
def _parse_upload(name: str, data: bytes, *, ocr_fallback: bool = False, report: dict | None = None) -> ParsedDocument:
    """写入临时文件→关闭→解析（Windows 安全：避免文件被独占锁）。

    ``ocr_fallback=True``（仅 /parse 轻量端点）：扫描件 PDF 无文本层时用本地 OCR 文本
    作为 blocks 返回（供 LLM 阅读）；调用方须在 notes 标注"OCR·待核对"。
    落库路径（/upload）对扫描件同样以 OCR 文本作正文（source=pdf-ocr）；其中价税/数量表
    只有在字段与列关系可靠还原时才进入确定性勾稽，其他要素走 LLM 抽取并标注人工核对（红线1）。

    ``report``：传入 dict 时接收 pdf_parser 的混排扫描页 OCR 报告（跨线程的调用方用它代替 ContextVar）。
    """
    suffix = Path(name).suffix.lower()
    if suffix == ".doc":
        return doc_parser.parse_bytes(data)
    fd, tmp_path = tempfile.mkstemp(suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as tmp:
            tmp.write(data)
        if suffix == ".docx":
            return docx_parser.parse(tmp_path)
        if suffix == ".pdf":
            rep = report if report is not None else {}
            try:
                parsed = pdf_parser.parse(tmp_path, report=rep)
                _ocr_info_var.set(_pdf_report_to_ocr_info(rep))     # 混排扫描页的 OCR 情况
                return parsed
            except pdf_parser.PdfNoTextLayerError:
                if not ocr_fallback:
                    raise
                ocr_texts = _ocr_scanned_pdf(tmp_path)
                if not ocr_texts:
                    raise pdf_parser.PdfNoTextLayerError(
                        "PDF 无文本层（疑似扫描件），且本地 OCR 不可用或未识别到文字："
                        "请粘贴文本，或上传含文本层 / 更清晰的文件。"
                    )
                return ParsedDocument(blocks=ocr_texts, source="pdf-ocr")
        return ParsedDocument(blocks=data.decode("utf-8", errors="ignore").splitlines(), source="text")
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def _require_data_notice(accepted: bool) -> None:
    """事先声明门：未确认数据处理声明 → 422 拒绝落库（系统不替上传人默认承担授权责任）。"""
    if not accepted:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="须先阅读并确认《数据处理与授权声明》后方可上传合同（data_notice_accepted=true）。"
                   f"声明全文见 GET /contracts/data-notice（版本 {DATA_NOTICE_VERSION}）。")


def _record_data_notice(db: Session, *, contract_id: int, user_name: str, sensitivity: str) -> None:
    """把「已确认数据处理声明」落审计哈希链（谁/何时/哪份合同/所选档位），供事后追溯授权确认。"""
    from app.audit.audit_log import write_audit

    write_audit(db, kind="contract", action="data_notice_accepted", user_id=user_name,
                contract_id=contract_id, ai_or_human="human",
                verdict={"data_notice_accepted": True, "notice_version": DATA_NOTICE_VERSION,
                         "sensitivity": sensitivity})


@router.get("/data-notice")
@traced
def get_data_notice():
    """返回数据处理事先声明全文与版本（前端接入页展示 + 上传前必须确认）。无需鉴权（公开声明）。"""
    return {"version": DATA_NOTICE_VERSION, "text": DATA_NOTICE_TEXT}


def _reuse_existing(db: Session, user: CurrentUser, *, fingerprint_text: str, biz_key: str | None,
                    ctype: str | None, sensitivity: str, template_id: int | None) -> ContractOut | None:
    """落库前查重：命中已审过、可复用的同一份合同 → 返回原合同（不新建、不再抽取）。

    各审批环节因此落在同一个 contract_id 上，后续审查走 review.py「同一合同复用」机制，
    所有审批人看到同一份结论。新修订版 / 有差异（敏感度、类型、模板、规则库更新）→ None，照常新建审查。
    """
    dup = find_duplicate(db, user, biz_key=biz_key, fingerprint=text_fingerprint(fingerprint_text),
                         sensitivity=sensitivity, ctype=ctype, template_id=template_id)
    if not dup or not dup["reusable"]:
        return None
    prev = db.get(Contract, dup["contract_id"])
    if biz_key and not prev.biz_key:   # 内容兜底命中的旧合同补上本次提供的编号，下次按编号直接识别
        prev.biz_key = normalize_biz_key(biz_key)
        dup["biz_key"] = prev.biz_key
        db.commit()
    from app.audit.audit_log import write_audit

    write_audit(db, kind="contract", action="contract_reused", user_id=user.name, contract_id=prev.id,
                ai_or_human="human",
                verdict={"review_id": dup["review_id"], "matched_by": dup["matched_by"], "kind": dup["kind"]})
    prev._facts = ExtractedFacts.model_validate(prev.extracted_facts or {})  # type: ignore[attr-defined]
    return _out(prev, duplicate=dup)


@router.post("", response_model=ContractOut)
@traced
def create_contract(body: ContractCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    if not body.text.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="text 不能为空")
    _require_data_notice(body.data_notice_accepted)
    # 粘贴 HTML（带表格）→ sanitize + 还原为「角色：名称」blocks 让正则配对表格抽到；
    # 同时把 sanitize 后的 HTML 落 c.original_html，跨页透传给审查页/修订页右栏渲染。
    sanitized_html: str | None = None
    if body.source_html and body.source_html.strip():
        from app.core.parsing.html_table import merge_pasted_blocks, html_to_tables, sanitize_html
        sanitized_html = sanitize_html(body.source_html) or None
        if sanitized_html:
            blocks = merge_pasted_blocks(sanitized_html, body.text)
            parsed = ParsedDocument(blocks=blocks, tables=html_to_tables(sanitized_html), source="text+html")
        else:
            parsed = ParsedDocument(blocks=body.text.splitlines(), source="text")
    else:
        parsed = ParsedDocument(blocks=body.text.splitlines(), source="text")
    tid = _check_template(db, body.template_id)
    reused = _reuse_existing(db, user, fingerprint_text=body.text, biz_key=body.biz_key, ctype=body.ctype,
                             sensitivity=body.sensitivity, template_id=tid)
    if reused is not None:
        _record_data_notice(db, contract_id=reused.id, user_name=user.name, sensitivity=body.sensitivity)
        return reused
    c = _persist(db, parsed=parsed, filename=body.filename, ctype=body.ctype,
                 sensitivity=body.sensitivity, uploader=user.name,
                 original_html=sanitized_html,
                 template_id=tid, biz_key=body.biz_key,
                 fingerprint_text=body.text)
    _record_data_notice(db, contract_id=c.id, user_name=user.name, sensitivity=body.sensitivity)
    sug, sug_reason = _suggest_ctype_if_unspecified(c, body.ctype, body.sensitivity)
    return _out(c, sug, sug_reason, find_duplicate_for(db, c, user))


@router.post("/upload", response_model=ContractOut)
@traced
def upload_contract(file: UploadFile = File(...), ctype: str | None = None, sensitivity: str = "一般国内",
                    template_id: int | None = None, biz_key: str | None = None,
                    data_notice_accepted: bool = False,
                    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _require_data_notice(data_notice_accepted)
    name = file.filename or "contract"
    data = read_upload(file)
    scanned_pdf_ocr: list[str] = []     # 扫描件 PDF 的 OCR 文本（作正文 blocks，source=pdf-ocr 可溯源；判定结果须人工核对 红线1）
    ocr_info: dict | None = None        # OCR 范围告警（页数上限截断 / 混排扫描页），落 facts 不进正文
    try:
        parsed = _parse_upload(name, data)
        ocr_info = _take_ocr_info()
    except pdf_parser.PdfNoTextLayerError:
        # P1.4 扫描件兜底：无文本层 PDF → 本地 OCR。OCR 文本作正文 blocks（source=pdf-ocr 可溯源），
        # 接入 LLM 抽取要素供人工核对；确定性执行器只认"抽取值"且 notes 强制标注待核对（红线1）。
        suffix = Path(name).suffix.lower()
        fd, tmp_path = tempfile.mkstemp(suffix=suffix)
        try:
            with os.fdopen(fd, "wb") as tmp:
                tmp.write(data)
            scanned_pdf_ocr = _ocr_scanned_pdf(tmp_path)
            ocr_info = _take_ocr_info()
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        if not scanned_pdf_ocr:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail="PDF 无文本层（疑似扫描件），且本地 OCR 不可用或未识别到文字："
                                       "请粘贴文本，或上传含文本层 / 更清晰的文件。")
        parsed = ParsedDocument(blocks=scanned_pdf_ocr, source="pdf-ocr")
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 解析失败返回 4xx（带 CORS 头），而非裸 500
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"文档解析失败：{exc}") from exc
    # 图片 OCR（仅 docx，本地 RapidOCR/PP-OCR）：解包内嵌图片识别文字 → 顾问信息（红线1/2，见 _persist/core.ocr）。
    ocr_texts: list[str] = list(scanned_pdf_ocr)
    if name.lower().endswith(".docx"):
        ocr_texts, ocr_info = _ocr_docx(data)
    tid = _check_template(db, template_id)
    # 制式认定信号：文件带制式水印而使用者没勾选制式时，按正文自动选范本（免不免审仍由比对决定）
    auto_tid, signals = standard_signals.for_upload(db, filename=name, data=data, parsed=parsed,
                                                    ctype=ctype, manual=tid is not None)
    tid = tid or auto_tid
    reused = _reuse_existing(db, user, fingerprint_text="\n".join(parsed.blocks or []), biz_key=biz_key,
                             ctype=ctype, sensitivity=sensitivity, template_id=tid)
    if reused is not None:
        _record_data_notice(db, contract_id=reused.id, user_name=user.name, sensitivity=sensitivity)
        return reused
    c = _persist(db, parsed=parsed, filename=name, ctype=ctype, sensitivity=sensitivity,
                 uploader=user.name, ocr_texts=ocr_texts, scanned_pdf=bool(scanned_pdf_ocr),
                 template_id=tid, biz_key=biz_key, ocr_info=ocr_info, prefetch_ctype_suggestion=True)
    standard_signals.record(db, c.id, signals)
    db.refresh(c)
    _record_data_notice(db, contract_id=c.id, user_name=user.name, sensitivity=sensitivity)
    sug, sug_reason = _suggest_ctype_if_unspecified(c, ctype, sensitivity)
    return _out(c, sug, sug_reason, find_duplicate_for(db, c, user))


@router.post("/upload/stream")
@traced
async def upload_stream(file: UploadFile = File(...), ctype: str | None = None, sensitivity: str = "一般国内",
                        template_id: int | None = None, biz_key: str | None = None,
                        data_notice_accepted: bool = False,
                        db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """扫描件 PDF 导入的流式端点：OCR 逐页上报真实进度（SSE），末尾推完整合同。

    前端导入扫描件时用本端点替代 /upload——OCR 期间页面可显示「OCR 第 X/N 页」**真实进度**
    （不编造百分比，done/total = 已识别页数 / 渲染出的总页数）。普通 PDF/docx（无需扫描件 OCR）
    则无 ocr 事件、直接推 result。

    SSE 事件：
      {"phase":"ocr","done":int,"total":int,"total_pages":int}  # 每页 OCR 完成（total_pages=文档总页数）
      {"phase":"error","detail":str}                # 解析/OCR 失败（诚实报错，不装成功）
      {"phase":"result","contract":ContractOut}     # 落库完成，前端据此建 staged
    """
    _require_data_notice(data_notice_accepted)
    name = file.filename or "contract"
    # 流式端点也必须走同一入口护栏；直接 read() 会绕过 MAX_UPLOAD_MB，
    # 大扫描件会在 OCR 前先撑满 Pod 内存。
    data = read_upload(file)

    def _sse(obj: dict) -> str:
        return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"

    def gen():
        scanned_pdf_ocr: list[str] = []
        parsed = None
        ocr_info: dict | None = None
        pdf_report: dict = {}       # 生成器每次 next 可能换线程，不能靠 ContextVar 传，显式带着
        try:
            parsed = _parse_upload(name, data, report=pdf_report)
            ocr_info = _pdf_report_to_ocr_info(pdf_report)
        except pdf_parser.PdfNoTextLayerError:
            # 扫描件：逐页 OCR 流式进度
            from app.core.ocr import get_ocr_engine, iter_ocr_pdf_pages

            suffix = Path(name).suffix.lower()
            fd, tmp_path = tempfile.mkstemp(suffix=suffix)
            try:
                with os.fdopen(fd, "wb") as tmp:
                    tmp.write(data)
                settings = get_settings()
                engine = get_ocr_engine(settings)
                for ev in iter_ocr_pdf_pages(tmp_path, engine, max_pages=settings.ocr_max_pages):
                    if ev["phase"] == "ocr":
                        yield _sse({"phase": "ocr", "done": ev["done"], "total": ev["total"],
                                    "total_pages": ev["total_pages"]})
                    else:
                        scanned_pdf_ocr = ev["texts"]
                        ocr_info = {"kind": "pdf", "truncated": ev["truncated"],
                                    "total": ev["total_pages"], "done": ev["ocr_pages"]}
            finally:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            if not scanned_pdf_ocr:
                yield _sse({"phase": "error",
                            "detail": "PDF 无文本层（疑似扫描件），且本地 OCR 不可用或未识别到文字："
                                      "请粘贴文本，或上传含文本层 / 更清晰的文件。"})
                return
            parsed = ParsedDocument(blocks=scanned_pdf_ocr, source="pdf-ocr")
        except ValueError as exc:
            yield _sse({"phase": "error", "detail": str(exc)})
            return
        except Exception as exc:  # noqa: BLE001 - 解析失败诚实报错（带 CORS 头），非裸 500
            yield _sse({"phase": "error", "detail": f"文档解析失败：{exc}"})
            return

        # 图片 OCR（仅 docx）：数量通常少、同步快速；完成后统一返回（PDF 扫描件才是进度主角）。
        ocr_texts = list(scanned_pdf_ocr)
        if name.lower().endswith(".docx"):
            ocr_texts, ocr_info = _ocr_docx(data)
        # 自己开会话落库：SSE 的 body 在请求级会话清理之后才被消费（同 review 的分步流）。
        with new_session_like(db) as sdb:
            tid = _check_template(sdb, template_id)
            auto_tid, signals = standard_signals.for_upload(sdb, filename=name, data=data, parsed=parsed,
                                                            ctype=ctype, manual=tid is not None)
            tid = tid or auto_tid
            reused = _reuse_existing(sdb, user, fingerprint_text="\n".join(parsed.blocks or []), biz_key=biz_key,
                                     ctype=ctype, sensitivity=sensitivity, template_id=tid)
            if reused is not None:
                _record_data_notice(sdb, contract_id=reused.id, user_name=user.name, sensitivity=sensitivity)
                payload = reused.model_dump(mode="json")
            else:
                c = _persist(sdb, parsed=parsed, filename=name, ctype=ctype, sensitivity=sensitivity,
                             uploader=user.name, ocr_texts=ocr_texts, scanned_pdf=bool(scanned_pdf_ocr),
                             template_id=tid, biz_key=biz_key, ocr_info=ocr_info, prefetch_ctype_suggestion=True)
                standard_signals.record(sdb, c.id, signals)
                sdb.refresh(c)
                _record_data_notice(sdb, contract_id=c.id, user_name=user.name, sensitivity=sensitivity)
                sug, sug_reason = _suggest_ctype_if_unspecified(c, ctype, sensitivity)
                payload = _out(c, sug, sug_reason, find_duplicate_for(sdb, c, user)).model_dump(mode="json")
        yield _sse({"phase": "result", "contract": payload})

    return StreamingResponse(gen(), media_type="text/event-stream")


@router.post("/parse")
@traced
def parse_file(file: UploadFile = File(...), _: CurrentUser = Depends(get_current_user)):
    """轻量解析：上传 docx/pdf/txt → 返回纯文本（不落库）。供起草页的模板/意见上传用。

    扫描件 PDF（P1.4）与带内嵌图片 docx：走本地 OCR 兜底返回识别文本（LLM 阅读友好），调用方据此提示"待核对"。
    """
    name = file.filename or "file"
    data = read_upload(file)
    try:
        parsed = _parse_upload(name, data, ocr_fallback=True)
    except (pdf_parser.PdfNoTextLayerError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"文档解析失败：{exc}") from exc
    text = extract(parsed).full_text
    ocr_flag = parsed.source == "pdf-ocr"
    truncated_images = False
    if name.lower().endswith(".docx"):
        docx_ocr, docx_info = _ocr_docx(data)
        if docx_info and docx_info["truncated"]:
            truncated_images = True
        if docx_ocr:
            ocr_block = "\n\n【内嵌图片 OCR 识别内容（待核对）】\n" + "\n".join(docx_ocr)
            text = (text + ocr_block) if text.strip() else "\n".join(docx_ocr)
            ocr_flag = True
    out: dict = {"filename": name, "text": text}
    if ocr_flag:
        out["ocr"] = True   # 提示前端：含 OCR 文本，待人工核对
    if truncated_images:
        out["ocr_truncated"] = True   # 内嵌图片超过 OCR 上限，部分未识别
    return out


@router.get("")
@traced
def list_contracts(
    incomplete: bool = Query(False, description="只列未完成（解析/内规阶段，可断点续审）"),
    limit: int = Query(100, ge=1, le=200),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """合同会话列表（断点续审用）：每个合同派生审查阶段 + 最新 review_id。

    可见范围：决策层（管理员/法务/财务）全局；业务岗只看本人上传（见 core/access.py）。
    阶段：解析（仅 Contract，无 ReviewRecord）→ 内规（有 ReviewRecord，未跑常法）→ 常法（已有 LegalRisk）。
    `incomplete=true` 只返回"解析/内规"阶段（未完成、可继续）。纯读库，不触达执行器/路由/grounding。
    """
    # 只取渲染要用的列：全文动辄几十 KB，500 行全读回来只为显示文件名和阶段。
    contracts = db.execute(
        select(Contract)
        .options(load_only(Contract.id, Contract.filename, Contract.ctype,
                           Contract.sensitivity, Contract.created_at))
        .where(*contract_scope_conds(user))
        .order_by(Contract.created_at.desc(), Contract.id.desc()).limit(500)
    ).scalars().all()
    # 每合同最新 ReviewRecord（聚合，避免 N+1）+ 有常法的 review 集合
    latest = dict(db.execute(
        select(ReviewRecord.contract_id, func.max(ReviewRecord.id)).group_by(ReviewRecord.contract_id)
    ).all())
    legal_ids = set(db.execute(select(LegalRisk.review_id).distinct()).scalars().all())
    items = []
    for c in contracts:
        rid = latest.get(c.id)
        stage = "解析" if rid is None else ("常法" if rid in legal_ids else "内规")
        if incomplete and stage == "常法":
            continue
        items.append({
            "contract_id": c.id, "filename": c.filename, "ctype": c.ctype,
            "sensitivity": c.sensitivity, "stage": stage, "review_id": rid,
            "created_at": c.created_at.isoformat() if c.created_at else None,
        })
        if len(items) >= limit:
            break
    return {"items": items}


@router.get("/{contract_id}")
@traced
def get_contract(contract_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    c = visible_contract(db, contract_id, user)
    return {"id": c.id, "filename": c.filename, "ctype": c.ctype, "sensitivity": c.sensitivity,
            "full_text": c.full_text, "original_html": c.original_html,
            "template_id": c.template_id, "biz_key": c.biz_key,
            "clauses": c.clauses, "extracted_facts": c.extracted_facts}


# ---- 签约背景（反馈 4，产品决策拍板允许软化门槛）----
# 存 extracted_facts JSON 顶层 business_context 键（零迁移，复用 key_info 先例 + flag_modified 钉死的坑）。
# 边界：只影响 LLM/hybrid 判定（severity 可降一级、须点名背景条目），确定性执行器永不软化（红线1）；
# 注入在脱敏之后（红线2）；不作为法条依据（红线3）；每条写审计哈希链（防滥用闸口）。

class ContextItemIn(BaseModel):
    text: str


@router.get("/{contract_id}/context")
@traced
def get_context(contract_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    c = visible_contract(db, contract_id, user)
    from app.services.context_inject import get_business_context, get_signing_deadline
    facts = ExtractedFacts.model_validate(c.extracted_facts or {})
    return {"contract_id": contract_id, "business_context": get_business_context(facts),
            "signing_deadline": get_signing_deadline(facts)}


@router.put("/{contract_id}/context")
@traced
def put_context(contract_id: int, body: ContextItemIn, db: Session = Depends(get_db),
                user: CurrentUser = Depends(get_current_user)):
    """追加一条签约背景。所有能查看该合同的角色可追加（业务员工掌握一线背景）；写审计留痕（创建人留名）。"""
    c = visible_contract(db, contract_id, user)
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="背景内容不能为空")
    from datetime import datetime, timezone
    raw = dict(c.extracted_facts or {})
    items = list(raw.get("business_context") or [])
    item = {"id": (max((x.get("id", 0) for x in items), default=0) + 1),
            "text": text[:500], "created_by": user.name,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    items.append(item)
    raw["business_context"] = items
    c.extracted_facts = raw
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(c, "extracted_facts")
    db.commit()
    from app.audit.audit_log import write_audit
    write_audit(db, kind="contract", action="add_business_context", user_id=user.name,
                contract_id=contract_id, ai_or_human="human",
                verdict={"item_id": item["id"], "text_len": len(item["text"])},
                basis={"text_preview": item["text"][:80]})
    return {"contract_id": contract_id, "item": item}


@router.delete("/{contract_id}/context/{item_id}")
@traced
def delete_context(contract_id: int, item_id: int, db: Session = Depends(get_db),
                   user: CurrentUser = Depends(get_current_user)):
    """删除一条签约背景。权限 = 创建人本人或管理员（与合同删除权限口径一致）。"""
    c = visible_contract(db, contract_id, user)
    raw = dict(c.extracted_facts or {})
    items = list(raw.get("business_context") or [])
    target = next((x for x in items if x.get("id") == item_id), None)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="背景条目不存在")
    if user.role != Role.ADMIN.value and target.get("created_by") != user.name:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅可删除本人添加的背景（管理员除外）")
    raw["business_context"] = [x for x in items if x.get("id") != item_id]
    c.extracted_facts = raw
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(c, "extracted_facts")
    db.commit()
    from app.audit.audit_log import write_audit
    write_audit(db, kind="contract", action="delete_business_context", user_id=user.name,
                contract_id=contract_id, ai_or_human="human",
                verdict={"item_id": item_id, "text_preview": str(target.get("text", ""))[:80]})
    return {"contract_id": contract_id, "deleted": item_id}


# ---- 文本修复人工确认（内容解析内涵扩充，2026-09）----
# 解析同轮 LLM 产出修复点（OCR/错别字）后，数字/日期类默认"待确认"（改错会污染价税勾稽输入）。
# 本端点让法务/业务在解析预览里逐条采纳/驳回，重建 cleaned_text；审查链路以 cleaned_text 优先
# （判定层不受影响：修复是输入净化，勾稽/阈值仍纯代码=红线1）。

class TextRepairItem(BaseModel):
    original: str            # 原文连续片段（exact）
    corrected: str           # 修复后片段
    reason: str | None = None
    kind: str = "typo"       # ocr_typo | typo | number | date | other（白名单归一）
    applied: bool = True     # False=驳回/待确认，不进 cleaned_text


class TextRepairsPut(BaseModel):
    repairs: list[TextRepairItem]


@router.put("/{contract_id}/text-repairs")
@traced
def put_text_repairs(contract_id: int, body: TextRepairsPut, db: Session = Depends(get_db),
                     user: CurrentUser = Depends(get_current_user)):
    """回传完整修复点列表（用户可改 applied 标记），服务端按解析同口径纯代码门控重建：

    - original 必须 exact 出自原文，编造的直接丢弃（红线3）；同 original 去重；上限 20。
    - kind 白名单归一（任一侧含数字强制 number——与解析落库口径一致，仅作展示与保守提示）。
    - applied 以人工显式选择为准（数字/日期类的待确认默认由解析侧承担，人工确认后才应用）。
    - cleaned_text 用与 extractor 同一个 apply_repairs 重建，两端拼装口径一致。
    """
    from app.core.parsing.extractor import _norm_repair_kind, apply_repairs

    c = visible_contract(db, contract_id, user)
    full_text = c.full_text or ""
    out: list[TextRepair] = []
    seen: set[str] = set()
    dropped = 0
    for item in body.repairs[:20]:   # 上限与解析侧 _REPAIR_MAX 一致
        original, corrected = item.original.strip(), item.corrected.strip()
        if not original or not corrected or corrected == original or original in seen:
            dropped += 1
            continue
        if full_text and original not in full_text:
            dropped += 1   # 编造/漂移的修复点：原文里根本没有（红线3），不静默采信
            continue
        seen.add(original)
        out.append(TextRepair(original=original, corrected=corrected, reason=item.reason,
                              kind=_norm_repair_kind(item.kind, original, corrected),
                              applied=bool(item.applied)))
    cleaned = apply_repairs(full_text, out)
    raw = dict(c.extracted_facts or {})
    raw["text_repairs"] = [r.model_dump() for r in out]
    raw["cleaned_text"] = cleaned
    c.extracted_facts = raw
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(c, "extracted_facts")
    db.commit()
    from app.audit.audit_log import write_audit
    write_audit(db, kind="contract", action="update_text_repairs", user_id=user.name,
                contract_id=contract_id, ai_or_human="human",
                verdict={"total": len(out), "applied": sum(1 for r in out if r.applied),
                         "dropped": dropped, "cleaned": cleaned is not None},
                basis={"kinds": sorted({r.kind for r in out})})
    return {"contract_id": contract_id, "text_repairs": [r.model_dump() for r in out],
            "cleaned_text": cleaned, "dropped": dropped}


# ---- 已知悉风险继续推进（反馈 1：合规不卡业务）----
# 系统是助攻不是门卫：高危/需确认结论摆出来供权衡，业务可基于商业判断推进——
# 但推进必须留痕（谁/何时/哪条审查/商业理由），法务可追溯。不删除风险、不改判定。

class ProceedIn(BaseModel):
    review_id: int
    reason: str


@router.post("/{contract_id}/proceed")
@traced
def proceed_with_risk(contract_id: int, body: ProceedIn, db: Session = Depends(get_db),
                      user: CurrentUser = Depends(get_current_user)):
    """业务确认「已知悉风险，继续推进」。必填商业理由，写审计哈希链（法务可追溯决策依据）。
    不改判定、不删风险——仅记录一次知情决策。"""
    c = visible_contract(db, contract_id, user)
    rec = db.get(ReviewRecord, body.review_id)
    if rec is None or rec.contract_id != contract_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="审查记录不存在或与合同不匹配")
    reason = body.reason.strip()
    if not reason:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="请填写继续推进的商业理由")
    from app.audit.audit_log import write_audit
    write_audit(db, kind="contract", action="proceed_with_risk", user_id=user.name,
                contract_id=contract_id, ai_or_human="human",
                verdict={"review_id": body.review_id, "gate_status": rec.gate_status,
                         "reason_len": len(reason)},
                basis={"reason": reason[:500]})
    return {"contract_id": contract_id, "review_id": body.review_id, "recorded": True}


# ---- 签约截止时间（反馈 2：时间节点入背景）----
# 存 extracted_facts.signing_deadline={date,note}（零迁移，同 business_context 先例）。
# 时效是输入项不是判定项：注入 LLM 影响处理建议的优先级/方式，不影响确定性规则与 gate（红线1）。

class DeadlineIn(BaseModel):
    date: str                       # YYYY-MM-DD
    note: str | None = None


@router.put("/{contract_id}/deadline")
@traced
def put_deadline(contract_id: int, body: DeadlineIn, db: Session = Depends(get_db),
                 user: CurrentUser = Depends(get_current_user)):
    """设置签约截止时间。date 为空串则清除。写审计留痕。"""
    c = visible_contract(db, contract_id, user)
    raw = dict(c.extracted_facts or {})
    if not body.date.strip():
        raw.pop("signing_deadline", None)
        action, verdict = "clear_signing_deadline", {}
    else:
        from datetime import date as _d
        try:
            _d.fromisoformat(body.date.strip())
        except ValueError:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail="日期格式须为 YYYY-MM-DD")
        raw["signing_deadline"] = {"date": body.date.strip(), "note": (body.note or "").strip()[:200]}
        action, verdict = "set_signing_deadline", {"date": body.date.strip()}
    c.extracted_facts = raw
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(c, "extracted_facts")
    db.commit()
    from app.audit.audit_log import write_audit
    write_audit(db, kind="contract", action=action, user_id=user.name,
                contract_id=contract_id, ai_or_human="human", verdict=verdict)
    from app.services.context_inject import get_signing_deadline
    return {"contract_id": contract_id,
            "signing_deadline": get_signing_deadline(ExtractedFacts.model_validate(raw))}


def _can_delete_contract(user: CurrentUser, c: Contract) -> bool:
    """权限 = 管理员可删任意；其他角色仅删自己上传的（uploader == 本人）。"""
    return user.role == Role.ADMIN.value or c.uploader == user.name


def _purge_contract(db: Session, c: Contract, *, user_name: str) -> dict[str, int]:
    """彻底删除合同 + 其所有 ReviewRecord/RuleResult/LegalRisk 子行 + 写删除留痕。

    断点续审场景：未完成会话点删→把"解析/内规"半成品彻底清理。Audit log 保留，留痕本次删除。

    红线 · 外键悬挂修复：``AuditLog.contract_id`` 是 ``ForeignKey("contract.id")``（无 ondelete），
    postgres 默认 RESTRICT——审过的合同直接 ``db.delete(c)`` 会撞 IntegrityError。
    解法：把旧 audit_log.contract_id 先 SET NULL（**留痕仍在、ai_or_human/verdict/basis 保留**，
    只是失去硬链合同），再删合同，最后再写本次 delete_contract 留痕（contract_id=NULL，因为合同已不存在）。
    """
    contract_id = c.id
    filename = c.filename
    # 该合同所有 review_id（含未完成的）
    review_ids = [
        rid for (rid,) in db.execute(
            select(ReviewRecord.id).where(ReviewRecord.contract_id == contract_id)
        ).all()
    ]
    n_reviews = len(review_ids)
    n_rules = 0
    n_risks = 0
    if review_ids:
        n_rules = db.execute(
            select(func.count()).select_from(RuleResult).where(RuleResult.review_id.in_(review_ids))
        ).scalar_one()
        n_risks = db.execute(
            select(func.count()).select_from(LegalRisk).where(LegalRisk.review_id.in_(review_ids))
        ).scalar_one()
        db.execute(delete(RuleResult).where(RuleResult.review_id.in_(review_ids)))
        db.execute(delete(LegalRisk).where(LegalRisk.review_id.in_(review_ids)))
        db.execute(delete(ReviewRecord).where(ReviewRecord.id.in_(review_ids)))
    # 解 audit_log 对该合同的外键悬挂（留痕保留、contract_id 置 NULL）
    db.execute(
        update(AuditLog).where(AuditLog.contract_id == contract_id).values(contract_id=None)
    )
    # 副驾会话/消息含合同选段与上下文（CopilotMessage.selection/content 明文）——合同删除后
    # 这些明文即成无正当用途的敏感残留（最小化原则），随合同一并彻底删除，不再保留副本。
    copilot_session_ids = [
        sid for (sid,) in db.execute(
            select(CopilotSession.id).where(CopilotSession.contract_id == contract_id)
        ).all()
    ]
    n_copilot_msgs = 0
    if copilot_session_ids:
        n_copilot_msgs = db.execute(
            select(func.count()).select_from(CopilotMessage).where(
                CopilotMessage.session_id.in_(copilot_session_ids))
        ).scalar_one()
        db.execute(delete(CopilotMessage).where(CopilotMessage.session_id.in_(copilot_session_ids)))
        db.execute(delete(CopilotSession).where(CopilotSession.id.in_(copilot_session_ids)))
    db.delete(c)
    # 留痕本次删除：合同 id 已无效，仅在 verdict/basis 中以数据形式保留
    db.add(AuditLog(
        user_id=str(user_name), kind="contract", contract_id=None,
        action="delete_contract", ai_or_human="human",
        verdict={"deleted_contract_id": contract_id,
                 "deleted_review_records": n_reviews,
                 "deleted_rule_results": n_rules,
                 "deleted_legal_risks": n_risks,
                 "deleted_copilot_messages": n_copilot_msgs,
                 "filename": filename},
        basis={"contract_id": contract_id, "review_ids": review_ids},
    ))
    db.commit()
    return {"deleted_review_records": n_reviews,
            "deleted_rule_results": n_rules, "deleted_legal_risks": n_risks,
            "deleted_copilot_messages": n_copilot_msgs}


class BatchContractDeleteRequest(BaseModel):
    contract_ids: list[int]


def _acquire_delete_locks(contract_ids: list[int]) -> list[ContractLock]:
    """删除前非阻塞取得全部合同锁，避免删除正在审查的合同。"""
    locks: list[ContractLock] = []
    try:
        for contract_id in sorted(set(contract_ids)):
            lock = ContractLock(contract_id)
            if not lock.acquire():
                raise ContractBusy(contract_id)
            locks.append(lock)
        return locks
    except Exception:
        for lock in reversed(locks):
            lock.release()
        raise


@router.post("/batch-delete")
@traced
def batch_delete_contracts(
    body: BatchContractDeleteRequest,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """批量删除合同（连同其所有审查记录/子行）。逐条按权限校验，不存在/无权限的跳过、不让整批失败。

    主要服务断点续审「未完成会话」多选删除（合同还在阶段 解析/内规），但同样可删已完成合同。
    """
    targets: list[Contract] = []
    skipped: list[dict] = []
    for cid in dict.fromkeys(body.contract_ids):
        c = db.get(Contract, cid)
        if c is None:
            skipped.append({"contract_id": cid, "reason": "不存在"})
            continue
        if not _can_delete_contract(user, c):
            skipped.append({"contract_id": cid, "reason": "无权限"})
            continue
        targets.append(c)
    try:
        locks = _acquire_delete_locks([c.id for c in targets])
    except ContractBusy as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    try:
        deleted = []
        for c in targets:
            _purge_contract(db, c, user_name=user.name)
            deleted.append(c.id)
    finally:
        for lock in reversed(locks):
            lock.release()
    return {"deleted": deleted, "skipped": skipped}


@router.delete("/{contract_id}")
@traced
def delete_contract(
    contract_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """彻底删除一份合同（连同其所有 ReviewRecord/RuleResult/LegalRisk 子行）。

    权限：管理员可删任意；其他角色仅可删自己上传的（``uploader == 本人``）。
    审计留痕（``action=delete_contract``）保留——"谁在何时删了哪份合同"始终可查。
    """
    c = db.get(Contract, contract_id)
    if c is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="合同不存在")
    if not _can_delete_contract(user, c):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="只能删除自己上传的合同")
    try:
        locks = _acquire_delete_locks([c.id])
    except ContractBusy as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    try:
        res = _purge_contract(db, c, user_name=user.name)
    finally:
        for lock in reversed(locks):
            lock.release()
    return {"deleted": contract_id, **res}
