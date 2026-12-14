"""合规审计日志导出（2026-09-19，合规体系落地）。

``GET /audit/export.csv``：导出可审计的合规处理日志（CSV，管理员限定），导出前先跑
哈希链校验（``verify_audit_chain``），把「链是否完整/未篡改」结论写进文件头——审计方拿到
的不只是日志，还有"这批日志自导出时起未被篡改"的自证。

CSV 结构（Excel 可直接打开，UTF-8-BOM 防中文乱码）：
  - 头部注释行（# 开头）：导出时间、导出人、记录数、链校验结论（ok/checked/reason）。
  - 数据行：每条审计一行，列含 时间/操作者/类型/动作/AI或人工/合同id/模型/路由档位/
    判定结论摘要/依据摘要/内容哈希/前序哈希。

合规视角组织：verdict/basis 摘要提取关键字段（声明确认/脱敏档位/脱敏类别/删除子行数/
路由档位），让审计方能逐条核"谁、何时、对什么、做了什么、走哪个端点、脱敏到什么程度"。
正文类长文本（合同原文片段）不导出——日志导出是合规凭证，不复制敏感正文（数据最小化）。
"""
from __future__ import annotations

from app.request_tracing import traced

import csv
import io
import json
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.audit_log import verify_audit_chain, write_audit
from app.core.roles import Role
from app.deps import CurrentUser, get_current_user, require_role
from app.db import get_db
from app.models import AuditLog

router = APIRouter(prefix="/audit", tags=["audit"])


def _summarize(obj: dict | None, keys: tuple[str, ...]) -> str:
    """从 verdict/basis 提取合规关键字段为「k=v;」摘要（只取指定键，不带长正文）。"""
    if not isinstance(obj, dict):
        return ""
    parts = []
    for k in keys:
        if k in obj and obj[k] is not None:
            v = obj[k]
            if isinstance(v, (list, dict)):
                v = json.dumps(v, ensure_ascii=False)
            parts.append(f"{k}={v}")
    return ";".join(parts)


# verdict/basis 里与合规直接相关的键（声明确认/脱敏/删除规模/路由/门槛），摘要只取这些。
_VERDICT_KEYS = ("data_notice_accepted", "notice_version", "sensitivity", "gate_status",
                 "overall_risk", "route", "deleted_review_records", "deleted_rule_results",
                 "deleted_legal_risks", "deleted_copilot_messages", "changed")
_BASIS_KEYS = ("profile", "kinds", "placeholder_count", "ref_id", "review_id", "contract_id")


@router.get("/export.csv")
@traced
def export_audit_csv(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(require_role(Role.ADMIN)),
    limit: int = Query(10000, ge=1, le=100000),
):
    """导出合规审计日志 CSV（管理员限定）。导出前跑哈希链校验，结论写进文件头。"""
    chain = verify_audit_chain(db)
    rows = db.execute(select(AuditLog).order_by(AuditLog.id).limit(limit)).scalars().all()

    buf = io.StringIO()
    # 文件头：导出元信息 + 链校验结论（# 开头，审计工具/Excel 视为注释行）。
    buf.write(f"# 本组织合同审查系统 · 合规审计日志导出\n")
    buf.write(f"# 导出时间(UTC): {datetime.utcnow().isoformat()}Z\n")
    buf.write(f"# 导出人: {user.name}（管理员）\n")
    buf.write(f"# 记录数: {len(rows)}（limit={limit}）\n")
    buf.write(f"# 哈希链校验: {'完整·未篡改' if chain['ok'] else '⚠️ 断链/被篡改'}"
              f"（校验 {chain['checked']} 条；{chain['reason']}）\n")
    if not chain["ok"]:
        buf.write(f"# 断链位置: 行 id={chain['broken_at_id']}\n")
    buf.write("#\n")

    writer = csv.writer(buf)
    writer.writerow(["id", "时间", "操作者", "类型", "动作", "AI/人工", "合同ID",
                     "模型", "路由档位", "结论摘要", "依据摘要", "内容哈希", "前序哈希"])
    for r in rows:
        writer.writerow([
            r.id,
            r.ts.isoformat() if r.ts else "",
            r.user_id or "",
            r.kind or "",
            r.action or "",
            r.ai_or_human or "",
            r.contract_id if r.contract_id is not None else "",
            r.model or "",
            r.route or "",
            _summarize(r.verdict, _VERDICT_KEYS),
            _summarize(r.basis, _BASIS_KEYS),
            r.content_hash or "",
            r.prev_hash or "",
        ])

    content = buf.getvalue().encode("utf-8-sig")  # BOM 让 Excel 正确识别中文
    # 本次导出本身也留痕（管理员导出审计日志是敏感操作，进同一条哈希链）。
    write_audit(db, kind="audit", action="export_audit_log", user_id=user.name, ai_or_human="human",
                verdict={"rows": len(rows), "chain_ok": chain["ok"], "checked": chain["checked"]})
    fname = f"audit-log-{datetime.utcnow().strftime('%Y%m%d-%H%M%S')}.csv"
    from urllib.parse import quote
    return Response(
        content=content, media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}"},
    )
