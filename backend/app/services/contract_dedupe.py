"""同一份合同识别（不重复审查）：业务识别号为主，内容指纹兜底。

- biz_key：友空间单据号 / 手工填的合同编号。同一合同的多个修订版共用一个 biz_key，故不设唯一约束。
- text_sha256：**原始输入**（粘贴原文 / 解析出的文本块 / 本地 OCR 文本）规范化后的 sha256。
  不取落库 full_text：PDF 会经 LLM 正文重构，同一文件两次上传正文可能不同，指纹就不稳定。
  内容兜底只认**精确**指纹——修订版改一个金额/付款期也会改变结论（红线1），
  模糊相似度不能作为「同一份、可复用旧结论」的依据。

判定（只在可见范围内找，业务岗只看本人上传，不泄露他人合同存在性）：
- same_version：biz_key 相同且指纹相同 → 已审过的同一版本。
- new_version：biz_key 相同但指纹不同 → 新修订版，照常审查，附上一版供比对。
- same_content：未命中 biz_key 但指纹相同 → 内容兜底命中。
可复用另需：敏感度 / 合同类型 / 制式模板一致、规则库自上次审查后未修改；否则列出差异、不建议复用。
复用本身交给 review.py 既有的「同一合同多审批人复用」机制：命中后回到原合同，不另起一套。
"""
from __future__ import annotations

from app.request_tracing import traced

import hashlib
import re
import unicodedata

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.access import contract_scope_conds
from app.deps import CurrentUser
from app.models import Contract, ReviewRecord, Rule

_WS = re.compile(r"\s+")


@traced
def text_fingerprint(text: str | None) -> str | None:
    norm = _WS.sub("", unicodedata.normalize("NFKC", text or ""))
    return hashlib.sha256(norm.encode("utf-8")).hexdigest() if norm else None


@traced
def normalize_biz_key(value: str | None) -> str | None:
    v = unicodedata.normalize("NFKC", value or "").strip()
    return v[:128] or None


def _latest_review(db: Session, contract_id: int) -> ReviewRecord | None:
    return db.execute(
        select(ReviewRecord).where(ReviewRecord.contract_id == contract_id)
        .order_by(ReviewRecord.id.desc()).limit(1)
    ).scalar_one_or_none()


def _reviewed(db: Session, user: CurrentUser, cond, exclude_id: int | None) -> list[tuple[Contract, ReviewRecord]]:
    q = select(Contract).where(cond, *contract_scope_conds(user)).order_by(Contract.id.desc())
    if exclude_id is not None:
        q = q.where(Contract.id != exclude_id)
    out = []
    for prev in db.execute(q).scalars().all():
        rv = _latest_review(db, prev.id)
        if rv is not None:
            out.append((prev, rv))
    return out


@traced
def find_duplicate(db: Session, user: CurrentUser, *, biz_key: str | None, fingerprint: str | None,
                   sensitivity: str, ctype: str | None, template_id: int | None,
                   exclude_id: int | None = None) -> dict | None:
    """找已审查过的同一份合同；无命中返回 None。"""
    biz_key = normalize_biz_key(biz_key)
    hit = None
    if biz_key:
        same_key = _reviewed(db, user, Contract.biz_key == biz_key, exclude_id)
        same = [p for p in same_key if fingerprint and p[0].text_sha256 == fingerprint]
        if same:
            hit = ("same_version", "biz_key", *same[0])
        elif same_key:
            hit = ("new_version", "biz_key", *same_key[0])
    if hit is None and fingerprint:
        same = _reviewed(db, user, Contract.text_sha256 == fingerprint, exclude_id)
        if same:
            hit = ("same_content", "content", *same[0])
    if hit is None:
        return None
    kind, matched_by, prev, rv = hit

    differences: list[str] = []
    if (prev.extracted_facts or {}).get("extraction_status") == "failed":
        differences.append("上次合同要素抽取失败，需重新解析")
    if prev.sensitivity != sensitivity:
        differences.append(f"敏感度不同（上次「{prev.sensitivity}」，本次「{sensitivity}」）")
    if ctype and prev.ctype and ctype != prev.ctype:
        differences.append(f"合同类型不同（上次「{prev.ctype}」，本次「{ctype}」）")
    if prev.template_id != template_id:
        differences.append("制式模板标记不同")
    rules_updated = db.execute(select(func.max(Rule.updated_at))).scalar()
    if rules_updated and rv.created_at and rules_updated > rv.created_at:
        from app.core.time_display import shanghai_time

        differences.append(f"规则库于 {shanghai_time(rules_updated):%Y-%m-%d %H:%M} 更新，晚于上次审查，旧结论可能失效")

    return {
        "kind": kind,
        "matched_by": matched_by,
        "contract_id": prev.id,
        "filename": prev.filename,
        "biz_key": prev.biz_key,
        "review_id": rv.id,
        "reviewed_at": rv.created_at.isoformat() if rv.created_at else None,
        "reviewed_by": rv.created_by,
        "gate_status": rv.gate_status,
        "differences": differences,
        "reusable": kind != "new_version" and not differences,
    }


@traced
def find_duplicate_for(db: Session, c: Contract, user: CurrentUser) -> dict | None:
    return find_duplicate(db, user, biz_key=c.biz_key, fingerprint=c.text_sha256,
                          sensitivity=c.sensitivity, ctype=c.ctype, template_id=c.template_id,
                          exclude_id=c.id)
