/* P1.3 结构化红线 diff：条款级 before/after 对照 + 行级 diff + 单条采纳/驳回生成定稿。
 *
 * 与旧"模型在文本里插【新增】标记再正则染色"的本质区别：
 * - 数据来自**审查结果的结构化 before/after**（内规 evidence→remediation、常法 problematic_text→revised_text/suggestion），
 *   不依赖模型输出括号标记，定位与内容可追溯、可逐条决策。
 * - 行级 diff 用 LCS（最长公共子序列）算 token 级增删，逐条"采纳/驳回"后重排出最终修订稿。
 * 红线3：原文原样保留（before 不臆改）；建议文本来自审查/起草输出，不编造。
 */

export interface DiffToken {
  text: string;
  type: "same" | "del" | "ins";
}

export interface DiffHunk {
  before: string;          // 原文（problematic/evidence）
  after: string;           // 建议（remediation/revised_text/suggestion）
  tokens: DiffToken[];     // before→after 的 token 级 diff（行内增删）
}

export type DiffStatus = "pending" | "accepted" | "rejected";

export interface DiffItem {
  id: string;
  source: "internal" | "legal";
  title: string;           // 规则名 / 常法问题
  level: string;           // 违反|需确认 / 高|中|低
  basis?: string;          // 内规 condition / 常法 legal_basis
  hunk: DiffHunk;
  // 决策留痕定位（对齐 /feedback 端点约定：内规=rule_id，常法=legal-{i}）
  targetType: "internal_rule" | "legal_risk";
  targetKey: string;
}

/* ---- token 级 LCS diff（按"词/字"切分） ---- */

function tokenize(s: string): string[] {
  // 中文按字、英文/数字按词，保留边界，便于行内对照。
  return s.match(/[A-Za-z0-9]+(?:\.[0-9]+)?|[一-鿿]|\s+|[^\sA-Za-z0-9一-鿿]/g) ?? [];
}

export function diffTokens(before: string, after: string): DiffToken[] {
  const a = tokenize(before);
  const b = tokenize(after);
  const m = a.length, n = b.length;
  // LCS 动态规划
  const dp: number[][] = Array.from({ length: m + 1 }, () => new Array<number>(n + 1).fill(0));
  for (let i = m - 1; i >= 0; i--) {
    for (let j = n - 1; j >= 0; j--) {
      dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }
  const out: DiffToken[] = [];
  let i = 0, j = 0;
  const push = (text: string, type: DiffToken["type"]) => {
    if (!text) return;
    const last = out[out.length - 1];
    if (last && last.type === type) last.text += text;
    else out.push({ text, type });
  };
  while (i < m && j < n) {
    if (a[i] === b[j]) { push(a[i], "same"); i++; j++; }
    else if (dp[i + 1][j] >= dp[i][j + 1]) { push(a[i], "del"); i++; }
    else { push(b[j], "ins"); j++; }
  }
  while (i < m) push(a[i++], "del");
  while (j < n) push(b[j++], "ins");
  return out;
}

/* ---- 从审查结果构建 diff 条目 ---- */

interface InternalLike {
  rule_id: string; name: string; status: string; condition?: string | null;
  evidence?: string | null; reason?: string | null; remediation?: string | null;
}
interface LegalLike {
  level: string; issue?: string | null; clause_ref?: string | null;
  problematic_text?: string | null; legal_basis?: string | null;
  suggestion?: string | null; revised_text?: string | null;
}

export function buildDiffItems(result: {
  internal: InternalLike[];
  legal: { risks: LegalLike[] };
}): DiffItem[] {
  const items: DiffItem[] = [];
  for (const r of result.internal) {
    if (r.status !== "违反" && r.status !== "需确认") continue;
    const before = (r.evidence ?? r.reason ?? "").trim();
    const after = (r.remediation ?? "").trim();
    if (!before && !after) continue;
    items.push({
      id: `int-${r.rule_id}`, source: "internal", title: r.name, level: r.status,
      basis: r.condition ?? undefined,
      hunk: { before, after, tokens: diffTokens(before, after) },
      targetType: "internal_rule", targetKey: r.rule_id,
    });
  }
  result.legal.risks.forEach((rk, i) => {
    const before = (rk.problematic_text ?? "").trim();
    const after = (rk.revised_text ?? rk.suggestion ?? "").trim();
    if (!before && !after) return;
    items.push({
      id: `leg-${i}`, source: "legal", title: rk.issue ?? `${rk.level}风险`, level: rk.level,
      basis: rk.legal_basis ?? undefined,
      hunk: { before, after, tokens: diffTokens(before, after) },
      targetType: "legal_risk", targetKey: `legal-${i}`,
    });
  });
  return items;
}

/* ---- 单条采纳/驳回 → 重排快速预览稿 ---- */

export interface ApplyReport {
  text: string;
  applied: number;        // 成功应用（替换 + 文末新增）
  rejected: number;       // 被驳回未应用
  anchorMissing: number;  // 已采纳但原文锚点未定位，跳过不静默改错
}

export function applyDecisions(
  fullText: string,
  items: DiffItem[],
  decisions: Record<string, DiffStatus>,
  // 锚点定位器：默认裸 includes（等价旧行为）；调用方注入三级回退定位（如 findInText，
  // 仅 exact 级可用于替换——窗口/截断级覆盖区间含原文被省略内容，替换会删改原文）。
  locate?: (full: string, needle: string) => [number, number] | null,
): ApplyReport {
  const find = locate ?? ((full: string, needle: string) => {
    const i = full.indexOf(needle);
    return i >= 0 ? [i, i + needle.length] : null;
  });
  let text = fullText;
  let applied = 0, rejected = 0, anchorMissing = 0;
  for (const it of items) {
    const st = decisions[it.id] ?? "pending";
    if (st === "rejected") { rejected++; continue; }
    if (st !== "accepted") continue;   // 待定不应用
    const { before, after } = it.hunk;
    if (before && after) {
      const span = find(fullText, before);
      if (span) {
        // 用函数回调替换：规避 after 含 $& 等被 String.replace 当替换模式解析
        text = text.replace(fullText.slice(span[0], span[1]), () => after);
        applied++;
      } else {
        anchorMissing++;   // 锚点找不到，跳过不静默改错
      }
    } else if (!before && after) {
      // 无原文锚点的新增建议：追加到文末（人工再调位置）
      text += `\n\n【新增】${after}`;
      applied++;
    } else {
      anchorMissing++;
    }
  }
  return { text, applied, rejected, anchorMissing };
}
