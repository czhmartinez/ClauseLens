"""法条库建库（T4.1）。

读 ``backend/data/laws/*.txt``：
- 解析首部 ``# META key=value`` 注释行（law_name / effective / source / version / status）
- 按"第X条"切分正文
- 调嵌入器（默认经 ``embedder_factory.default_embedder``：BGE 优先、Hash 兜底；与检索端一致）
- 幂等写 ``law_chunk``（按 ``law_name`` 删后重建）

新增：
- ``scan_law_library`` —— 动态扫盘 + 是否已导入 + 元数据；用于 ``GET /laws/library``
- ``import_one_law`` —— 单文件导入，便于 UI 操作
"""
from __future__ import annotations

from app.request_tracing import traced

import re
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.legal.embeddings import Embedder
from app.models import LawChunk

DEFAULT_LAWS_DIR = Path(__file__).resolve().parents[2] / "data" / "laws"
_ARTICLE = re.compile(r"(第[一二三四五六七八九十百千零〇0-9]+条)")
# META 行容错：允许「# META ...」/ 裸「META ...」/「META: ...」（不同 Agent 输出风格各异）
_META_LINE = re.compile(r"^\s*#?\s*META[:\s]+(.+)$")
_META_KV = re.compile(r"(\w+)\s*=\s*(\S+)")

_CN_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
             "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNIT = {"十": 10, "百": 100, "千": 1000}


def article_no_to_int(no: str) -> int | None:
    """条号（'第五百八十五条'/'第306条'）→ 数值；无法解析返回 None。

    中文数字规则（法律条号不含万、不含纯零头之外的"零"连读）：
    各位数字可省单位（"五百八十五"=585）；单位出现时按位加权；"零"跳位（"三百零六"=306）。
    """
    s = no.strip().removeprefix("第").removesuffix("条")
    if not s:
        return None
    if s.isdigit():
        return int(s)
    total = 0        # 千位及以上累计
    section = 0      # 千位以内累计（百/十/个）
    digit = 0        # 当前待加权的数字
    for ch in s:
        if ch in _CN_DIGIT:
            digit = _CN_DIGIT[ch]            # 零也落 digit（跳位不影响后续加权）
        elif ch in _CN_UNIT:
            u = _CN_UNIT[ch]
            if u == 1000:
                total += (digit or 1) * u     # "一千"/"二千"
            else:
                section += (digit or 1) * u   # "十五"=1*10+5；"三百"=3*100
            digit = 0
        else:
            return None  # 含无法识别字符（如"第X条之一"）→ 不作数值比较
    return (total + section + digit) or None


def _parse_meta(text: str) -> dict[str, str]:
    """从文件头部提取 META（``[#] META key=value key=value ...``）。

    扫描首部连续的「注释行 / META 行 / 空行」，遇到正文（"第N条..."）停止。
    宽松接受首行无 ``#`` 前缀的「META ...」（其他 Agent 生成 TXT 时常漏 #）。
    """
    meta: dict[str, str] = {}
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        # 进正文：以「第」开头是条款，停止解析 META（容错：不要求注释必须以 # 开头）
        if s.startswith("第") and _ARTICLE.match(s):
            break
        m = _META_LINE.match(s)
        if m:
            for kv in _META_KV.finditer(m.group(1)):
                meta[kv.group(1)] = kv.group(2)
    return meta


def split_law(text: str) -> list[tuple[str, str]]:
    """按"第X条"正则切分；返回 [(article_no, full_body), ...]。

    full_body 包含 article_no 前缀，便于嵌入时保留条号语义。

    交叉引用拼回：法条正文常含"本法第五百一十条"这类对他条的引用（前引/后引都有），
    朴素切分会把它们误切成新条（一条法条碎成多段、污染向量库）。真实法条条号**严格连续
    递增**，故：候选条号 == 上一条 + 1 才认作新条起点，否则拼回上一条正文。无法解析为
    数值的条号（如"第X条之一"）保守起新条（保持旧行为，不强行拼回）。
    """
    parts = _ARTICLE.split(text)
    out: list[tuple[str, str]] = []
    last_n: int | None = None
    i = 1
    while i < len(parts):
        no = parts[i].strip()
        body = parts[i + 1].strip() if i + 1 < len(parts) else ""
        i += 2
        if not body:
            continue
        n = article_no_to_int(no)
        if out and n is not None and last_n is not None and n != last_n + 1:
            # 交叉引用/编章节标题误切（条号非"上一条+1"）→ 拼回上一条正文
            prev_no, prev_body = out[-1]
            out[-1] = (prev_no, f"{prev_body}\n{no} {body}".strip())
            continue
        out.append((no, f"{no} {body}".strip()))
        if n is not None:
            last_n = n
    return out


