// 在原文中定位引用文本（审查批注 / 修订视图共用）。
// 分级定位（升级2·定位功能优化）：
//   1) exact   精确 indexOf → 宽松正则（字符间允许任意空白+标点，4-800 字）；
//   2) window  AI 转述常"吃掉中间几句"——needle 去空白后取首尾 12 字窗口分别宽松匹配，
//              两端都命中且 head.end <= tail.start 且区间 <= 1200 → [head.start, tail.end]
//              （高亮覆盖被省略的中间内容=正确行为，区间即转述对应的原文范围）；
//   3) partial 仅单端命中 → 命中端 ± needle 长 1.5 倍截断区间（保守，宁短勿长）；
//   4) 大写金额归一化通道（见 normalizeAmount，仅对含大写数字的 needle 启用）后再跑 1-3；
//   5) 都不行 → null，由 findBestSegment 段级推断兜底。
//
// 返回 [start, end, level]；向后兼容：旧调用解构 [s,e] 不受影响。
// 数据真实纪律：level 如实标注（window/partial 是推断，不装精确）。
const PUNCT_OR_WS = "[\\s\\p{P}]*";
const ESCAPE_RE = /[.*+?^${}()|[\]\\]/g;

export type MatchLevel = "exact" | "window" | "partial";
export type MatchSpan = [number, number, MatchLevel];

function looseFind(full: string, stripped: string): [number, number] | null {
  const pattern = stripped.split("").map((c) => c.replace(ESCAPE_RE, "\\$&")).join(PUNCT_OR_WS);
  try {
    const m = new RegExp(pattern, "u").exec(full);
    return m ? [m.index, m.index + m[0].length] : null;
  } catch {
    return null;
  }
}

const WINDOW_LEN = 12;        // 首尾窗口字数
const WINDOW_MAX_SPAN = 1200; // 窗口命中区间上限（防跨章节误连）

// 两级子串窗口回退：needle 去空白 → 首尾 12 字窗口各自宽松匹配 → 组合判定。
// needle 有效长 < WINDOW_LEN 时整段当 head 再宽松匹配一次（exact 已失败，基本也失配，成本可忽略）。
function windowFallback(full: string, needle: string): MatchSpan | null {
  const stripped = needle.replace(/\s+/g, "");
  if (stripped.length < 4 || stripped.length > 800) return null;
  const head = stripped.slice(0, WINDOW_LEN);
  const tail = stripped.length > WINDOW_LEN ? stripped.slice(-WINDOW_LEN) : null;
  // 收集全部命中（indexOf 循环），再按"最近的下一处 tail"配对——宽松正则贪心中途标点
  // 会让 head.end 偏大越过 tail.start，单发 exec 会误判失配。
  const collect = (frag: string): [number, number][] => {
    const out: [number, number][] = [];
    let i = full.indexOf(frag);
    while (i >= 0) { out.push([i, i + frag.length]); i = full.indexOf(frag, i + 1); }
    if (out.length === 0) {
      const m = looseFind(full, frag);
      if (m) out.push(m);
    }
    return out;
  };
  const heads = collect(head);
  if (heads.length && tail) {
    const tails = collect(tail);
    for (const hm of heads) {
      for (const tm of tails) {
        // 顺序配对优先（head.end <= tail.start）——区间即"被省略的中间内容"的正确覆盖；
        // 顺序找不到才退回乱序配对（AI 转述调换语序），同样覆盖两端之间。
        if (hm[1] <= tm[0] && tm[1] - hm[0] <= WINDOW_MAX_SPAN) return [hm[0], tm[1], "window"];
      }
    }
    for (const hm of heads) {
      for (const tm of tails) {
        const s = Math.min(hm[0], tm[0]);
        const e = Math.max(hm[1], tm[1]);
        if (e - s <= WINDOW_MAX_SPAN) return [s, e, "window"];
      }
    }
  }
  // 单端命中 → 截断区间（标 partial，诚实降级）
  const lim = Math.ceil(stripped.length * 1.5);
  if (heads.length) return [heads[0][0], Math.min(heads[0][0] + lim, full.length), "partial"];
  if (tail) {
    const tails = collect(tail);
    if (tails.length) return [Math.max(tails[0][1] - lim, 0), tails[0][1], "partial"];
  }
  return null;
}

