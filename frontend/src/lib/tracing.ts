import { useAuthStore } from '@/store/authStore';

export interface BrowserSpan {
  name: 'browser.http' | 'browser.ocr' | 'browser.ocr.models' | 'browser.ocr.render' | 'browser.ocr.page' | 'browser.docx';
  trace_id: string;
  span_id: string;
  parent_span_id?: string;
  start_ms: number;
  end_ms: number;
  error: boolean;
  attributes: Record<string, string | number | boolean>;
}

let base = '';
let pending: BrowserSpan[] = [];
let timer: ReturnType<typeof setTimeout> | undefined;
let sending = false;

export function configureTracing(apiBase: string) {
  base = apiBase;
  if (!base) {
    pending = [];
    clearTimeout(timer);
    timer = undefined;
  }
}

function id(bytes: number): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(bytes)), b => b.toString(16).padStart(2, '0')).join('');
}

function schedule() {
  if (!timer) timer = setTimeout(() => { timer = undefined; void flushBrowserSpans(); }, 1000);
}

export async function flushBrowserSpans(): Promise<void> {
  if (sending || !pending.length) return;
  const spans = pending.splice(0, 32);
  const token = useAuthStore.getState().token;
  if (!base || !token) return;
  sending = true;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 2000);
  try {
    await fetch(`${base}/telemetry/spans`, {
      method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify({ spans }), signal: controller.signal, keepalive: true,
    });
  } catch { /* A failed telemetry upload never retries or changes a business result. */ }
  finally {
    clearTimeout(timeout);
    sending = false;
    if (pending.length) schedule();
  }
}

export async function browserSpan<T>(name: BrowserSpan['name'], run: (span?: BrowserSpan) => Promise<T>,
  parent?: BrowserSpan, attributes: BrowserSpan['attributes'] = {}): Promise<T> {
  if (!base) return run();
  let span: BrowserSpan;
  const started = performance.now();
  try {
    span = { name, trace_id: parent?.trace_id ?? id(16), span_id: id(8), parent_span_id: parent?.span_id,
      start_ms: Date.now(), end_ms: 0, error: false, attributes };
  } catch { return run(); }
  try { return await run(span); }
  catch (error) { span.error = true; throw error; }
  finally {
    span.end_ms = span.start_ms + performance.now() - started;
    // ponytail: 32 pending records, one upload at a time; overload drops telemetry.
    if (pending.length < 32) pending.push(span);
    schedule();
  }
}

export function tracedFetch(input: string, options: RequestInit = {}): Promise<Response> {
  return browserSpan('browser.http', async span => {
    const headers = new Headers(options.headers);
    if (span) headers.set('traceparent', `00-${span.trace_id}-${span.span_id}-01`);
    const response = await fetch(input, { ...options, headers });
    if (span) {
      span.attributes['http.response.status_code'] = response.status;
      span.error = response.status >= 400;
    }
    return response;
  }, undefined, { 'url.full': input, 'http.request.method': options.method ?? 'GET' });
}
