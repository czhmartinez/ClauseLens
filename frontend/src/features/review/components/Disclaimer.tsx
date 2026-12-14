import { tr } from "@/locale/language";
export function Disclaimer() {
  // 左侧强调条原 border-l-brass 引用不存在的 token（塌成默认灰），修为桥接 warning 金——
  // brass（黄铜）语义即暖金，ClauseLens 下 --theme-warning=#C58A2E 最接近原设计意图。
  return (
    <div className="mt-4 rounded-md border-l-4 border-l-[var(--theme-warning)] border border-border-strong bg-surface px-3.5 py-2.5 text-[13.5px] leading-relaxed text-text-2">{"" + tr("内规结论基于") + ""}<b className="font-medium text-text">{"" + tr("公司规则库") + ""}</b>{"" + tr("；法律结论由 AI 生成、") + "      "}<b className="font-medium text-text">{"" + tr("不构成法律意见") + ""}</b>{"" + tr("。高价值或外法域合同请经法务及外部律师复核。") + "    "}</div>
  );
}