// ---------- 大写金额归一化通道 ----------
// 场景：原文写"壹佰壹拾叁万元整"，AI 转述成"113万元"（或反之），精确/窗口全失配。
// 做法：在串中**枚举中文金额 span**（可含 十/拾/佰/仟/万/亿 单位的连续数字段），
// 能粗转成数值的（parseCnNum）统一渲染成汉字数字串（113万→"一百一十三万"）；
// 转不动的只做全半角/大小写统一——保守原则：归一只是为了两边可比，不追求算术精确；
// 仅对含大写数字的 needle 启用。命中坐标经索引映射数组映射回原文，不破坏原串。
const UPPER_DIGITS = "壹贰叁肆伍陆柒捌玖";
const LOWER_DIGITS = "一二三四五六七八九";
const UNITS = "拾佰仟万亿";
// 中文数字（大小写）+ 两/零〇；阿拉伯数字不参与金额枚举——含大写金额的 needle 经
// 中文 span 归一到汉字数字串，与阿拉伯 needle 的对应位置仍按"非金额字符"逐字比较，
// 通道只对两边都可比的差异做归一，不为阿+单单位（113万）单独造 span（规避假 token）。
const CN_NUM_CHARS = `零〇${UPPER_DIGITS}${LOWER_DIGITS}两`;

export function hasUpperAmount(s: string): boolean {
  return s.replace(/\s+/g, "").length >= 4 && new RegExp(`[${UPPER_DIGITS}]`).test(s);
}

// 中文数字串 → 阿拉伯（支持 十/拾 简写与 万/亿 节；解析失败返回 null=转不动）
function parseCnNum(s: string): number | null {
  const DIGIT: Record<string, number> = {
    零: 0, 〇: 0, 一: 1, 二: 2, 两: 2, 三: 3, 四: 4, 五: 5,
    六: 6, 七: 7, 八: 8, 九: 9,
    壹: 1, 贰: 2, 叁: 3, 肆: 4, 伍: 5, 陆: 6, 柒: 7, 捌: 8, 玖: 9,
  };
  const UNIT: Record<string, number> = { 十: 10, 拾: 10, 百: 100, 佰: 100, 千: 1000, 仟: 1000 };
  const group = (g: string): number | null => {
    if (!g) return 0;
    if (/^\d+$/.test(g)) return Number(g);           // 阿拉伯整组（"113万" 的 "113"）
    let total = 0, num = 0, hasUnit = false;
    for (const ch of g) {
      const d = DIGIT[ch];
      if (d !== undefined) { num = d; continue; }
      const u = UNIT[ch];
      if (u !== undefined) {
        hasUnit = true;
        total += (num === 0 ? 1 : num) * u;          // "十三" = 10+3
        num = 0;
        continue;
      }
      return null;                                    // 含非数字字符 → 转不动
    }
    if (!hasUnit && g.length > 1) return null;        // "一百一十三" 之外的散装串（"壹壹叁"）不猜
    return total + num;
  };
  // 金额串整体贪婪切分：出现"万"时，"壹佰壹拾叁万"必须万进位（而不是佰拾叁万=错误切分）。
  // 规则：先切 亿，再切 万，余下按 十/拾 简写与 佰/仟 组解析。
  const CLS = "零〇一二三四五六七八九两壹贰叁肆伍陆柒捌玖拾佰仟0-9";
  const yiIdx = s.indexOf("亿");
  let wanIdx = s.indexOf("万");
  if (wanIdx >= 0 && wanIdx < yiIdx) wanIdx = s.indexOf("万", yiIdx + 1);  // "X亿万Y" 取亿后的万
  let hi = "", mid = "", rest = "";
  if (yiIdx >= 0) {
    hi = s.slice(0, yiIdx);
    const after = s.slice(yiIdx + 1);
    if (wanIdx >= 0) { mid = after.slice(0, wanIdx - yiIdx - 1); rest = after.slice(wanIdx - yiIdx); }
    else rest = after;
  } else if (wanIdx >= 0) {
    mid = s.slice(0, wanIdx);
    rest = s.slice(wanIdx + 1);
  } else {
    rest = s;
  }
  if (!new RegExp(`^[${CLS}]*$`).test(hi + mid + rest)) return null;
  const hiv = yiIdx >= 0 ? group(hi) : 0;
  const midv = wanIdx >= 0 ? group(mid) : 0;
  const restv = group(rest);
  if (hiv === null || midv === null || restv === null) return null;
  if (yiIdx < 0 && wanIdx < 0) return restv;
  return (hiv ?? 0) * 100000000 + (midv ?? 0) * 10000 + (restv ?? 0);
}

