"""质量门槛与 go/no-go 闸门（T9.4，PRD §8）。

对齐业内最高标准（开放问题④由业务决策层拍板）：硬指标零容忍 / 高危召回优先，达不到即
no-go、转人工/外部律所。规则即数据：阈值全在 `data/eval/quality_gate.json`，改阈值不改码。

闸门逻辑（PRD §8.4）：全部硬指标达标 → go；任一硬指标未达或数据不足或较基线回归 → no-go。
目标指标（Q2/Q7）不单独阻断放量，但会标出待打磨。分合同类型放量（FR-8-05）：仅 verdict=go
的类型可放量。回归门槛（FR-8-06）：任一指标较基线变差即 no-go，防"越改越差"。

纯函数、无 DB 依赖，便于边界测试。
"""
from __future__ import annotations

from app.request_tracing import traced

import json
from pathlib import Path

DEFAULT_STANDARD_FILE = Path(__file__).resolve().parents[2] / "data" / "eval" / "quality_gate.json"


@traced
def load_gate_standard(path: str | Path | None = None) -> dict:
    return json.loads(Path(path or DEFAULT_STANDARD_FILE).read_text(encoding="utf-8"))


def _passes(op: str, value: float, threshold: float) -> bool:
    return value >= threshold if op == ">=" else value <= threshold


def _is_regression(op: str, current, base, tol: float = 1e-9) -> bool:
    """回归=当前较基线更差。">=" 指标越大越好→变小即回归；"<=" 指标越小越好→变大即回归。"""
    if current is None or base is None:
        return False
    return (current < base - tol) if op == ">=" else (current > base + tol)


@traced
def evaluate_quality_gate(metrics: dict, *, standard: dict | None = None, baseline: dict | None = None) -> dict:
    """对一组指标出闸门结论。metrics: {key: value|None}；baseline: 同形（回归对比，可缺）。"""
    standard = standard or load_gate_standard()
    base = baseline or {}
    items: list[dict] = []
    hard_fail: list[str] = []
    hard_missing: list[str] = []
    target_fail: list[str] = []
    regressions: list[str] = []

    for m in standard["metrics"]:
        key, op, thr, kind = m["key"], m["op"], m["threshold"], m["kind"]
        val = metrics.get(key)
        passed = None if val is None else _passes(op, val, thr)
        base_val = base.get(key)
        regressed = _is_regression(op, val, base_val)
        items.append({
            "key": key, "name": m["name"], "op": op, "threshold": thr, "kind": kind,
            "scope": m.get("scope"), "value": val, "pass": passed,
            "baseline": base_val, "regressed": regressed, "rationale": m.get("rationale"),
        })
        if kind == "hard":
            if passed is None:
                hard_missing.append(key)
            elif passed is False:
                hard_fail.append(key)
        elif passed is False:
            target_fail.append(key)
        if regressed:
            regressions.append(key)

    if hard_fail:
        verdict, reason = "no-go", f"硬指标未达标：{', '.join(hard_fail)}"
    elif hard_missing:
        verdict, reason = "no-go", f"硬指标数据不足（需法务金标准/真模型实测）：{', '.join(hard_missing)}"
    elif regressions:
        verdict, reason = "no-go", f"较基线回归（防越改越差）：{', '.join(regressions)}"
    else:
        tail = f"（目标项待打磨：{', '.join(target_fail)}）" if target_fail else ""
        verdict, reason = "go", "全部硬指标达标" + tail

    return {
        "standard": standard.get("standard"),
        "standard_version": standard.get("version"),
        "verdict": verdict,
        "reason": reason,
        "hard_fail": hard_fail,
        "hard_missing": hard_missing,
        "target_fail": target_fail,
        "regressions": regressions,
        "items": items,
    }


@traced
def quality_report(
    overall_metrics: dict,
    by_ctype: dict | None = None,
    *,
    standard: dict | None = None,
    baseline: dict | None = None,
) -> dict:
    """完整质量门槛报告：总闸（含回归）+ 分合同类型放量门槛。"""
    standard = standard or load_gate_standard()
    overall = evaluate_quality_gate(overall_metrics, standard=standard, baseline=baseline)
    per_type = {
        ct: evaluate_quality_gate(mt, standard=standard) for ct, mt in (by_ctype or {}).items()
    }
    releasable = [ct for ct, r in per_type.items() if r["verdict"] == "go"]
    blocked = [ct for ct, r in per_type.items() if r["verdict"] != "go"]
    return {
        "overall": overall,
        "by_ctype": per_type,
        "releasable_ctypes": releasable,   # 仅这些类型可放量上线（FR-8-05）
        "blocked_ctypes": blocked,         # 其余保持灰度/不上线，转人工/外审
    }


def _fmt(value) -> str:
    if value is None:
        return "—（待数据）"
    return f"{value:.4g}"


@traced
def render_report_md(report: dict) -> str:
    """渲染人类可读的 go/no-go 报告（PRD §8.4：闸门结论与指标报告留档）。"""
    ov = report["overall"]
    lines = [
        "# 质量门槛报告 · go/no-go",
        "",
        f"**标准**：{ov.get('standard')}（v{ov.get('standard_version')}）　**总闸**：**{ov['verdict'].upper()}** — {ov['reason']}",
        "",
        "| 指标 | 性质 | 适用 | 实测 | 门槛 | 结论 |",
        "|---|---|---|---|---|---|",
    ]
    label = {"hard": "硬指标", "target": "目标"}
    pass_label = {True: "✅ 达标", False: "❌ 未达", None: "⚠️ 待数据"}
    for it in ov["items"]:
        lines.append(
            f"| {it['name']} | {label.get(it['kind'], it['kind'])} | {it.get('scope') or ''} | "
            f"{_fmt(it['value'])} | {it['op']} {it['threshold']:.4g} | {pass_label[it['pass']]}"
            f"{' · 回归' if it['regressed'] else ''} |"
        )
    if report.get("releasable_ctypes") or report.get("blocked_ctypes"):
        lines += [
            "",
            "## 分合同类型放量（FR-8-05）",
            f"- 可放量（go）：{', '.join(report['releasable_ctypes']) or '（无）'}",
            f"- 暂不放量（no-go，转人工/外审）：{', '.join(report['blocked_ctypes']) or '（无）'}",
        ]
    return "\n".join(lines)
