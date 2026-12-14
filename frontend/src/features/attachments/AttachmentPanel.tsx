import {getLocale, tr, trf} from "@/locale/language";
/* 附件核对：定标单、评审表、结算单与价格清单按原文字段逐项比对。

   接入页与审查页共用。比对结果每次读取都由后端按当前合同事实重算，前端不缓存结论。 */
import { useCallback, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { ApiError, api } from "@/lib/api";
import type { AttachmentCheck, AttachmentItem, AttachmentsResponse, AttachmentStatus, AwardCheck, AwardPlace, FormAlignment, FormAlignmentParty, SettlementCheck } from "@/lib/types";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Select";
import { confirmDialog } from "@/components/ui/ConfirmDialog";
import { toast } from "@/components/ui/feedback";
import { useFeatureVisible } from "@/store/featureStore";

const PANEL_R = "rounded-[var(--theme-radius-lg)]";
const PANEL_SHADOW = { boxShadow: "var(--theme-shadow-sm)" } as const;
const ACCEPT = ".doc,.docx,.pdf,.xlsx,.txt,.png,.jpg,.jpeg";

type Tone = "neutral" | "primary" | "success" | "warning" | "danger";

const STATUS_TONE: Record<AttachmentStatus, Tone> = {
  核对一致: "success",
  存在不一致: "danger",
  需人工确认: "warning",
  仅存档: "neutral",
  解析失败: "danger",
};
const CHECK_TONE: Record<AttachmentCheck["status"], Tone> = { 一致: "success", 不一致: "danger", 需确认: "warning" };
const CHECK_ORDER: Record<AttachmentCheck["status"], number> = { 不一致: 0, 需确认: 1, 一致: 2 };
const SECTIONS: { status: AttachmentCheck["status"]; title: string; dot: string }[] = [
  { status: "不一致", title: "不匹配", dot: "bg-[var(--theme-danger)]" },
  { status: "需确认", title: "需确认", dot: "bg-[var(--theme-warning)]" },
  { status: "一致", title: "匹配", dot: "bg-[var(--theme-success)]" },
];
const PREVIEW_NAMES = 3;
const SUMMARY_ORDER: AttachmentStatus[] = ["存在不一致", "需人工确认", "核对一致", "仅存档", "解析失败"];

function errText(e: unknown): string {
  if (e instanceof ApiError) {
    try {
      const j = JSON.parse(e.message);
      if (j?.detail) return String(j.detail);
    } catch { /* 非 JSON */ }
    return `请求失败（${e.status}）`;
  }
  return "请求失败，请确认后端在运行。";
}

function fmtSize(n: number | null): string {
  if (!n) return "";
  return n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;
}

function sourceText(a: AttachmentItem): string {
  if (a.kind_source === "manual") return a.kind_reason || "手动指定";
  if (a.kind_source === "filename" || a.kind_source === "content") return `自动识别：${a.kind_reason}`;
  return a.kind_reason || "";
}

function parseText(a: AttachmentItem): string {
  const p = a.parse;
  const parts: string[] = [];
  if (p.pages) parts.push(p.truncated ? `共 ${p.pages} 页，只解析前 ${p.parsed_pages} 页` : `${p.pages} 页`);
  else if (p.truncated) parts.push("内容较长，只解析了前面部分");
  if (p.ocr) parts.push("扫描件 / 图片，本地 OCR 识别，数字请对照原件核对");
  return parts.join("；");
}

interface CheckGroup {
  subject: string;
  status: AttachmentCheck["status"];
  checks: AttachmentCheck[];
}

/* 同一物料的名称、规格、数量、单价归为一项，任一字段不一致整项算不匹配。 */
function groupChecks(checks: AttachmentCheck[]): CheckGroup[] {
  const groups = new Map<string, CheckGroup>();
  for (const c of checks) {
    const subject = c.subject ?? c.label;
    const g = groups.get(subject);
    if (!g) groups.set(subject, { subject, status: c.status, checks: [c] });
    else {
      g.checks.push(c);
      if (CHECK_ORDER[c.status] < CHECK_ORDER[g.status]) g.status = c.status;
    }
  }
  return [...groups.values()];
}

function fieldLabel(c: AttachmentCheck, subject: string): string {
  const prefix = `${subject} · `;
  return c.label.startsWith(prefix) ? c.label.slice(prefix.length) : c.label;
}

const ROW_TINT: Record<AttachmentCheck["status"], string> = {
  不一致: "bg-[color:color-mix(in_srgb,var(--theme-danger-bg)_60%,transparent)]",
  需确认: "bg-[color:color-mix(in_srgb,var(--theme-warning-bg)_60%,transparent)]",
  一致: "",
};
const NOTE_DOT: Record<AttachmentCheck["status"], string> = {
  不一致: "bg-[var(--theme-danger)]", 需确认: "bg-[var(--theme-warning)]", 一致: "bg-[var(--theme-success)]",
};

function Note({ status, children }: { status: AttachmentCheck["status"]; children: ReactNode }) {
  return (
    <div className="mt-1.5 flex items-start gap-1.5 text-xs text-text-2">
      <span className={`mt-[0.4rem] h-1.5 w-1.5 shrink-0 rounded-full ${NOTE_DOT[status]}`} aria-hidden />
      <span>{children}</span>
    </div>
  );
}

/* 表格的统一样式：表头浅底小字，行间与列间都有分隔线。 */
const TABLE = "w-full border-separate border-spacing-0 text-left";
const TH = "border-border bg-[var(--theme-surface-2)] px-3 py-1.5 text-xs font-normal text-text-3";
const TD = "border-t border-border px-3 py-2 align-top";
const TH_SM = "border-border bg-[var(--theme-surface-2)] px-2.5 py-1 font-normal text-text-3 whitespace-nowrap";
const TD_SM = "border-t border-border px-2.5 py-1.5 align-top";
const NUM = "text-right tabular-nums whitespace-nowrap";
/* 窄栏（审查页左栏）放不下的列：数量、含税单价在窄处并到标的物名称下面 */
const WIDE_ONLY = "hidden @[640px]:table-cell";

/* 合同、附件两列并排对照（多字段时左侧加字段列）；有问题的行整行着色，说明与原文依据放在表下。
   只用两到三列：审查页左栏很窄，再加「结论」列会被挤出可视区，结论改由行底色和标题徽标表达。 */
function CheckDetail({ checks, subject }: { checks: AttachmentCheck[]; subject: string }) {
  const single = checks.length === 1 && fieldLabel(checks[0], subject) === subject;
  // 物料名称已作为本项标题，名称一致时不再重复列出；有问题的字段排在前面
  const rows = checks
    .filter((c) => checks.length === 1 || !(c.status === "一致" && c.key.endsWith(":name")))
    .sort((a, b) => CHECK_ORDER[a.status] - CHECK_ORDER[b.status]);
  // 同一物料各字段的出处相同，去重后每个出处一行
  const seen = new Set<string>();
  const sources = rows.flatMap((c) => c.sources ?? (c.evidence ? [["", c.evidence] as [string, string]] : []))
    .filter(([who, where]) => !seen.has(who + where) && seen.add(who + where));
  const cell = "border-t border-border px-2.5 py-1.5 break-words";
  return (
    <>
      <div className={`grid ${single ? "grid-cols-2" : "grid-cols-[minmax(3.5rem,auto)_1fr_1fr]"} overflow-hidden rounded-[var(--theme-radius-sm)] border border-border text-xs tabular-nums`}>
        {!single && <div className="bg-[var(--theme-surface-2)] px-2.5 py-1 text-text-3">{"" + tr("字段") + ""}</div>}
        <div className={`${single ? "" : "border-l border-border "}bg-[var(--theme-surface-2)] px-2.5 py-1 text-text-3`}>{"" + tr("合同") + ""}</div>
        <div className="border-l border-border bg-[var(--theme-surface-2)] px-2.5 py-1 text-text-3">{"" + tr("附件") + ""}</div>
        {rows.map((c) => (
          <div key={c.key} className="contents">
            {!single && <div className={`${cell} text-text-2 ${ROW_TINT[c.status]}`}>{fieldLabel(c, subject)}</div>}
            <div className={`${cell} ${single ? "" : "border-l"} text-text ${ROW_TINT[c.status]}`}>{c.contract ?? <span className="text-text-3">—</span>}</div>
            <div className={`${cell} border-l ${c.status === "不一致" ? "font-medium text-danger" : "text-text"} ${ROW_TINT[c.status]}`}>
              {c.attachment ?? <span className="text-text-3">{"" + tr("未识别") + ""}</span>}
            </div>
          </div>
        ))}
      </div>
      {rows.filter((c) => c.status !== "一致" && c.detail).map((c) => (
        <Note key={c.key} status={c.status}>{!single && `${fieldLabel(c, subject)}：`}{c.detail}</Note>
      ))}
      {sources.length > 0 && (
        <details className="mt-1.5 text-xs text-text-3">
          <summary className="cursor-pointer select-none hover:text-text-2">{"" + tr("原文依据") + ""}</summary>
          <table className={`${TABLE} mt-1 rounded-[var(--theme-radius-sm)] border border-border text-xs`}>
            <thead><tr><th className={`${TH_SM} w-16`}>{"" + tr("出处") + ""}</th><th className={`${TH_SM} border-l`}>{"" + tr("位置") + ""}</th></tr></thead>
            <tbody>
              {sources.map(([who, where]) => (
                <tr key={who + where}>
                  <td className={`${TD_SM} text-text-2`}>{who || "—"}</td>
                  <td className={`${TD_SM} border-l break-words text-text`}>{where}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      )}
    </>
  );
}

function GroupRow({ g }: { g: CheckGroup }) {
  return (
    <li className="min-w-0 py-3">
      <div className="mb-1.5 flex items-start gap-2">
        <span className="min-w-0 break-words font-medium text-text">{g.subject}</span>
        {g.status !== "一致" && <Badge tone={CHECK_TONE[g.status]} className="shrink-0">{g.status}</Badge>}
      </div>
      <CheckDetail checks={g.checks} subject={g.subject} />
    </li>
  );
}

/* 一组核对项：默认收起，标题行列出前几项的名称，点开才显示内容。 */
function Section({ title, dot, names, children }: { title: string; dot: string; names: string[]; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const preview = names.slice(0, PREVIEW_NAMES).join("、") + (names.length > PREVIEW_NAMES ? ` 等 ${names.length} 项` : "");
  return (
    <div className="rounded-[var(--theme-radius-md)] border border-border">
      <button
        type="button"
        className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm hover:bg-[var(--theme-surface-2)]"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
      >
        <span className={`h-2 w-2 shrink-0 rounded-full ${dot}`} aria-hidden />
        <span className="shrink-0 font-medium text-text">{title} {names.length}{" " + tr("项") + ""}</span>
        <span className="min-w-0 flex-1 truncate text-text-2" title={names.join("、")}>{preview}</span>
        <span className="shrink-0 text-xs text-[var(--theme-primary)]">{open ? tr("收起") : tr("展开")}</span>
      </button>
      {open && children}
    </div>
  );
}

/* 一份附件自己的核对项：有问题的排前面，同一物料的字段归为一项。 */
function CheckList({ checks }: { checks: AttachmentCheck[] }) {
  const groups = groupChecks(checks).sort((x, y) => CHECK_ORDER[x.status] - CHECK_ORDER[y.status]);
  // 按容器宽度自动排列：宽处每行并排两三项，窄处（审查页左栏）单列；单项时也只占一格，不会把对照表拉满整行
  return (
    <ul className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,26rem),1fr))] gap-x-8 text-sm">
      {groups.map((g) => <GroupRow key={g.subject} g={g} />)}
    </ul>
  );
}

const BLOCK_STATUS: Record<AttachmentCheck["status"], AttachmentStatus> = { 一致: "核对一致", 不一致: "存在不一致", 需确认: "需人工确认" };
function Places({ places, pick }: { places: AwardPlace[]; pick: (p: AwardPlace) => string }) {
  return <>{places.map((p) => <div key={`${p.attachment_id}:${p.row}`} className="break-words" title={pick(p)}>{pick(p)}</div>)}</>;
}

/* 同名同价的几行按数量合计核对时的那条数量核对项。 */
const byTotal = (l: AwardCheck["lines"][number]) => l.checks.find((c) => c.key.startsWith("group:") && c.key.endsWith(":quantity"));

/* 合同标的物逐项：序号、标的物、数量、含税单价、对应附件、行号。有问题的项下面跟一行说明或逐字段对照。 */
function LinesTable({ lines }: { lines: AwardCheck["lines"] }) {
  return (
    <table className={`${TABLE} text-sm`}>
      <thead>
        <tr>
          <th className={`${TH} w-12 whitespace-nowrap`}>{"" + tr("序号") + ""}</th>
          <th className={`${TH} border-l`}>{"" + tr("合同标的物") + ""}</th>
          <th className={`${TH} ${WIDE_ONLY} border-l text-right`}>{"" + tr("数量") + ""}</th>
          <th className={`${TH} ${WIDE_ONLY} border-l text-right`}>{"" + tr("含税单价") + ""}</th>
          <th className={`${TH} border-l`}>{"" + tr("对应附件") + ""}</th>
          <th className={`${TH} border-l whitespace-nowrap`}>{"" + tr("所在行") + ""}</th>
        </tr>
      </thead>
      {lines.map((l, i) => {
        const ok = l.status === "一致";
        return (
          <tbody key={i}>
            <tr>
              <td className={`${TD} tabular-nums text-text-2`}>{l.no}</td>
              <td className={`${TD} border-l`}>
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <span className="min-w-0 break-words font-medium text-text">{l.subject}</span>
                  {!ok && <Badge tone={CHECK_TONE[l.status]} className="shrink-0">{l.status}</Badge>}
                </div>
                <div className="mt-0.5 text-xs tabular-nums text-text-2 @[640px]:hidden">
                  {[l.quantity, l.unit_price].filter(Boolean).join(" × ")}
                </div>
                {byTotal(l) && (
                  <div className="mt-0.5 text-xs tabular-nums text-text-3">{"" + tr("按数量合计核对：定标") + " "}{byTotal(l)!.attachment}</div>
                )}
              </td>
              <td className={`${TD} ${WIDE_ONLY} ${NUM} border-l text-text`}>{l.quantity ?? "—"}</td>
              <td className={`${TD} ${WIDE_ONLY} ${NUM} border-l text-text`}>{l.unit_price ?? "—"}</td>
              {l.places.length === 0
                ? <td className={`${TD} border-l text-text-3`} colSpan={2}>{"" + tr("未找到") + ""}</td>
                : (
                  <>
                    <td className={`${TD} border-l text-text`}><Places places={l.places} pick={(p) => p.filename} /></td>
                    <td className={`${TD} border-l whitespace-nowrap tabular-nums text-text-2`}><Places places={l.places} pick={(p) => p.row} /></td>
                  </>
                )}
            </tr>
            {/* 对上了唯一一行才有逐字段对照；没找到、或同名多行分不出对应关系的，只说明原因 */}
            {!ok && (
              <tr>
                <td className="px-3 pb-2.5" />
                <td className="border-l border-border px-3 pb-2.5" colSpan={5}>
                  <div className="max-w-3xl">
                    {l.places.length === 1 || byTotal(l)
                      ? <CheckDetail checks={l.checks} subject={l.subject} />
                      : l.checks.map((c) => <Note key={c.key} status={c.status}>{c.detail}</Note>)}
                  </div>
                </td>
              </tr>
            )}
          </tbody>
        );
      })}
    </table>
  );
}

/* 合计金额：合同含税总额对各定标单合计，与其他核对项同样的两列对照；各份的金额收在下面。 */
function TotalItem({ total, files }: { total: AttachmentCheck; files: AwardCheck["files"] }) {
  return (
    <div className="max-w-[30rem] px-3 py-3">
      <div className="mb-1.5 flex items-start gap-2">
        <span className="min-w-0 break-words font-medium text-text">{tr(total.label)}</span>
        {total.status !== "一致" && <Badge tone={CHECK_TONE[total.status]} className="shrink-0">{total.status}</Badge>}
      </div>
      <CheckDetail checks={[total]} subject={total.label} />
      {files.length > 1 && (
        <details className="mt-1.5 text-xs text-text-3">
          <summary className="cursor-pointer select-none hover:text-text-2">{"" + tr("各定标单金额") + ""}</summary>
          <table className={`${TABLE} mt-1 rounded-[var(--theme-radius-sm)] border border-border text-xs`}>
            <thead>
              <tr><th className={TH_SM}>{"" + tr("定标单") + ""}</th><th className={`${TH_SM} border-l text-right`}>{"" + tr("属于本合同的明细行合计") + ""}</th></tr>
            </thead>
            <tbody>
              {files.map((f) => (
                <tr key={f.attachment_id ?? f.filename}>
                  <td className={`${TD_SM} break-words text-text`}>{f.filename}</td>
                  <td className={`${TD_SM} ${NUM} border-l text-text`}>{f.amount ?? "未识别"}</td>
                </tr>
              ))}
              <tr>
                <td className={`${TD_SM} font-medium text-text`}>{"" + tr("合计") + ""}</td>
                <td className={`${TD_SM} ${NUM} border-l font-medium text-text`}>{total.attachment ?? "未识别"}</td>
              </tr>
            </tbody>
          </table>
        </details>
      )}
    </div>
  );
}

/* 属于本合同买卖双方、合同标的物未列明的定标行。 */
function UnlistedTable({ rows }: { rows: AwardCheck["unlisted"] }) {
  return (
    <table className={`${TABLE} text-sm`}>
      <thead>
        <tr>
          <th className={TH}>{"" + tr("合同标的物未列明的定标物料（请核对是否漏签）") + ""}</th>
          <th className={`${TH} ${WIDE_ONLY} border-l text-right`}>{"" + tr("数量 × 含税单价") + ""}</th>
          <th className={`${TH} border-l`}>{"" + tr("所在附件") + ""}</th>
          <th className={`${TH} border-l whitespace-nowrap`}>{"" + tr("所在行") + ""}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((u) => (
          <tr key={u.key}>
            <td className={`${TD} break-words font-medium text-text`}>
              {u.subject}
              {u.attachment && <div className="mt-0.5 text-xs font-normal tabular-nums text-text-2 @[640px]:hidden">{u.attachment}</div>}
            </td>
            <td className={`${TD} ${WIDE_ONLY} ${NUM} border-l text-text`}>{u.attachment ?? "—"}</td>
            <td className={`${TD} border-l break-words text-text`}>{u.place.filename}</td>
            <td className={`${TD} border-l whitespace-nowrap tabular-nums text-text-2`}>{u.place.row}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/* 标的物核对：以合同标的物为主逐项列出，每项后面是对应的定标单和行号；合计只在这里出现一次。
   与各附件的核对项同一种展示：按不匹配、需确认、匹配分组，默认收起。 */
export function AwardCheckCard({ r }: { r: AwardCheck }) {
  return (
    <div className={`@container ${PANEL_R} border border-border bg-surface px-4 py-3`}>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="font-medium text-text">{"" + tr("标的物核对") + ""}</span>
        <Badge tone={STATUS_TONE[BLOCK_STATUS[r.status]]}>{BLOCK_STATUS[r.status]}</Badge>
        <span className="text-xs text-text-3">{"" + tr("合同标的物") + " "}{r.lines.length}{" " + tr("项 · 定标单") + " "}{r.files.length}{" " + tr("份") + ""}</span>
      </div>
      {r.notice && <p className="mt-2 text-sm text-warning">{r.notice}</p>}
      <div className="mt-2 space-y-1.5">
        {SECTIONS.map((s) => {
          const total = r.total.status === s.status ? r.total : null;
          const lines = r.lines.filter((l) => l.status === s.status);
          const unlisted = r.unlisted.filter((u) => u.status === s.status);
          const names = [...(total ? [total.label] : []), ...lines.map((l) => l.subject), ...unlisted.map((u) => u.subject ?? u.label)];
          return names.length > 0 && (
            <Section key={s.status} title={tr(s.title)} dot={s.dot} names={names}>
              <div className="border-t border-border text-sm">
                {total && <TotalItem total={total} files={r.files} />}
                {lines.length > 0 && (
                  <div className={`overflow-x-auto ${total ? "border-t border-border" : ""}`}><LinesTable lines={lines} /></div>
                )}
                {unlisted.length > 0 && (
                  <div className={`overflow-x-auto ${total || lines.length > 0 ? "border-t border-border" : ""}`}><UnlistedTable rows={unlisted} /></div>
                )}
              </div>
            </Section>
          );
        })}
      </div>
    </div>
  );
}

/* 结算累计：合同总额对各份结算单累计，各份金额收在下面的表格里。 */
export function SettlementCheckCard({ r }: { r: SettlementCheck }) {
  const t = r.total;
  return (
    <div className={`${PANEL_R} border border-border bg-surface px-4 py-3`}>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="font-medium text-text">{"" + tr("结算累计核对") + ""}</span>
        <Badge tone={STATUS_TONE[BLOCK_STATUS[r.status]]}>{BLOCK_STATUS[r.status]}</Badge>
        <span className="text-xs text-text-3">{"" + tr("结算单") + " "}{r.files.length}{" " + tr("份 · 按") + ""}{r.basis}{"" + tr("累计") + ""}</span>
      </div>
      <div className="mt-2 max-w-[30rem]">
        <CheckDetail checks={[{ ...t, label: "合同总额 / 结算累计" }]} subject="合同总额 / 结算累计" />
        {t.status === "一致" && <Note status="一致">{t.detail}</Note>}
        <details className="mt-1.5 text-xs text-text-3">
          <summary className="cursor-pointer select-none hover:text-text-2">{"" + tr("各结算单金额") + ""}</summary>
          <table className={`${TABLE} mt-1 rounded-[var(--theme-radius-sm)] border border-border text-xs`}>
            <thead><tr><th className={TH_SM}>{"" + tr("结算单") + ""}</th><th className={`${TH_SM} border-l text-right`}>{r.basis}</th></tr></thead>
            <tbody>
              {r.files.map((f) => (
                <tr key={f.attachment_id ?? f.filename}>
                  <td className={`${TD_SM} break-words text-text`}>{f.filename}</td>
                  <td className={`${TD_SM} ${NUM} border-l text-text`}>{f.amount ?? "未识别"}</td>
                </tr>
              ))}
              <tr>
                <td className={`${TD_SM} font-medium text-text`}>{"" + tr("累计") + ""}</td>
                <td className={`${TD_SM} ${NUM} border-l font-medium text-text`}>{t.attachment ?? "未识别"}</td>
              </tr>
            </tbody>
          </table>
        </details>
      </div>
    </div>
  );
}

/* 这份定标单对上了合同标的物的第几项，以及各项的核对结论。 */
/* 表单 · 合同 · 附件三方对齐：每条对比规则一行，三方取值并排；有问题的行着色并在下方写明哪一方不同。 */
function alignmentSource(source: string): string {
  if (getLocale() !== "en") return source;
  const approval = /^表单「(.+)」$/u.exec(source);
  if (approval) return trf("审批表：__0__", [tr(approval[1])]);
  const attachment = /^「(.+)」(中标含税金额|需求组织|中标供应商|评审表)$/u.exec(source);
  if (attachment) return `${attachment[1]} · ${tr(attachment[2])}`;
  const total = /^定标单合计（(\d+) 份）$/u.exec(source);
  if (total) return trf("合计（__0__ 份定标单）", [total[1]]);
  return tr(source);
}

function alignmentDetail(detail: string): string {
  if (getLocale() !== "en") return detail;
  const mismatch = /^(.+)与其余各方不同。相差 ([\d,.]+) 元。请核对。$/u.exec(detail);
  return mismatch ? trf("__0__ 与其他来源相差 __1__ 元，请核对。",
    [alignmentSource(mismatch[1]), mismatch[2]]) : tr(detail);
}

function PartyCell({ parties }: { parties: FormAlignmentParty[] }) {
  if (parties.length === 0) return <span className="text-text-3">—</span>;
  return (
    <div className="space-y-1.5">
      {parties.map((p, i) => (
        <div key={i}>
          {p.value === null
            ? <span className="text-warning">{"" + tr("未取到") + ""}</span>
            : <span className="break-words text-text">{p.value}</span>}
          <div className="text-xs text-text-3">{alignmentSource(p.source)}</div>
        </div>
      ))}
    </div>
  );
}

export function FormAlignmentCard({ r }: { r: FormAlignment }) {
  return (
    <div className={`${PANEL_R} border border-border bg-surface px-4 py-3`}>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="font-medium text-text">{"" + tr("表单 · 合同 · 附件对齐") + ""}</span>
        <Badge tone={STATUS_TONE[BLOCK_STATUS[r.status]]}>{tr(BLOCK_STATUS[r.status])}</Badge>
        <span className="text-xs text-text-3">{"" + tr("对比规则 ①②④⑤⑥，三方全部一致才算一致") + ""}</span>
      </div>
      <div className="mt-2 overflow-x-auto rounded-md border border-border">
        <table className={`${TABLE} text-sm`}>
          <thead>
            <tr>
              <th className={`${TH} whitespace-nowrap`}>{"" + tr("核对项") + ""}</th>
              <th className={`${TH} border-l`}>{"" + tr("表单") + ""}</th>
              <th className={`${TH} border-l`}>{"" + tr("合同") + ""}</th>
              <th className={`${TH} border-l`}>{"" + tr("附件") + ""}</th>
            </tr>
          </thead>
          {r.rows.map((row) => {
            const side = (s: FormAlignmentParty["side"]) => row.parties.filter((p) => p.side === s);
            return (
              <tbody key={row.key}>
                <tr>
                  <td className={`${TD} whitespace-nowrap ${ROW_TINT[row.status]}`}>
                    <div className="text-text">{row.rule} {tr(row.label)}</div>
                    {row.status !== "一致" && <Badge tone={CHECK_TONE[row.status]} className="mt-1">{tr(row.status)}</Badge>}
                  </td>
                  <td className={`${TD} border-l ${ROW_TINT[row.status]}`}><PartyCell parties={side("表单")} /></td>
                  <td className={`${TD} border-l ${ROW_TINT[row.status]}`}><PartyCell parties={side("合同")} /></td>
                  <td className={`${TD} border-l ${ROW_TINT[row.status]}`}><PartyCell parties={side("附件")} /></td>
                </tr>
                {row.status !== "一致" && (
                  <tr>
                    <td className={`px-3 pb-2.5 ${ROW_TINT[row.status]}`} colSpan={4}>
                      <Note status={row.status}>{alignmentDetail(row.detail)}</Note>
                    </td>
                  </tr>
                )}
              </tbody>
            );
          })}
        </table>
      </div>
    </div>
  );
}

export function awardRefs(attachmentId: string, r: AwardCheck | null | undefined): { no: string; status: AttachmentCheck["status"] }[] {
  return (r?.lines ?? [])
    .filter((l) => l.places.some((p) => p.attachment_id === attachmentId))
    .map((l) => ({ no: l.no, status: l.status }));
}

const REF_TONE: Record<AttachmentCheck["status"], string> = { 一致: "", 不一致: "font-medium text-danger", 需确认: "font-medium text-warning" };

function AttachmentRow({ a, refs, kinds, busy, onKind, onDelete }: {
  a: AttachmentItem;
  refs: ReturnType<typeof awardRefs>;
  kinds: AttachmentsResponse["kinds"];
  busy: boolean;
  onKind: (kind: string) => void;
  onDelete: () => void;
}) {
  const [open, setOpen] = useState(false);
  // 合同标的物逐项的结果在「标的物核对」里，这里只留这份附件自己的核对项
  const own = a.checks.filter((c) => !c.line_no);
  const meta = [fmtSize(a.size), sourceText(a), parseText(a), a.uploaded_by ? `${a.uploaded_by} 上传` : ""].filter(Boolean).join(" · ");
  return (
    <div className="border-t border-border">
      {/* 删除常驻在每一行：重复、传错的附件不用点开明细就能删。它与展开按钮并排，不嵌在展开按钮里 */}
      <div className="flex items-center gap-1 pr-2 hover:bg-[var(--theme-surface-2)]">
        <button
          type="button"
          className="flex min-w-0 flex-1 items-center gap-2 py-2 pl-3 pr-1 text-left text-sm"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
        >
          <span className="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-1">
            <span className="min-w-0 truncate font-medium text-text" title={a.filename}>{a.filename}</span>
            <Badge tone={STATUS_TONE[a.status]}>{a.status}</Badge>
            {refs.length > 0 && (
              <span className="text-xs text-text-2">{"" + tr("对应合同标的物") + "                "}{refs.map((x, i) => (
                  <span key={x.no + i} className={REF_TONE[x.status]}>
                    <span className="font-normal text-text-2">{i > 0 ? "、" : " "}</span>{"" + tr("第") + " "}{x.no}{" " + tr("项") + ""}{x.status !== "一致" && `（${x.status}）`}
                  </span>
                ))}
              </span>
            )}
          </span>
          <span className="shrink-0 whitespace-nowrap text-xs text-[var(--theme-primary)]">{open ? tr("收起") : tr("展开")}</span>
        </button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={onDelete} aria-label={trf("删除附件 __0__", [a.filename])}>{"" + tr("删除") + ""}</Button>
      </div>
      {open && (
        <div className="border-t border-border px-3 pb-1 pt-2">
          {/* 改类型收在明细里：每行只留文件名、结论和删除，清单才不乱 */}
          <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5">
            <span className="min-w-0 text-xs text-text-3">{meta}</span>
            <span className="flex shrink-0 items-center">
              <Select
                size="sm"
                value={a.kind}
                disabled={busy}
                aria-label={trf("__0__ 的附件类型", [a.filename])}
                onChange={(v) => v !== a.kind && onKind(v)}
                options={kinds.map((k) => ({ value: k.key, label: k.review ? k.label : `${k.label}（仅存档）`, text: k.label }))}
              />
            </span>
          </div>
          {a.status === "解析失败" && (
            <p className="mt-2 text-sm text-danger">{"" + tr("解析失败：") + ""}{a.parse.error || "未知原因"}{"" + tr("。请确认文件能正常打开后重新上传。") + ""}</p>
          )}
          {a.status === "仅存档" && (
            <p className="mt-2 pb-1 text-sm text-text-2">{"" + tr("未纳入核对。可在右侧选择定标单、合同评审表、结算单或价格清单。") + ""}</p>
          )}
          {a.reviewed && a.parse.status === "ok" && <CheckList checks={own} />}
        </div>
      )}
    </div>
  );
}

/* 附件按类型分组集中列出：每份一行（文件名、结论、对应合同标的物第几项），它自己的核对明细点开才显示。 */
export function AttachmentGroups({ items, awardCheck, kinds, busyId, onKind, onDelete }: {
  items: AttachmentItem[];
  awardCheck: AwardCheck | null | undefined;
  kinds: AttachmentsResponse["kinds"];
  busyId: string | null;
  onKind: (a: AttachmentItem, kind: string) => void;
  onDelete: (a: AttachmentItem) => void;
}) {
  return (
    <div className={`${PANEL_R} border border-border bg-surface`}>
      {kinds.map((k) => {
        const list = items.filter((a) => a.kind === k.key);
        return list.length > 0 && (
          <div key={k.key} className="border-t border-border first:border-t-0">
            <div className="flex flex-wrap items-center gap-x-2 bg-[var(--theme-surface-2)] px-3 py-1.5 text-xs text-text-3">
              <span className="font-medium text-text-2">{tr(k.label)}</span>
              <span>{list.length}{" " + tr("份") + ""}{!k.review && " · 仅存档"}</span>
            </div>
            {list.map((a) => (
              <AttachmentRow
                key={a.id}
                a={a}
                refs={awardRefs(a.id, awardCheck)}
                kinds={kinds}
                busy={busyId === a.id}
                onKind={(kind) => onKind(a, kind)}
                onDelete={() => onDelete(a)}
              />
            ))}
          </div>
        );
      })}
    </div>
  );
}

export function AttachmentPanel({ contractId, className = "" }: { contractId: number; className?: string }) {
  const visible = useFeatureVisible("feature_attachments");
  const [data, setData] = useState<AttachmentsResponse | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [queue, setQueue] = useState<string[]>([]);       // 正在上传的文件名（顺序上传）
  const [busyId, setBusyId] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const seq = useRef(0);

  const load = useCallback(async () => {
    const my = ++seq.current;
    try {
      const r = await api.listAttachments(contractId);
      if (my === seq.current) { setData(r); setLoadErr(null); }
    } catch (e) {
      if (my === seq.current) setLoadErr(errText(e));
    }
  }, [contractId]);

  useEffect(() => { setData(null); if (visible) void load(); }, [contractId, visible, load]);

  if (!visible) return null;

  async function upload(files: FileList | null) {
    if (!files?.length) return;
    const list = Array.from(files);
    setQueue(list.map((f) => f.name));
    let failed = 0;
    for (const f of list) {
      try {
        const r = await api.uploadAttachment(contractId, f);
        seq.current++;
        setData(r);
      } catch (e) {
        failed++;
        toast.danger(`${f.name}：${errText(e)}`);
      }
      setQueue((q) => q.filter((n) => n !== f.name));
    }
    if (inputRef.current) inputRef.current.value = "";
    if (failed < list.length) toast.ok(`已上传 ${list.length - failed} 个附件，核对结果已更新`);
  }

  async function changeKind(a: AttachmentItem, kind: string) {
    setBusyId(a.id);
    try {
      seq.current++;
      setData(await api.setAttachmentKind(contractId, a.id, kind));
    } catch (e) {
      toast.danger(errText(e));
    } finally {
      setBusyId(null);
    }
  }

  async function remove(a: AttachmentItem) {
    const ok = await confirmDialog({ title: "删除附件", message: `删除「${a.filename}」及其核对结果？`, confirmLabel: "删除", danger: true });
    if (!ok) return;
    setBusyId(a.id);
    try {
      seq.current++;
      setData(await api.deleteAttachment(contractId, a.id));
    } catch (e) {
      toast.danger(errText(e));
    } finally {
      setBusyId(null);
    }
  }

  const items = data?.items ?? [];
  const limits = data?.limits;
  const full = !!limits && items.length >= limits.max_files;
  return (
    <section className={`${PANEL_R} border border-border-strong bg-surface p-4 ${className}`} style={PANEL_SHADOW} aria-label={tr("附件核对")}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <h3 className="text-sm font-medium text-text">{"" + tr("附件核对") + ""}</h3>
        {SUMMARY_ORDER.filter((s) => data?.summary?.[s]).map((s) => (
          <Badge key={s} tone={STATUS_TONE[s]}>{tr(s)} {data!.summary[s]}</Badge>
        ))}
        <div className="ml-auto flex items-center gap-2">
          <input
            ref={inputRef}
            type="file"
            multiple
            accept={ACCEPT}
            className="hidden"
            onChange={(e) => void upload(e.target.files)}
          />
          <Button size="sm" variant="secondary" disabled={queue.length > 0 || full} onClick={() => inputRef.current?.click()}>
            {queue.length > 0 ? tr("正在解析…") : tr("上传附件")}
          </Button>
        </div>
      </div>
      <p className="mt-1.5 text-xs text-text-3">{"" + tr("从上游提交了审批字段的合同，先列表单、合同、附件三方对齐（买方主体、供应商、合同名称、编号、金额）。 定标单：先从各份定标单取出需求组织、中标供应商与本合同买卖双方相符的明细行，再按合同标的物逐项核对名称、数量与含税单价，结果列在「标的物核对」。评审表核对合同字段。结算单、价格清单继续核对金额；其他附件只存档。") + "        "}{limits && `每份合同最多 ${limits.max_files} 个，单个不超过 ${limits.max_mb}MB；PDF 只解析前 ${limits.max_pages} 页，扫描件只识别前 ${limits.ocr_max_pages} 页。`}{"" + tr("支持 Word(.doc/.docx)、PDF、Excel(.xlsx)、图片。") + "      "}</p>

      {queue.length > 0 && (
        <div className="mt-3 space-y-1 text-sm text-text-2" role="status">
          {queue.map((n) => <div key={n}>{"" + tr("正在解析：") + ""}{n}</div>)}
        </div>
      )}
      {loadErr && <p className="mt-3 text-sm text-danger">{"" + tr("附件列表加载失败：") + ""}{loadErr}</p>}
      {data?.import_warnings?.map((warning) => <p key={warning} className="mt-3 text-sm text-warning">{warning}</p>)}
      {/* 表单与合同就能先比；没有附件时附件一方标未取到 */}
      {data?.form_alignment && <div className="mt-3"><FormAlignmentCard r={data.form_alignment} /></div>}
      {data && items.length === 0 && queue.length === 0 && (
        <p className="mt-3 text-sm text-text-2">{"" + tr("暂无附件。") + ""}</p>
      )}
      {items.length > 0 && (
        <div className="mt-3 space-y-2.5">
          {data!.award_check && <AwardCheckCard r={data!.award_check} />}
          {data!.settlement_check && <SettlementCheckCard r={data!.settlement_check} />}
          <AttachmentGroups
            items={items}
            awardCheck={data!.award_check}
            kinds={data!.kinds}
            busyId={busyId}
            onKind={(a, k) => void changeKind(a, k)}
            onDelete={(a) => void remove(a)}
          />
        </div>
      )}
    </section>
  );
}