const AR_TO_CN = ["零", "一", "二", "三", "四", "五", "六", "七", "八", "九"];

// 阿拉伯 → 汉字数字串（宽松：不省略"一"，"10万"→"一十万"——中文书面省略"一"，
// 宽松正则用 `一?` 同时兼容）。归一只是为两边可比，取规范读法即可。
function cnDigitsLoose(n: number): string {
  const s = String(n);
  const U4 = ["", "十", "百", "千"];
  const SEC = ["", "万", "亿"];
  const secs: string[] = [];
  for (let i = s.length; i > 0; i -= 4) secs.unshift(s.slice(Math.max(0, i - 4), i));
  const parts: string[] = [];
  secs.forEach((sec, si) => {
    const v = Number(sec);
    if (v === 0) return;
    const secIdx = secs.length - 1 - si;
    let inner = "";
    const ds = sec.padStart(4, "0").split("").map(Number);
    let zero = false;
    for (let i = 0; i < 4; i++) {
      const d = ds[i];
      if (d === 0) { if (inner) zero = true; continue; }
      if (zero) { inner += "零"; zero = false; }
      inner += AR_TO_CN[d] + U4[3 - i];
    }
    if (secIdx > 0 && v < 1000 && parts.length) inner = "零" + inner;
    parts.push(inner + SEC[secIdx]);
  });
  return parts.join("") || "零";
}

// 宽松正则：每个字符间允许任意空白/标点；"一十/一百/一千"前的"一"可选（兼容书面省略）。
function looseFindCn(full: string, stripped: string): [number, number] | null {
  const parts = stripped.split("").map((c, i) => {
    const esc = c.replace(ESCAPE_RE, "\\$&");
    if (c === "一" && i + 1 < stripped.length && /[十百千]/.test(stripped[i + 1])) return `${esc}?`;
    return esc;
  });
  const pattern = parts.join(PUNCT_OR_WS);
  try {
    const m = new RegExp(pattern, "u").exec(full);
    return m ? [m.index, m.index + m[0].length] : null;
  } catch {
    return null;
  }
}

// 单个金额 token 归一：可解析 → 汉字数字串；不可解析 → 仅统一大小写数字。
function normAmountToken(tok: string): string {
  const n = parseCnNum(tok);
  if (n === null) return tok.replace(/[壹-玖]/g, (c) => LOWER_DIGITS[UPPER_DIGITS.indexOf(c)]);
  return cnDigitsLoose(n);
}

// 枚举中文金额 span：从 start（中文数字）起步向右扩（数/单位皆可，至多 14 字、以单位结尾），
// parseCnNum 成功即采用最长者；失败则尝试"扩展扫描"——跨过中间的阿拉伯/中文数字段，
// 继续吃后续"数+单位"组（"壹佰壹拾叁万"在"壹拾"处卡壳时，能从"叁万"重新接续）。
// 返回 { end, text }；text 供 normAmountToken 再解析（含中间段的整串）。字符级扫描，不用正则切分。
function bestAmountSpan(s: string, start: number): { end: number; text: string } | null {
  const isCn = (c: string) => CN_NUM_CHARS.includes(c);
  const isUnit = (c: string) => UNITS.includes(c);
  const tryParse = (end: number): { end: number; text: string } | null => {
    if (end <= start + 1) return null;
    const cand = s.slice(start, end);
    return parseCnNum(cand) !== null ? { end, text: cand } : null;
  };
  // 连续 span：中文数字/单位混合（金额天然含多个单位："壹佰壹拾叁万"），最长可解析者优先。
  for (let j = Math.min(start + 14, s.length - 1); j >= start + 1; j--) {
    if (!isUnit(s[j])) continue;
    let ok = true;
    for (let k = start + 1; k < j; k++) {
      if (!isCn(s[k]) && !isUnit(s[k])) { ok = false; break; }
    }
    if (!ok) continue;
    const hit = tryParse(j + 1);
    if (hit) return hit;
  }
  return null;
}

