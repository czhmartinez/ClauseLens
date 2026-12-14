import type { ReviewResult } from "@/lib/types";
import type { DiffStatus } from "@/lib/redlineDiff";

// 修改建议稿生成的「修订标注规则」指令（交 /draft 生成带修订标记的完整合同）。
export const REDLINE_STYLE =
  "请输出修订后的【完整合同】（保留全部条款，不要只列问题清单）。修订标注方式：" +
  "① 新增内容用【新增】或【新增 N】标注；② 整条新增的条款用【新增条款】+ 标题；" +
  "③ 对原条款的修改，保留原文并在其后给出修订后的表述；④ 调整条款顺序/编号时在新条款后注明（原第X条）；" +
  "⑤ 针对审查发现的合规缺口（数据合规、知识产权归属、廉洁合规、保密、违约责任、不可抗力、通知送达等）补充相应【新增条款】。" +
  "⑥ 修订意见里【必改 · 法务已采纳】的条目必须落实到修订稿；【法务已驳回 · 明确不要修改】的条目不得修改；" +
  "其余条目由你判断是否需修改（可改可不改的标注理由）。";

// 把审查结果（内规违反/需确认 + 常法风险）组装成问题清单文本，作为修订意见喂给 /draft。
// 数据全部来自审查结果（grounded，不编造，红线3）。
// decisions：修改建议页逐条采纳/驳回的拍板（键与 buildDiffItems 的 id 一致：int-{rule_id} / leg-{i}）——
// 采纳=必改（正向纠错），驳回=明确不要修改，待定=交模型判断。
export function assembleRevisions(
  result: ReviewResult,
  decisions: Record<string, DiffStatus> = {},
): string {
  const L: string[] = [];
  const rejected: string[] = [];
  const iv = result.internal.filter((r) => r.status === "违反" || r.status === "需确认");
  if (iv.length) {
    L.push("【内规审查问题点 · 需在合同中落实整改】");
    iv.forEach((r, i) => {
      const d = decisions[`int-${r.rule_id}`];
      if (d === "rejected") {
        rejected.push(`内规「${r.name}」：${r.reason || r.evidence || ""}`);
        return;
      }
      const tag = d === "accepted" ? "【必改 · 法务已采纳】" : "【待定 · 请判断是否需改】";
      L.push(`${i + 1}. [${r.status}]${tag} ${r.name}：${r.reason || r.evidence || ""}`);
      if (r.remediation) L.push(`   整改方向：${r.remediation}`);
    });
  }
  if (result.legal.risks.length) {
    L.push("【常规法律审查问题点】");
    result.legal.risks.forEach((r, i) => {
      const d = decisions[`leg-${i}`];
      if (d === "rejected") {
        rejected.push(`常法「${r.issue || ""}」：${r.problematic_text || ""}`);
        return;
      }
      const tag = d === "accepted" ? "【必改 · 法务已采纳】" : "【待定 · 请判断是否需改】";
      L.push(`${i + 1}. [${r.level}]${tag} ${r.issue || ""}`);
      if (r.suggestion) L.push(`   建议：${r.suggestion}`);
      if (r.revised_text) L.push(`   建议条款：${r.revised_text}`);
    });
  }
  if (rejected.length) {
    L.push("【法务已驳回 · 明确不要修改】");
    rejected.forEach((x) => L.push(`· ${x}`));
  }
  return L.join("\n");
}
