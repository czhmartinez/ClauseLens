"""OpenAI 兼容 LLM 客户端（httpx）。"""
from __future__ import annotations

from app.request_tracing import traced

import json
import logging
import math
import re
import time
from typing import Any, Iterator

import httpx

from app.config import ProviderConfig

logger = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


_FENCE_RE = re.compile(r"^```(?:json)?|```$", re.MULTILINE)


def coerce_json_text(raw: str) -> str:
    """把"看起来像 JSON"的模型输出收拾成能 ``json.loads`` 的样子：剥 ``` 围栏、取首尾花括号区间。

    为什么要在客户端做：经 LiteLLM（``drop_params: true``）时，上游模型不支持
    ``response_format`` 会被**静默丢弃、不报错**，于是回来一段带围栏的 JSON。调用方
    （内规执行器、常法 reviewer）直接 ``json.loads`` 就抛，每条规则静默落成"需确认"——
    全绿跑完、全是需确认、一行报错都没有。原先只有要素抽取和 key-info 自己剥，
    提到这里三个调用点就都有了。收拾不出来就原样返回，让调用方照旧报错，不假装成功。
    """
    if not isinstance(raw, str):
        return raw
    s = _FENCE_RE.sub("", raw.strip()).strip()
    i, j = s.find("{"), s.rfind("}")
    return s[i:j + 1] if 0 <= i < j else s


def _looks_like_unsupported_json_mode(exc: Exception) -> bool:
    """这条 4xx 是不是在说"我不认 response_format"。"""
    m = str(exc).lower()
    return any(k in m for k in ("response_format", "json_object", "json mode", "unsupported_value"))


def _body_hint(resp: httpx.Response) -> str:
    """把上游报文里那句人话摘出来（model not found / 余额不足 / key 无权），截断防日志爆。"""
    try:
        data = resp.json()
    except ValueError:
        return resp.text[:200]
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        return str(err.get("message") or err)[:300]
    return str(err or data)[:300]


def _retry_after(resp: httpx.Response, *, fallback: float) -> float:
    """``Retry-After``（秒）；完整等待网关声明的限流窗口，无效值才退回指数退避。"""
    raw = resp.headers.get("retry-after", "")
    try:
        seconds = float(raw)
    except ValueError:
        return fallback
    return seconds if math.isfinite(seconds) and seconds >= 0 else fallback


def _model_ids(resp: httpx.Response) -> list[str]:
    try:
        return [m.get("id", "") for m in (resp.json().get("data") or [])]
    except (ValueError, AttributeError):
        return []