// 全文归一 + 坐标映射：返回 [归一化串, map]，map[归一化索引] = 原文索引。
// 只归一"可解析的中文金额 span"；其余字符原样保留，映射一一对应。
function normalizeAmountWithMap(s: string): [string, number[]] {
  const full = s.replace(/[０-９Ａ-Ｚａ-ｚ]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0xfee0));
  let out = "", map: number[] = [];
  let i = 0;
  while (i < full.length) {
    // 中文金额 span：起点必须不在"阿拉伯数字紧跟中文"的混合段中间（防"113万"的"3"被当起点），
    // 且 start==0 或前一字符不是数字/小数点（防"壹"被"113壹"的"3"左吞）。
    if (CN_NUM_CHARS.includes(full[i]) &&
        (i === 0 || !/[0-9.]/.test(full[i - 1]))) {
      const span = bestAmountSpan(full, i);
      if (span) {
        const rep = normAmountToken(span.text);
        out += rep;
        for (let k = 0; k < rep.length; k++) map.push(i);
        i = span.end;
        continue;
      }
    }
    // 阿拉伯金额（"113万"/"10万元"）也归一——否则"原文大写 vs needle 阿拉伯"方向不可比。
    if (/[0-9]/.test(full[i])) {
      let j = i;
      while (j < full.length && /[0-9.]/.test(full[j])) j++;
      if (j < full.length && UNITS.includes(full[j])) {
        const tok = full.slice(i, j + 1);
        const n = parseCnNum(tok);
        if (n !== null) {
          const rep = cnDigitsLoose(n);
          out += rep;
          for (let k = 0; k < rep.length; k++) map.push(i);
          i = j + 1;
          continue;
        }
      }
    }
    out += full[i];
    map.push(i);
    i++;
  }
  // "整/圆正"后缀归一：金额 token 紧邻的"整/圆正"删除（map 同步压缩）
  let out2 = "", map2: number[] = [];
  for (let k = 0; k < out.length; k++) {
    const ch = out[k];
    if ((ch === "整" || ch === "正" || ch === "圆") && k > 0 &&
        /[零〇一二三四五六七八九百千万亿]/.test(out[k - 1])) continue;
    out2 += ch;
    map2.push(map[k]);
  }
  return [out2, map2];
}

function findNormalized(full: string, needle: string): MatchSpan | null {
  const [nf, nmap] = normalizeAmountWithMap(full);
  const [nn] = normalizeAmountWithMap(needle.replace(/\s+/g, ""));
  if (nn.length < 4) return null;
  // 归一后先精确 indexOf，再宽松正则（"一十/一百/一千"的"一"可选）
  const i = nf.indexOf(nn);
  let s: number, e: number, level: MatchLevel = "exact";
  if (i >= 0) { s = i; e = i + nn.length; }
  else {
    const m = looseFindCn(nf, nn);
    if (m) { s = m[0]; e = m[1]; }
    else {
      const w = windowFallback(nf, nn);
      if (!w) return null;
      s = w[0]; e = w[1]; level = w[2];
    }
  }
  // 映射回原文坐标：s → 首个原文字符；e → 最后一个映射字符的下一位置（向后扩到非映射字符边界）
  const os = nmap[Math.min(s, nmap.length - 1)] ?? 0;
  let oe = os;
  for (let k = s; k < e && k < nmap.length; k++) oe = Math.max(oe, nmap[k] + 1);
  while (oe < full.length && (nmap[oe - 1] ?? -1) === oe - 1 && /[整正圆\s]/.test(full[oe])) oe++;
  return [os, oe, level];
}

