"""审计留痕（T5.2 / T6.6 / P1.6）。审查与副驾交互均落可追溯记录。

P1.6：新增 ``write_audit``（通用写入 + 哈希链防篡改）+ ``verify_audit_chain``（链校验）。
哈希链：``prev_hash``=上一条 ``content_hash``，``content_hash``=sha256(prev+canonical payload)；
任意一行被改/删 → 其后所有哈希链式失效，``verify_audit_chain`` 定位篡改点。
历史行（无 content_hash）视为链前记录，校验时跳过（不改写既有数据）。
"""
from __future__ import annotations

from app.request_tracing import traced

import hashlib
import json

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.rules.enums import RuleStatus
from app.models import AuditLog


def _canonical_payload(row: AuditLog) -> str:
    """本条审计的稳定序列化（哈希输入）。仅含业务字段，不含自增 id / ts（写库后才有）。"""
    return json.dumps({
        "user_id": row.user_id, "kind": row.kind, "contract_id": row.contract_id,
        "action": row.action, "ai_or_human": row.ai_or_human,
        "verdict": row.verdict, "basis": row.basis, "model": row.model, "route": row.route,
    }, ensure_ascii=False, sort_keys=True, default=str)


_CHAIN_LOCK_KEY = 0xA0D17          # 任意常量，只要全库一致（pg_advisory 的锁号空间是全局的）


def _lock_chain(db: Session) -> None:
    """把「读链尾 + 插入」串成一个临界区。

    不串起来的话，两个并发写审计的请求会读到**同一个**链尾，两行的 ``prev_hash`` 指向
    同一个前驱；``verify_audit_chain`` 按 id 顺序往下走，就会在第二行报「其前有行被删/改」——
    **防篡改功能在多用户下出假阳性**，真出事那天反而没法用它证明任何事。而审计是每次审查、
    每次取表单、每次改设置都写的，两个人同时用就会撞上。

    事务级 advisory 锁：commit/rollback 自动释放（不会泄漏成会话级死锁），锁在 PG 上而不是
    进程里，所以多副本也串得住；PgBouncer transaction 模式下同一事务固定在同一 server 连接上，
    这种锁正好可用（会话级的 ``pg_advisory_lock`` 才是那边的雷）。
    sqlite（测试/dev）没这个函数也不需要：它的写本来就是串行的。
    """
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        db.execute(text("select pg_advisory_xact_lock(:k)"), {"k": _CHAIN_LOCK_KEY})


def _last_hash(db: Session) -> str:
    """链尾哈希（最近一条有 content_hash 的审计）；无则为空串（链首）。"""
    row = db.execute(
        select(AuditLog.content_hash).where(AuditLog.content_hash.is_not(None))
        .order_by(AuditLog.id.desc()).limit(1)
    ).scalar_one_or_none()
    return row or ""


@traced
def write_audit(db: Session, *, kind: str, action: str, user_id=None, contract_id=None,
                ai_or_human: str = "ai", verdict: dict | None = None, basis: dict | None = None,
                model: str | None = None, route: str | None = None) -> AuditLog:
    """通用审计写入（P1.6 全覆盖入口）：自动挂哈希链（prev_hash + content_hash）。"""
    row = AuditLog(
        user_id=str(user_id) if user_id is not None else None,
        kind=kind, contract_id=contract_id, action=action, ai_or_human=ai_or_human,
        verdict=verdict, basis=basis, model=model, route=route,
    )
    _lock_chain(db)                     # 读链尾之前先排队，否则并发写会把链写叉（见 _lock_chain）
    prev = _last_hash(db)
    row.prev_hash = prev
    row.content_hash = hashlib.sha256((prev + _canonical_payload(row)).encode("utf-8")).hexdigest()
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@traced
def verify_audit_chain(db: Session) -> dict:
    """校验哈希链完整性。返回 {ok, checked, broken_at_id, reason}。

    只校验有 content_hash 的行（迁移后新写的）；历史 NULL 行跳过。
    broken_at_id = 第一个哈希对不上的行 id（篡改/删除的最早位置）。
    """
    rows = db.execute(
        select(AuditLog).where(AuditLog.content_hash.is_not(None)).order_by(AuditLog.id)
    ).scalars().all()
    prev = ""
    for r in rows:
        if r.prev_hash != prev:
            return {"ok": False, "checked": r.id, "broken_at_id": r.id,
                    "reason": f"prev_hash 断链：期望 {prev[:12]}… 实为 {(r.prev_hash or '')[:12]}…（其前有行被删/改）"}
        expect = hashlib.sha256((prev + _canonical_payload(r)).encode("utf-8")).hexdigest()
        if expect != r.content_hash:
            return {"ok": False, "checked": r.id, "broken_at_id": r.id,
                    "reason": f"content_hash 不符：行 {r.id} 内容被篡改"}
        prev = r.content_hash
    return {"ok": True, "checked": len(rows), "broken_at_id": None, "reason": "链完整"}


