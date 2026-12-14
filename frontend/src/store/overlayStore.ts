/* 浮层队列（单例）：同一时刻只允许一个「非模态引导浮层」（StepTip / Hint）可见，
   模态 Dialog 打开期间引导类浮层一律让位。
   为什么用订阅式 store 而不是在 effect 里一次性查 DOM：Dialog 可能在气泡展开之后才打开，
   一次性检查会让气泡盖在弹窗上；订阅后 Dialog 开关会触发气泡重新判定。 */
import { useEffect } from "react";
import { create } from "zustand";

interface OverlayState {
  /** 当前打开的模态 Dialog 数量（Dialog 挂载即计数，卸载即减）。 */
  dialogs: number;
  /** 当前占用「引导浮层位」的持有者 id；null = 空闲。 */
  floatingId: string | null;
  dialogOpened: () => void;
  dialogClosed: () => void;
  /** 抢占浮层位：用户主动点开的 Hint 优先于自动弹出的 StepTip，被挤掉的一方在位置释放后会重新申请。 */
  claim: (id: string) => void;
  release: (id: string) => void;
}

export const useOverlayStore = create<OverlayState>((set) => ({
  dialogs: 0,
  floatingId: null,
  dialogOpened: () => set((s) => ({ dialogs: s.dialogs + 1 })),
  dialogClosed: () => set((s) => ({ dialogs: Math.max(0, s.dialogs - 1) })),
  claim: (id) => set({ floatingId: id }),
  release: (id) => set((s) => (s.floatingId === id ? { floatingId: null } : s)),
}));

/** 模态层（Dialog / 命令面板 / 纠错弹窗）打开期间登记一次，引导类浮层据此让位。 */
export function useModalRegistration(open: boolean) {
  useEffect(() => {
    if (!open) return;
    const { dialogOpened, dialogClosed } = useOverlayStore.getState();
    dialogOpened();
    return dialogClosed;
  }, [open]);
}
