import { tr } from "@/locale/language";
// 手写 SVG / CSS 图表，零依赖（package.json 无图表库，避开 echarts label.formatter 老坑）。
// 颜色全由调用方传入，同一组件在亮色工作台与暗色演示态各传一套色板。

interface TrendPoint { week: string; count: number }

/** 周趋势柱状图（SVG）。空数据显示占位线，不报错。 */
export function BarTrend({ data, color, axis, height = 116 }: {
  data: TrendPoint[]; color: string; axis: string; height?: number;
}) {
  const W = 340, H = height, padT = 14, padB = 22, padL = 6, padR = 6;
  const n = Math.max(1, data.length);
  const innerW = W - padL - padR, innerH = H - padT - padB;
  const max = Math.max(1, ...data.map((d) => d.count));
  const slot = innerW / n;
  const barW = Math.min(26, slot * 0.6);
  const fmt = (w: string) => w.slice(5);  // MM-DD
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full" preserveAspectRatio="none" role="img" aria-label={tr("审查量周趋势")}>
      <line x1={padL} y1={H - padB} x2={W - padR} y2={H - padB} stroke={axis} strokeWidth={1} />
      {data.map((d, i) => {
        const bh = (d.count / max) * innerH;
        const x = padL + i * slot + (slot - barW) / 2;
        const y = H - padB - bh;
        return (
          <g key={d.week}>
            {d.count > 0 && <rect x={x} y={y} width={barW} height={bh} rx={3} fill={color} />}
            {(i === 0 || i === data.length - 1 || data.length <= 8) && (
              <text x={x + barW / 2} y={H - padB + 14} textAnchor="middle" fontSize={10} fill={axis}>{fmt(d.week)}</text>
            )}
            {d.count > 0 && (
              <text x={x + barW / 2} y={y - 4} textAnchor="middle" fontSize={10} fill={color} fontWeight={600}>{d.count}</text>
            )}
          </g>
        );
      })}
    </svg>
  );
}

interface Seg { label: string; value: number; color: string }

/** 三色风险环（SVG donut）。total=0 显示空环 + “暂无”。 */
export function Donut({ segs, track, centerLabel, centerColor }: {
  segs: Seg[]; track: string; centerLabel: string; centerColor: string;
}) {
  const size = 140, stroke = 18, r = (size - stroke) / 2, C = 2 * Math.PI * r;
  const total = segs.reduce((a, s) => a + s.value, 0);
  let offset = 0;
  return (
    <div className="flex items-center gap-5">
      <svg viewBox={`0 0 ${size} ${size}`} width={size} height={size} role="img" aria-label={tr("风险等级分布")}>
        <g transform={`rotate(-90 ${size / 2} ${size / 2})`}>
          <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke={track} strokeWidth={stroke} />
          {total > 0 && segs.map((s) => {
            const len = (s.value / total) * C;
            const el = (
              <circle key={s.label} cx={size / 2} cy={size / 2} r={r} fill="none" stroke={s.color}
                strokeWidth={stroke} strokeDasharray={`${len} ${C - len}`} strokeDashoffset={-offset} />
            );
            offset += len;
            return el;
          })}
        </g>
        <text x="50%" y="47%" textAnchor="middle" fontSize={26} fontWeight={700} fill={centerColor}>{total}</text>
        <text x="50%" y="62%" textAnchor="middle" fontSize={11} fill={centerColor} opacity={0.7}>{centerLabel}</text>
      </svg>
      <div className="space-y-1.5">
        {segs.map((s) => (
          <div key={s.label} className="flex items-center gap-2 text-sm">
            <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: s.color }} />
            <span style={{ color: centerColor }} className="opacity-80">{tr(s.label)}</span>
            <span style={{ color: centerColor }} className="font-mono font-semibold tabular-nums">{s.value}</span>
          </div>
        ))}
        {total === 0 && <div className="text-sm opacity-50" style={{ color: centerColor }}>{"" + tr("暂无风险数据") + ""}</div>}
      </div>
    </div>
  );
}

/** 横向条形（CSS）：归口/部门违反数。 */
export function HBars({ rows, color, labelColor, track }: {
  rows: { label: string; value: number }[]; color: string; labelColor: string; track: string;
}) {
  const max = Math.max(1, ...rows.map((r) => r.value));
  if (rows.length === 0) return <div className="py-6 text-center text-sm opacity-50" style={{ color: labelColor }}>{"" + tr("暂无内规违反记录") + ""}</div>;
  return (
    <div className="space-y-2.5">
      {rows.map((r) => (
        <div key={r.label} className="flex items-center gap-3 text-sm">
          <span className="w-20 shrink-0 truncate text-right" style={{ color: labelColor }}>{tr(r.label)}</span>
          <div className="h-3.5 flex-1 rounded-full" style={{ background: track }}>
            <div className="h-3.5 rounded-full" style={{ width: `${(r.value / max) * 100}%`, background: color, minWidth: r.value ? 8 : 0 }} />
          </div>
          <span className="w-8 shrink-0 font-mono font-semibold tabular-nums" style={{ color: labelColor }}>{r.value}</span>
        </div>
      ))}
    </div>
  );
}

/** 门槛分布堆叠条（CSS）：通过 / 需确认 / 未通过。 */
export function GateBar({ data, colors, labelColor, track }: {
  data: { 通过: number; 通过但需确认: number; 未通过: number };
  colors: { pass: string; confirm: string; fail: string }; labelColor: string; track: string;
}) {
  const segs = [
    { k: "通过", v: data.通过, c: colors.pass },
    { k: "需确认", v: data.通过但需确认, c: colors.confirm },
    { k: "未通过", v: data.未通过, c: colors.fail },
  ];
  const total = segs.reduce((a, s) => a + s.v, 0);
  return (
    <div>
      <div className="flex h-5 w-full overflow-hidden rounded-full" style={{ background: track }}>
        {total > 0 && segs.map((s) => s.v > 0 && (
          <div key={s.k} style={{ width: `${(s.v / total) * 100}%`, background: s.c }} title={`${tr(s.k)} ${s.v}`} />
        ))}
      </div>
      <div className="mt-2.5 flex flex-wrap gap-x-5 gap-y-1 text-sm">
        {segs.map((s) => (
          <span key={s.k} className="flex items-center gap-1.5" style={{ color: labelColor }}>
            <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: s.c }} />
            {tr(s.k)}<span className="font-mono font-semibold tabular-nums">{s.v}</span>
          </span>
        ))}
        {total === 0 && <span className="opacity-50" style={{ color: labelColor }}>{"" + tr("暂无审查记录") + ""}</span>}
      </div>
    </div>
  );
}
