"""常法库管理 API（E.2 产品决策 2026-06-27）。

提供常法库后台的所有读 / 写操作：
- ``GET /laws/library``  动态扫盘：``data/laws/*.txt`` 每个文件 + 是否已入库
- ``GET /laws``          已入库的法条列表（按 law_name 分组 / 分页 / 关键词）
- ``GET /laws/{id}``     单条法条详情
- ``POST /laws/build``   全量重建（管理员）
- ``POST /laws/build/{file_stem}``  单文件导入（管理员）
- ``DELETE /laws/{law_name}``      删除某法律的所有 chunk（管理员）

权限：所有读接口需登录；写接口（build/delete）需管理员。
红线 3：法条原文与官方来源由文件 META 显式声明，不编造；UI 据此展示"待法务核校"。
"""
from __future__ import annotations

from app.request_tracing import traced

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.legal.embedder_factory import default_embedder
from app.core.roles import Role
from app.db import get_db
from app.deps import CurrentUser, get_current_user, require_role
from app.knowledge import law_kb as _law_kb
from app.knowledge.law_kb import delete_law, import_one_law, scan_law_library
from app.models import LawChunk

router = APIRouter(prefix="/laws", tags=["laws"])


def get_law_embedder():
    """灌库嵌入器注入点：默认经共享工厂（BGE 优先，与检索端一致）。

    测试/离线可 ``dependency_overrides`` 覆盖为 HashEmbedder（dim 小、确定性、快）。
    红线 2：生产默认走本地 bge-m3，法条原文不出境。
    """
    return default_embedder()


def _laws_dir() -> Path:
    """动态读 law_kb.DEFAULT_LAWS_DIR——monkey-patch 时也跟随（测试 fixture 用）。"""
    return Path(_law_kb.DEFAULT_LAWS_DIR)


def _meta_to_dict(m) -> dict:
    return {
        "file": m.file,
        "law_name": m.law_name,
        "article_count": m.article_count,
        "effective": m.effective,
        "source": m.source,
        "version": m.version,
        "status": m.status,
        "imported": m.imported,
        "imported_chunks": m.imported_chunks,
    }


@router.get("/library")
@traced
def list_library(
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
):
    """动态扫盘：``data/laws/*.txt`` 每个文件 + META + 是否已入库。

    法务/管理员往 ``data/laws/`` 丢新 TXT 后即出现在这里；UI 列表直接读此接口。
    """
    items = [_meta_to_dict(m) for m in scan_law_library(db, _laws_dir())]
    total_files = len(items)
    imported_files = sum(1 for it in items if it["imported"])
    return {
        "items": items,
        "stats": {
            "total_files": total_files,
            "imported_files": imported_files,
            "pending_files": total_files - imported_files,
        },
        "laws_dir": "backend/data/laws/",
    }


@router.get("")
@traced
def list_laws(
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
    law_name: str | None = None,
    q: str | None = None,
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
):
    """已入库的法条列表（按法律名筛选 / 关键词全文模糊 / 分页）。"""
    conds = []
    if law_name:
        conds.append(LawChunk.law_name == law_name)
    if q:
        like = f"%{q}%"
        conds.append(or_(LawChunk.text.ilike(like), LawChunk.article_no.ilike(like)))

    base = select(LawChunk)
    for c in conds:
        base = base.where(c)

    total = db.execute(
        select(func.count()).select_from(base.order_by(None).subquery())
    ).scalar_one()

    rows = db.execute(
        base.order_by(LawChunk.law_name, LawChunk.id)
        .offset((page - 1) * size).limit(size)
    ).scalars().all()

    items = [
        {
            "id": r.id, "law_name": r.law_name, "article_no": r.article_no,
            "text": r.text, "source": r.source, "version": r.version,
        }
        for r in rows
    ]
    return {"items": items, "total": total, "page": page, "size": size}


@router.get("/{chunk_id}")
@traced
def get_law(
    chunk_id: int,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
):
    r = db.get(LawChunk, chunk_id)
    if r is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="法条不存在")
    return {
        "id": r.id, "law_name": r.law_name, "article_no": r.article_no,
        "text": r.text, "source": r.source, "version": r.version,
    }


@router.post("/build")
@traced
def build_all(
    db: Session = Depends(get_db),
    embedder=Depends(get_law_embedder),
    user: CurrentUser = Depends(require_role(Role.ADMIN)),
):
    """全量重建：遍历 ``data/laws/*.txt`` 逐个导入，返回总 chunk 数 + 每个法律的明细。

    幂等：每个法律按 ``law_name`` 删后重建，旧 chunk 被新版覆盖。
    嵌入器经 ``get_law_embedder``（默认 BGE 语义，与检索端一致）。
    清 InMemoryRetriever 缓存让下次常法审查重 load（dev sqlite 路径）。
    """
    try:
        details: list[dict] = []
        total = 0
        for f in sorted(Path(_laws_dir()).glob("*.txt")):
            res = import_one_law(db, f, embedder=embedder)
            details.append(res)
            total += int(res.get("chunks") or 0)
        from app.core.legal.retriever_cache import invalidate
        invalidate()
        from app.audit.audit_log import write_audit
        write_audit(db, kind="law_kb", action="build_all", user_id=user.name, ai_or_human="human",
                    verdict={"total_chunks": total, "laws": len(details), "embedder": type(embedder).__name__})
        return {"total_chunks": total, "laws": details}
    except Exception as exc:  # noqa: BLE001 - 失败返回 4xx 而非裸 500，便于 UI 优雅提示
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                            detail=f"法条库构建失败：{exc}") from exc


@router.post("/build/{file_stem}")
@traced
def build_one(
    file_stem: str,
    db: Session = Depends(get_db),
    embedder=Depends(get_law_embedder),
    user: CurrentUser = Depends(require_role(Role.ADMIN)),
):
    """单文件导入（按文件名 stem 匹配，无扩展名）。"""
    f = _laws_dir() / f"{file_stem}.txt"
    if not f.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"法条文件不存在：{file_stem}.txt")
    try:
        res = import_one_law(db, f, embedder=embedder)
        from app.core.legal.retriever_cache import invalidate
        invalidate()
        from app.audit.audit_log import write_audit
        write_audit(db, kind="law_kb", action="build_one", user_id=user.name, ai_or_human="human",
                    verdict={"law_name": res.get("law_name"), "chunks": res.get("chunks"),
                             "embedder": type(embedder).__name__})
        return res
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                            detail=f"法条导入失败：{exc}") from exc


@router.delete("/by-law/{law_name}")
@traced
def delete_law_chunks(
    law_name: str,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(require_role(Role.ADMIN)),
):
    """删除某法律的所有 chunk（仅清除入库数据，TXT 源文件保留）。"""
    n = delete_law(db, law_name)
    from app.core.legal.retriever_cache import invalidate
    invalidate()
    from app.audit.audit_log import write_audit
    write_audit(db, kind="law_kb", action="delete_law", user_id=user.name, ai_or_human="human",
                verdict={"law_name": law_name, "deleted": n})
    return {"law_name": law_name, "deleted": n, "by": user.name}