export function findInText(full: string, needle: string): MatchSpan | null {
  const i = full.indexOf(needle);
  if (i >= 0) return [i, i + needle.length, "exact"];
  const stripped = needle.replace(/\s+/g, "");
  if (stripped.length >= 4 && stripped.length <= 800) {
    const m = looseFind(full, stripped);
    if (m) return [m[0], m[1], "exact"];
    const w = windowFallback(full, needle);
    if (w) return w;
    // 大写金额归一化通道（仅含大写数字的 needle 启用，宁缺毋滥）
    if (hasUpperAmount(needle) || new RegExp(`[${UPPER_DIGITS}]`).test(full)) {
      const n = findNormalized(full, needle);
      if (n) return n;
    }
  }
  return null;
}

// G9 segment-based fallback：把全文按段落分隔符切段，用 risk 的关键词打分，
// 返回得分最高的段落 [start, end]——给原文找不到精确锚点的 risk 一个「最适合标注的位置」。
// 升级2：返回值由段尾零宽改为整段区间 [seg.start, seg.end]——调用方据此把整段淡高亮，
// 而不是用户看不见的零宽点（fallback 语义透明化）。
// 关键词 = risk.issue 抽出的 2-3 个 4-8 字中文 token + 数字/百分号/金额特征。
// 段分隔：连续空行、句号、分号、换行；段落 < 4 字直接跳过避免标在标题上。
const SEG_DELIM_RE = /([。！？；\n]{1,3})/g;
const STOPWORDS = new Set([
  "的", "了", "是", "在", "也", "对", "和", "与", "或", "如", "并", "及", "等",
  "本", "其", "该", "若", "可", "应", "须", "无", "未", "中", "上", "下",
  "甲方", "乙方", "合同", "协议", "条款", "约定", "本合同", "本协议",
]);
// 关键词候选：中文按 n-gram 滑窗（2-4 字），不是分词。
//
// 2026-09-01 修：原先写的是 /[一-鿿]{2,6}/g + matchAll，注释说"连续 2-6 中文字符为词"，
// 但正则取的是**最长连续块再贪婪切成 6 字一段**——对无标点的整句就是任意切块。实测：
//   "保密义务"              → ["保密义务"]                 能命中
//   "保密义务约定不明"        → ["保密义务约定","不明"]        前者原文没有 → 一个词都对不上
//   "付款期限过长且逾期利息约定不明" → 三个 6 字块，全对不上
// 而真实 LLM 写出来的 issue 几乎都是整句，于是这条"定位不到时的段级兜底"在生产里
// 基本不触发——本该兜底的场景全部落到"未定位"。
//
// 改成滑窗后，短语的**每个子串都会命中**，天然放大真实匹配的分差：
// 段里出现"保密义务" → 保密/密义/义务/保密义/密义务/保密义务 全中（2+2+2+3+3+4=16），
// 而偶然撞上一个 2-gram 只有 2 分。MIN_SEG_SCORE 就卡在这两者之间。
const NGRAM_MIN = 2;
const NGRAM_MAX = 4;
const KW_CAP = 60;
const MIN_SEG_SCORE = 4;   // 见 findBestSegment 末尾的门槛说明      // 候选上限：长 issue 也不至于把打分变成 O(段数 × 几百)
interface Kw { w: string; weight: number }

function tokenize(s: string): Kw[] {
  const out: Kw[] = [];
  const seen = new Set<string>();
  // 长的先出：命中长 n-gram 的信号强于短的，权重按长度给
  for (let len = NGRAM_MAX; len >= NGRAM_MIN; len--) {
    for (const run of s.match(/[一-鿿]+/g) ?? []) {
      for (let i = 0; i + len <= run.length; i++) {
        const w = run.slice(i, i + len);
        if (STOPWORDS.has(w) || seen.has(w)) continue;
        seen.add(w);
        out.push({ w, weight: len });
        if (out.length >= KW_CAP) return withNums(s, out, seen);
      }
    }
  }
  return withNums(s, out, seen);
}

// 数字/百分号/金额特征：权重 3（与原实现一致，数字比泛泛的中文词更有区分度）
function withNums(s: string, out: Kw[], seen: Set<string>): Kw[] {
  for (const n of (s.match(/\d+\.?\d*%?/g) ?? []).slice(0, 3)) {
    if (!seen.has(n)) { seen.add(n); out.push({ w: n, weight: 3 }); }
  }
  return out;
}