def write_review_audit(db: Session, result, *, contract_id=None, user_id=None, model=None) -> AuditLog:
    """一次性双层审查留痕；经 ``write_audit`` 接入全局防篡改链。"""
    rules = result.internal_rules
    verdict = {
        "gate": result.gate.status if result.gate else None,
        "blocking": result.gate.blocking if result.gate else None,
        "internal_violations": [r.rule_id for r in rules if r.status == RuleStatus.VIOLATED],
        "internal_confirms": [r.rule_id for r in rules if r.status == RuleStatus.NEEDS_CONFIRM],
        "legal_overall": result.legal.overall_risk,
        "legal_risk_levels": [rk.level for rk in result.legal.risks],
        "foreign_law": result.legal.foreign_law,
    }
    basis = {
        "rule_ids": [r.rule_id for r in rules],
        "law_chunk_ids": [rk.basis_chunk_id for rk in result.legal.risks if rk.basis_chunk_id],
    }
    return write_audit(
        db, kind="review", contract_id=contract_id, action="double_layer_review",
        user_id=user_id, ai_or_human="ai", verdict=verdict, basis=basis,
        model=model, route=result.meta.get("route"),
    )


def write_review_audit_step(db: Session, *, contract_id, review_id, legal, gate_status,
                            internal_rows, user_id=None, model=None, route=None) -> AuditLog:
    """分步审查（先内规后常法）完成时的合规留痕。

    与一次性 ``write_review_audit`` 等价口径，区别在于内规结果取自已落库的
    ``RuleResult`` ORM 行（``internal_rows``，``status`` 为中文字符串），常法结果取自
    刚跑出的 ``LegalReviewResult``；纯读写库、不触达任何执行器/路由/grounding。
    """
    verdict = {
        "gate": gate_status,
        "internal_violations": [r.rule_id for r in internal_rows if r.status == RuleStatus.VIOLATED.value],
        "internal_confirms": [r.rule_id for r in internal_rows if r.status == RuleStatus.NEEDS_CONFIRM.value],
        "legal_overall": legal.overall_risk,
        "legal_risk_levels": [rk.level for rk in legal.risks],
        "foreign_law": legal.foreign_law,
        "stepwise": True,
    }
    basis = {
        "review_id": review_id,
        "rule_ids": [r.rule_id for r in internal_rows],
        "law_chunk_ids": [rk.basis_chunk_id for rk in legal.risks if rk.basis_chunk_id],
    }
    return write_audit(
        db, kind="review", contract_id=contract_id, action="double_layer_review_stepwise",
        user_id=user_id, ai_or_human="ai", verdict=verdict, basis=basis, model=model, route=route,
    )


def write_review_delete_audit(db: Session, *, review_id, contract_id, gate_status,
                              n_rules, n_risks, user_id=None) -> AuditLog:
    """审查记录删除留痕（人工操作）。记录被删记录 id / 合同 / 门槛 / 子结果数量，合规可追溯。

    彻底删除虽移除 ReviewRecord + 子行，但此留痕保留——"谁在何时删了哪条"始终可查。
    """
    return write_audit(
        db, kind="review", contract_id=contract_id, action="delete_review",
        user_id=user_id, ai_or_human="human",
        verdict={"deleted_review_id": review_id, "gate": gate_status,
                 "deleted_rule_results": n_rules, "deleted_legal_risks": n_risks},
        basis={"review_id": review_id},
    )


def write_copilot_audit(db: Session, req, reply, *, user_id=None) -> AuditLog:
    verdict = {
        "action": req.action, "scope": req.scope,
        "needs_human_review": reply.needs_human_review, "disclaimers": reply.disclaimers,
    }
    basis = {"citations": [c.model_dump() for c in reply.citations]}
    return write_audit(
        db, kind="copilot", contract_id=req.context.contract_id, action=req.action,
        user_id=user_id, ai_or_human="ai", verdict=verdict, basis=basis,
        model=reply.model, route=reply.route,
    )


def write_draft_audit(db: Session, req, reply, *, user_id=None) -> AuditLog:
    """起草留痕（修订起草）。记录立场/路由/落实改动数及所用 playbook 立场与合规要点。"""
    verdict = {
        "ctype": req.ctype, "stance": req.stance,
        "matched_category": reply.matched_category, "ambiguous": reply.ambiguous,
        "playbook_status": reply.playbook_status,
        "n_changes": len(reply.changes), "n_open_items": len(reply.open_items),
        "needs_human_review": reply.needs_human_review, "disclaimers": reply.disclaimers,
    }
    basis = {
        "playbook_used": reply.playbook_used,
        "compliance_points": reply.compliance_points,
        "missing_positions": reply.missing_positions,
        "redlines_applied": getattr(reply, "redlines_applied", []),
        "has_template": bool((req.template or "").strip()),
        "has_revisions": bool((req.revisions or "").strip()),
    }
    return write_audit(
        db, kind="draft", contract_id=None, action="revise",
        user_id=user_id, ai_or_human="ai", verdict=verdict, basis=basis,
        model=reply.model, route=reply.route,
    )
