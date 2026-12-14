import {tr, trf} from "@/locale/language";
/* 首次登录引导：目标导向极简短序列（非巡检式 tour）。仅首登弹出，可跳过；
   帮助中心页脚/⌘K 可再次唤出。已看标记=localStorage st-onboarded-v1:{name}。 */
import { ClipboardList, FileText, Gauge, ListChecks } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";

import { Dialog, DialogBody, DialogFooter, DialogHeader } from "@/components/ui/Dialog";
import { useAuthStore } from "@/store/authStore";
import { useHelpStore } from "@/store/helpStore";

interface Step { title: string; body: string; to?: string; toLabel?: string; icon: typeof FileText }

const COMMON_TAIL: Step = {
  title: "随手可得的帮助", icon: ClipboardList,
  body: "任何页面点右上角圆圈问号：「本页怎么读」讲清当前页，「术语词典」收录全部业务术语。这个引导也可以从那里再次唤出。",
};

// 反馈 6a：首登引导裁为「只讲怎么启动」（1 步）+ 帮助入口（COMMON_TAIL）。
// 原「看结论/收尾/定夺」等步骤迁移为到步提示（StepTip）——用户在操作到那一步时才看到对应引导。
const STEPS_BY_ROLE: Record<string, Step[]> = {
  业务: [
    { title: "发起一份审查", icon: FileText, to: "/intake", toLabel: "去接入",
      body: "合同接入页粘贴文本或上传 .docx，在「执行到」里选好范围（关键信息 / 内规审查 / 常法审查），点「一键审查」从解析起连跑到所选那一步；没选上的步骤之后可单独点。每步显示真实用时，期间会即时弹出该步的操作提示。" },
    COMMON_TAIL,
  ],
  法务: [
    { title: "双层审查的理念", icon: ListChecks, to: "/intake", toLabel: "去接入",
      body: "内规优先 + 常规法律，两层维度显式不重叠。每条问题标判定方式与依据：确定性=纯代码必可信；命不到依据会如实标注，绝不编造法条。接入后点「一键审查」先出内规结论，需要法律意见再点「常法审查」。" },
    COMMON_TAIL,
  ],
  财务: [
    { title: "首页看金额口径", icon: Gauge, to: "/", toLabel: "看首页",
      body: "驾驶舱 KPI 全是落库实测值：本期审查量、高危拦截、平均出解、期间合同金额。「待我确认」在等你拍板。发起审查去「合同接入」，点「一键审查」即可。" },
    COMMON_TAIL,
  ],
  管理员: [
    { title: "角色与导航", icon: ListChecks, to: "/settings", toLabel: "去设置",
      body: "左侧导航分「工作流」与「系统」两组；右侧 header 有 ⌘K 命令面板、帮助中心和中英文切换。你的账号看得到全部管理页。发起审查去「合同接入」。" },
    COMMON_TAIL,
  ],
};

export function OnboardingDialog() {
  const { onboardingOpen, finishOnboarding } = useHelpStore();
  const user = useAuthStore((s) => s.user);
  const [step, setStep] = useState(0);
  const steps = STEPS_BY_ROLE[user?.role ?? ""] ?? STEPS_BY_ROLE["业务"];
  const cur = steps[Math.min(step, steps.length - 1)];
  const last = step >= steps.length - 1;

  const done = () => { finishOnboarding(user?.name); setStep(0); };

  return (
    <Dialog open={onboardingOpen} onClose={done} className="max-w-md">
      <DialogHeader>
        <div className="eyebrow text-[var(--theme-text-muted)]">{"" + tr("新手引导 ·") + " "}{tr(user?.role ?? "")}</div>
        <div className="mt-1 text-base font-medium text-[var(--theme-text)]">{"" + tr("欢迎使用合同智能审查") + ""}</div>
      </DialogHeader>
      <DialogBody>
        <div className="flex items-start gap-3.5">
          <div className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-[var(--theme-primary-soft)] text-[var(--theme-primary)]">
            <cur.icon size={19} aria-hidden />
          </div>
          <div className="min-w-0">
            <div className="text-sm font-medium text-[var(--theme-text)]">{tr(cur.title)}</div>
            <p className="mt-1.5 text-[13px] leading-relaxed text-[var(--theme-text-2)]">{tr(cur.body)}</p>
            {cur.to && (
              <Link to={cur.to} onClick={done}
                className="mt-2.5 inline-flex items-center gap-1 text-[13px] font-medium text-[var(--theme-primary)] hover:text-[var(--theme-primary-hover)]">
                {tr(cur.toLabel ?? "去看看")} →
              </Link>
            )}
          </div>
        </div>
      </DialogBody>
      <DialogFooter className="flex items-center justify-between">
        <div className="flex gap-1.5" aria-label={trf("第 __0__ 步，共 __1__ 步", [step + 1, steps.length])}>
          {steps.map((_, i) => (
            <span key={i} className={`h-1.5 rounded-full transition-all ${i === step ? "w-5 bg-[var(--theme-primary)]" : "w-1.5 bg-[var(--theme-surface-3)]"}`} />
          ))}
        </div>
        <div className="flex items-center gap-2">
          <button onClick={done}
            className="rounded-md px-3 py-1.5 text-xs text-[var(--theme-text-3)] hover:text-[var(--theme-text)]">{"" + tr("跳过") + "          "}</button>
          <button onClick={() => (last ? done() : setStep((s) => s + 1))}
            className="rounded-md bg-[var(--theme-primary)] px-4 py-1.5 text-xs font-medium text-[var(--theme-text-on-primary)] hover:bg-[var(--theme-primary-hover)]">
            {last ? tr("开始使用") : tr("下一步")}
          </button>
        </div>
      </DialogFooter>
    </Dialog>
  );
}