class LLMClient:
    def __init__(
        self,
        provider: ProviderConfig,
        transport: httpx.BaseTransport | None = None,
        *,
        deepseek_user_id: str | None = None,
    ) -> None:
        self.provider = provider
        self._deepseek_user_id = deepseek_user_id
        headers = {"Content-Type": "application/json"}
        if provider.api_style == "anthropic":
            # Anthropic Messages 协议（/v1/messages）。同时给 x-api-key 与 Bearer，兼容
            # 官方（x-api-key）与用 Bearer 的兼容网关（如 DeepSeek anthropic）。
            if provider.api_key:
                headers["x-api-key"] = provider.api_key
                headers["Authorization"] = f"Bearer {provider.api_key}"
            headers["anthropic-version"] = "2023-06-01"
        elif provider.api_key:
            headers["Authorization"] = f"Bearer {provider.api_key}"
        self._client = httpx.Client(
            base_url=provider.base_url, timeout=provider.timeout_seconds, headers=headers, transport=transport,
        )

    def _payload(self, messages, *, json_mode=False, stream=False, temperature=0.2, **kwargs):
        payload: dict[str, Any] = {"model": self.provider.model, "messages": messages, "temperature": temperature, "stream": stream}
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if self.provider.no_cache:
            # 网关（LiteLLM）的响应缓存：同一份合同「重新执行」会拿回上一次的答案，页面显示
            # 用时 0.3s 像秒回，对抗复核的"独立判断"也会被同一份缓存污染。审查要的是每次真算。
            # 只在显式开了这个开关的档发送 —— 直连 OpenAI/DeepSeek 收到未知字段可能 400。
            payload["cache"] = {"no-cache": True, "no-store": True}
        payload.update(kwargs)
        if self._deepseek_user_id is not None:
            payload["user_id"] = self._deepseek_user_id
        return payload

    @traced
    def chat(self, messages, *, json_mode=False, temperature=0.2, timeout=None, **kwargs) -> str:
        if self.provider.api_style == "responses":
            return coerce_json_text(self._chat_responses(messages, json_mode=json_mode, timeout=timeout, **kwargs)) \
                if json_mode else self._chat_responses(messages, json_mode=json_mode, timeout=timeout, **kwargs)
        if self.provider.api_style == "anthropic":
            out = self._chat_anthropic(messages, timeout=timeout, **kwargs)
            return coerce_json_text(out) if json_mode else out   # anthropic 无 response_format，靠 prompt
        payload = self._payload(messages, json_mode=json_mode, stream=False, temperature=temperature, **kwargs)
        try:
            data = self._post_with_retry("/chat/completions", payload, timeout=timeout)
        except LLMError as exc:
            # response_format 不被支持时**只降级这一次**：直连的本地模型会 400 明说，而经
            # LiteLLM（drop_params=true）则是静默丢弃参数 —— 后者不会到这儿，靠下面的
            # coerce_json_text 兜住"回了带围栏的 JSON"。两条路都不让调用方拿到非法 JSON。
            if not (json_mode and _looks_like_unsupported_json_mode(exc)):
                raise
            logger.warning("端点不支持 response_format，降级为纯 prompt 约束：%s", str(exc)[:160])
            payload = self._payload(messages, json_mode=False, stream=False, temperature=temperature, **kwargs)
            data = self._post_with_retry("/chat/completions", payload, timeout=timeout)
        content = data["choices"][0]["message"]["content"]
        return coerce_json_text(content) if json_mode else content

    def _chat_anthropic(self, messages, *, timeout=None, max_tokens=16384, **kwargs) -> str:
        """Anthropic Messages 协议（POST /v1/messages）。system 抽到顶层；content 取 text block。"""
        system = "\n".join(
            m["content"] for m in messages if isinstance(m, dict) and m.get("role") == "system")
        msgs = [{"role": m["role"], "content": m["content"]}
                for m in messages if isinstance(m, dict) and m.get("role") != "system"]
        payload: dict[str, Any] = {"model": self.provider.model, "max_tokens": max_tokens, "messages": msgs}
        if system:
            payload["system"] = system
        kwargs.pop("response_format", None)  # Anthropic 无 response_format（json 靠 prompt）
        payload.update(kwargs)
        if self._deepseek_user_id is not None:
            payload["metadata"] = {"user_id": self._deepseek_user_id}
        data = self._post_with_retry("/v1/messages", payload, timeout=timeout)
        text = "".join(b.get("text", "") for b in (data.get("content") or []) if b.get("type") == "text")
        if not text and data.get("stop_reason") == "max_tokens":
            if payload["max_tokens"] < 32768:
                payload = {**payload, "max_tokens": 32768}
                data = self._post_with_retry("/v1/messages", payload, timeout=timeout)
                text = "".join(b.get("text", "") for b in (data.get("content") or []) if b.get("type") == "text")
            if not text and data.get("stop_reason") == "max_tokens":
                raise LLMError("模型思考链耗尽 max_tokens 未返回正文")
        return text

    def _chat_responses(self, messages, *, json_mode=False, timeout=None, **kwargs) -> str:
        if self._deepseek_user_id is not None:
            raise LLMError("DeepSeek user_id 隔离仅支持 Chat Completions 或 Anthropic Messages")
        payload: dict[str, Any] = {"model": self.provider.model, "input": messages}
        if json_mode:
            payload["text"] = {"format": {"type": "json_object"}}
        payload.update(kwargs)
        data = self._post_with_retry("/responses", payload, timeout=timeout)
        return self._extract_responses_text(data)

    @traced
    def respond(self, messages, *, tools=None, timeout=None, **kwargs) -> dict[str, Any]:
        """Responses API 原始返回（供 web_search 等需要 annotations/citations 的工具用）。"""
        payload: dict[str, Any] = {"model": self.provider.model, "input": messages}
        if tools:
            payload["tools"] = tools
        payload.update(kwargs)
        return self._post_with_retry("/responses", payload, timeout=timeout)

    @staticmethod
    def _extract_responses_text(data: dict[str, Any]) -> str:
        txt = data.get("output_text")
        if isinstance(txt, str) and txt:
            return txt
        parts: list[str] = []
        for item in data.get("output") or []:
            if item.get("type") == "message":
                for c in item.get("content") or []:
                    if c.get("type") in ("output_text", "text") and c.get("text"):
                        parts.append(c["text"])
        return "".join(parts)

    @staticmethod
    def extract_citations(data: dict[str, Any]) -> list[dict[str, str]]:
        """从 Responses 返回提取 url_citation 来源（去重保序）。web_search 的 grounding 依据。"""
        seen: set[str] = set()
        out: list[dict[str, str]] = []
        for item in data.get("output") or []:
            if item.get("type") != "message":
                continue
            for c in item.get("content") or []:
                for ann in c.get("annotations") or []:
                    if ann.get("type") == "url_citation" and ann.get("url") and ann["url"] not in seen:
                        seen.add(ann["url"])
                        out.append({"url": ann["url"], "title": ann.get("title") or ""})
        return out

    def _post_with_retry(self, path: str, payload: dict[str, Any], timeout=None) -> dict[str, Any]:
        """POST + 重试。**只重试重试得有意义的**：5xx 与传输错误。

        4xx 是"你请求得不对"，重试一次不会变对：模型名写错、key 没授权这个模型、余额用完
        —— 网关后面挂多家模型时这些都是家常便饭。原先一律重试 3 次，结果是每条规则白等
        1.5s（22 条并发 8 ≈ 多等 4 秒）才告诉你配错了，还把错因埋在重试计数里。
        429 例外：它是"现在别打，等等再来"，完整等待 ``Retry-After``（无头则指数退避）。
        """
        attempts = self.provider.max_retries + 1
        last_err: Exception | None = None
        eff_timeout = timeout if timeout is not None else self._client.timeout
        for i in range(attempts):
            t0 = time.perf_counter()
            try:
                resp = self._client.post(path, json=payload, timeout=eff_timeout)
                if resp.status_code >= 500:
                    raise httpx.HTTPStatusError(f"server error {resp.status_code}", request=resp.request, response=resp)
                if resp.status_code == 429:
                    if i >= attempts - 1:
                        raise LLMError(f"LLM 限流（429）{attempts} 次仍未通过：{_body_hint(resp)}")
                    time.sleep(_retry_after(resp, fallback=0.5 * (2 ** i)))
                    continue
                if 400 <= resp.status_code < 500:
                    # 立刻抛，并把上游报文带出来 —— "model not found" 这类信息全在里面
                    raise LLMError(f"LLM 调用被拒（{resp.status_code}）：{_body_hint(resp)}")
                resp.raise_for_status()
                _record_llm((time.perf_counter() - t0) * 1000)   # P1.5 LLM 延迟埋点
                return resp.json()
            except httpx.TimeoutException as exc:
                # 超时不重试：长文本生成重试只会重复慢调用、放大等待。
                raise LLMError(f"LLM 调用超时（{eff_timeout}）：{exc}") from exc
            except (httpx.HTTPStatusError, httpx.TransportError) as exc:
                last_err = exc
                if i < attempts - 1:
                    busy = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 503
                    # 503 是网关/上游过载：半秒内重打大概率还是 503，按 Retry-After 或 2s/4s 退避
                    time.sleep(_retry_after(exc.response, fallback=2.0 * (2 ** i)) if busy else 0.5 * (2 ** i))
        raise LLMError(f"LLM 调用在 {attempts} 次尝试后失败: {last_err}")

    @traced
    def probe(self) -> dict[str, Any]:
        """端点探活：**不发真实补全**。

        原先「测试连接」发一条 "ping" 走 chat —— 经网关会计费、进响应缓存、进 spend log，
        点一次测试就污染一次账单和缓存。改成打模型目录（GET /models，各家 OpenAI 兼容口都有）：
        200=通；401/403=通但鉴权不对（这也是有用的结论，别当成"连不上"）；只有目录口不存在
        （404/405）才退回一条极短的 chat。
        """
        try:
            r = self._client.get("/models", timeout=10)
        except httpx.HTTPError as exc:
            return {"ok": False, "how": "GET /models", "detail": f"连不上：{exc}"}
        if r.status_code == 200:
            return {"ok": True, "how": "GET /models", "detail": f"端点可达，模型目录 {len(_model_ids(r))} 条"}
        if r.status_code in (401, 403):
            return {"ok": False, "how": "GET /models", "detail": f"端点可达但鉴权失败（{r.status_code}）：{_body_hint(r)}"}
        if r.status_code in (404, 405):
            try:
                reply = self.chat([{"role": "user", "content": "ping"}], max_tokens=4)
            except Exception as exc:  # noqa: BLE001 探活失败如实回错
                return {"ok": False, "how": "chat（该端点无 /models）", "detail": str(exc)[:300]}
            return {"ok": True, "how": "chat（该端点无 /models）", "detail": (reply or "")[:120]}
        return {"ok": False, "how": "GET /models", "detail": f"HTTP {r.status_code}：{_body_hint(r)}"}

    @traced
    def chat_stream(self, messages, *, temperature=0.2, **kwargs) -> Iterator[str]:
        payload = self._payload(messages, stream=True, temperature=temperature, **kwargs)
        with self._client.stream("POST", "/chat/completions", json=payload) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[len("data:"):].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                    delta = chunk["choices"][0]["delta"].get("content")
                except (json.JSONDecodeError, KeyError, IndexError):
                    continue
                if delta:
                    yield delta

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "LLMClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _record_llm(duration_ms: float) -> None:
    """LLM 延迟埋点（P1.5）；observability 不可用时静默跳过。"""
    try:
        from app.core.observability import record_llm
        record_llm(duration_ms)
    except Exception:  # noqa: BLE001
        pass


def failure_reason(exc: Exception) -> str:
    """LLM 调用失败转人工时给使用者看的原因：繁忙、超时、配置问题要分开说，处理办法不同。"""
    msg = str(exc)
    if isinstance(exc, json.JSONDecodeError):
        return "模型返回内容无法解析"
    if "server error 5" in msg or "限流" in msg:
        return "模型服务繁忙，重试后仍未成功，可稍后重新审查"
    if "超时" in msg:
        return "模型响应超时"
    if "被拒" in msg:
        return "模型调用被拒（模型配置或鉴权问题，请联系管理员）"
    return "模型暂不可用"