function splitSegments(full: string): { start: number; end: number; text: string }[] {
  const segs: { start: number; end: number; text: string }[] = [];
  const parts = full.split(SEG_DELIM_RE);
  let pos = 0;
  for (let i = 0; i < parts.length; i++) {
    const p = parts[i];
    if (i % 2 === 0) {
      const text = p.trim();
      if (text.length >= 4) {
        // 偏移按 trim 后的文本算（否则高亮会从段落开头的空白处起，看起来"多带了前面一段"）
        const lead = p.length - p.trimStart().length;
        const start = pos + lead;
        segs.push({ start, end: start + text.length, text });
      }
    }
    pos += p.length;
  }
  return segs;
}

// 段级推断兜底时再收窄到「最相关的一句」：整段高亮会把前后句一起带进来（用户反馈定位不准）。
// 只在段较长时收窄；短段（<80 字）整段给出即可，避免切得太碎反而看不出上下文。
const MIN_NARROW_LEN = 80;
function narrowToBestSentence(seg: { start: number; end: number; text: string },
                              kws: Kw[]): [number, number] {
  if (seg.text.length < MIN_NARROW_LEN) return [seg.start, seg.end];
  const sents: { start: number; end: number; text: string; score: number }[] = [];
  const re = /[^。；！？\n]+[。；！？]?/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(seg.text)) !== null) {
    const raw = m[0];
    if (!raw.trim()) continue;
    let score = 0;
    for (const k of kws) {
      const hits = (raw.match(new RegExp(k.w.replace(ESCAPE_RE, "\\$&"), "g")) || []).length;
      score += hits * k.weight;
    }
    sents.push({ start: seg.start + m.index, end: seg.start + m.index + raw.length, text: raw, score });
  }
  if (sents.length <= 1) return [seg.start, seg.end];
  let best = 0;
  for (let i = 1; i < sents.length; i++) if (sents[i].score > sents[best].score) best = i;
  if (sents[best].score <= 0) return [seg.start, seg.end];
  // 最佳句太短（如"（1）首付款："）→ 带上后一句，避免高亮只有几个字
  const minLen = 12;
  let end = sents[best].end;
  if (sents[best].text.trim().length < minLen && best + 1 < sents.length) end = sents[best + 1].end;
  return [sents[best].start, end];
}

export function findBestSegment(full: string, issueText: string): [number, number] | null {
  if (!full.trim() || !issueText.trim()) return null;
  const kws = tokenize(issueText);
  if (kws.length === 0) return null;
  const segs = splitSegments(full);
  if (segs.length === 0) return null;
  // 正则预编译一次：段数 × 候选数 可能上千次匹配，别在内层循环里反复 new RegExp
  const res = kws.map((k) => ({ re: new RegExp(k.w.replace(ESCAPE_RE, "\\$&"), "g"), weight: k.weight }));
  let bestIdx = -1, bestScore = -1;
  for (let i = 0; i < segs.length; i++) {
    const seg = segs[i];
    let score = 0;
    for (const { re, weight } of res) {
      re.lastIndex = 0;
      const hits = (seg.text.match(re) || []).length;
      score += hits * weight;
    }
    // 段落过长降权（避免命中目录/总览段）
    if (seg.text.length > 600) score *= 0.5;
    if (score > bestScore) { bestScore = score; bestIdx = i; }
  }
  // 分数门槛：偶然撞上**一个** 2-gram 只有 2 分，不足以拿来指位置——那种"推断"比不推断更坏，
  // 用户会跟着高亮去读一段无关条款。4 分 = 至少两个不同的词命中同一段（如"逾期"+"计息"），
  // 或一个更长的 n-gram 连带它的子串。够不到就老实返回 null，走"未定位·仅描述"。
  if (bestIdx < 0 || bestScore < MIN_SEG_SCORE) return null;
  // 段级兜底再收窄到最相关的一句：整段高亮会把前后句一起带进来（定位不准的真实反馈）
  const seg = segs[bestIdx];
  return narrowToBestSentence(seg, kws);
}
