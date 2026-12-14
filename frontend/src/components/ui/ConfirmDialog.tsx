import { tr } from "@/locale/language";
import { useCallback, useEffect, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Dialog, DialogBody, DialogFooter, DialogHeader } from "@/components/ui/Dialog";

export interface ConfirmOptions {
  title?: string;
  message: string;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
}

interface PendingConfirm extends ConfirmOptions {
  resolve: (ok: boolean) => void;
}

let _openConfirm: ((opts: PendingConfirm) => void) | null = null;

/**
 * 非阻塞确认弹窗（替代浏览器原生 window.confirm）。
 * 支持传入纯字符串消息或结构化配置，返回 Promise<boolean>。
 */
export function confirmDialog(input: string | ConfirmOptions): Promise<boolean> {
  const opts: ConfirmOptions = typeof input === "string" ? { message: input } : input;
  if (!_openConfirm) {
    return Promise.resolve(true);
  }
  return new Promise<boolean>((resolve) => {
    _openConfirm?.({ ...opts, resolve });
  });
}

export function useConfirmDialog() {
  return useCallback((input: string | ConfirmOptions) => confirmDialog(input), []);
}

export function ConfirmDialogHost() {
  const [pending, setPending] = useState<PendingConfirm | null>(null);

  useEffect(() => {
    _openConfirm = (item) => setPending(item);
    return () => {
      _openConfirm = null;
    };
  }, []);

  const close = useCallback((ok: boolean) => {
    setPending((cur) => {
      if (cur) cur.resolve(ok);
      return null;
    });
  }, []);

  useEffect(() => {
    if (!pending) return;
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.preventDefault();
        close(false);
      } else if (e.key === "Enter") {
        e.preventDefault();
        close(true);
      }
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [pending, close]);

  if (!pending) return null;

  const isDanger = pending.danger ?? /删除|清除|不可恢复|不可撤销|覆盖/.test(pending.message);
  const title = pending.title ?? (isDanger ? "确认操作" : "请确认");

  return (
    <Dialog open={true} onClose={() => close(false)} className="max-w-md">
      <DialogHeader>
        <div className="text-base font-medium text-[var(--theme-text)]">{tr(title)}</div>
      </DialogHeader>
      <DialogBody>
        <p className="whitespace-pre-line text-[13.5px] leading-relaxed text-[var(--theme-text-2)]">
          {tr(pending.message)}
        </p>
      </DialogBody>
      <DialogFooter className="flex items-center justify-end gap-2">
        <Button variant="secondary" size="sm" onClick={() => close(false)}>
          {tr(pending.cancelLabel ?? "取消")}
        </Button>
        <Button variant={isDanger ? "danger" : "primary"} size="sm" onClick={() => close(true)}>
          {tr(pending.confirmLabel ?? (isDanger ? "确认" : "继续"))}
        </Button>
      </DialogFooter>
    </Dialog>
  );
}