@dataclass
class LawFileMeta:
    """单个法条文件的扫描结果（库清单展示用）。"""
    file: str                       # 文件名（如 民法典合同编.txt）
    law_name: str                   # META.law_name 或文件名 stem
    article_count: int              # 文本中切出的条数
    effective: str | None           # META.effective
    source: str | None              # META.source
    version: str | None             # META.version
    status: str | None              # META.status
    imported: bool                  # 是否已入库（law_chunk 中存在 law_name）
    imported_chunks: int            # 已入库 chunk 数


@traced
def scan_law_library(db: Session, laws_dir: Path = DEFAULT_LAWS_DIR) -> list[LawFileMeta]:
    """动态扫盘：列出 ``data/laws/*.txt`` 每个文件 + 是否已入库。

    法务/管理员将新法律 TXT 丢进 laws_dir 即出现在 UI 清单，无需写死索引。
    """
    laws_dir = Path(laws_dir)
    if not laws_dir.exists():
        return []
    # 已入库统计：按 law_name 汇总 chunk 数
    rows = db.execute(
        select(LawChunk.law_name, func.count()).group_by(LawChunk.law_name)
    ).all()
    imported_count: dict[str, int] = {name: int(n) for name, n in rows}

    results: list[LawFileMeta] = []
    for f in sorted(laws_dir.glob("*.txt")):
        text = f.read_text(encoding="utf-8", errors="replace")
        meta = _parse_meta(text)
        law_name = meta.get("law_name") or f.stem
        articles = split_law(text)
        n_imported = imported_count.get(law_name, 0)
        results.append(LawFileMeta(
            file=f.name, law_name=law_name, article_count=len(articles),
            effective=meta.get("effective"), source=meta.get("source"),
            version=meta.get("version"), status=meta.get("status"),
            imported=n_imported > 0, imported_chunks=n_imported,
        ))
    return results


@traced
def import_one_law(db: Session, file_path: Path, *, embedder: Embedder | None = None,
                   dim: int | None = None) -> dict:
    """单文件导入：解析 META → 切分 → 嵌入 → 幂等写 law_chunk（按 law_name 删后重建）。

    返回 ``{law_name, file, chunks, source, version}``；用于 ``POST /laws/build/{stem}``。
    """
    if embedder is None:
        # 默认走共享工厂：BGE（语义）优先，未装降级 HashEmbedder。
        # 与 deps.get_retriever 同一选择逻辑，保证"入库向量 = 检索查询向量"嵌入器一致。
        from app.core.legal.embedder_factory import default_embedder
        embedder = default_embedder(dim=dim) if dim else default_embedder()

    text = file_path.read_text(encoding="utf-8", errors="replace")
    meta = _parse_meta(text)
    law_name = meta.get("law_name") or file_path.stem
    articles = split_law(text)
    if not articles:
        return {"law_name": law_name, "file": file_path.name, "chunks": 0,
                "source": meta.get("source"), "version": meta.get("version")}
    db.execute(delete(LawChunk).where(LawChunk.law_name == law_name))   # 幂等重建
    vecs = embedder.embed([body for _, body in articles])
    source = meta.get("source") or file_path.name
    version = meta.get("version") or "v1"
    for (no, body), vec in zip(articles, vecs):
        db.add(LawChunk(law_name=law_name, article_no=no, text=body,
                        source=source, version=version, embedding=vec))
    db.commit()
    return {"law_name": law_name, "file": file_path.name, "chunks": len(articles),
            "source": source, "version": version}


@traced
def build_law_kb(db: Session, laws_dir: Path = DEFAULT_LAWS_DIR, *,
                 embedder: Embedder | None = None, dim: int | None = None) -> int:
    """全量重建：遍历 ``data/laws/*.txt`` 逐个 ``import_one_law``，返回总 chunk 数。"""
    laws_dir = Path(laws_dir)
    total = 0
    for f in sorted(laws_dir.glob("*.txt")):
        res = import_one_law(db, f, embedder=embedder, dim=dim)
        total += int(res.get("chunks") or 0)
    return total


@traced
def delete_law(db: Session, law_name: str) -> int:
    """按 law_name 删除已入库的所有 chunk（管理员）。返回删除行数。"""
    res = db.execute(delete(LawChunk).where(LawChunk.law_name == law_name))
    db.commit()
    return res.rowcount or 0
