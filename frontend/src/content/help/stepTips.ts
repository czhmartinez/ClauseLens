/* 到步提示（StepTip，反馈 6b）：用户进展到某一步时自动展开一次的针对性引导。
   纯数据驱动；每条仅首访弹一次（「知道了」写 localStorage 标记，永不复弹）。
   v1 落点保守（宁少勿滥）：接入页 3 步 + 审查页 1 条 + 修改建议页 1 条。 */

export interface StepTipDef {
  step: string;        // 标记键（localStorage st-steptip-v1:{name}:{step}）
  title: string;
  body: string;
  termKey?: string;    // 命中术语词典出「词典详解 →」
}

export const STEP_TIPS: Record<string, StepTipDef> = {
  "intake-parse": {
    step: "intake-parse",
    title: "① 内容解析",
    body: "粘贴或导入原文后点「① 内容解析」，抽取主体/价税/日期等要素。合同类型会按内容自动判定预填（AI 徽标项），点 chip 可改——类型决定内规命中哪套规则集。",
    termKey: "合同类型",
  },
  "intake-internal": {
    step: "intake-internal",
    title: "② 内规审查",
    body: "点「② 内规审查」逐条判定公司内规，进度条是真实逐条进度（可中途离开再回来）。判「违反/需确认」的条目会落到审查页问题卡。",
    termKey: "内规",
  },
  "intake-legal": {
    step: "intake-legal",
    title: "③ 常法审查",
    body: "点「③ 常法审查」做法律法规风险研判（单次模型调用，约 1 分钟）。结果是法律参考而非法律意见；法条依据来自检索，命不中会如实标注，绝不编造。",
    termKey: "常法",
  },
  "review-jump": {
    step: "review-jump",
    title: "问题 ↔ 原文联动",
    body: "点左侧任意问题卡，右侧原文自动跳转并只高亮那一处；也可切「全文标注」看全部批注。确定性规则（价税勾稽等）是纯代码计算，必可信。",
    termKey: "确定性规则",
  },
  "revision-decide": {
    step: "revision-decide",
    title: "逐条定夺",
    body: "对每条修订建议点左「采纳」或右「不采纳」即可（点已选卡可撤销）。决策会落库留痕并注入 AI 建议稿：采纳的必改、驳回的明确不改。",
    termKey: "门槛结论",
  },
};
