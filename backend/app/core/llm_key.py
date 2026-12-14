"""AI 网关（LiteLLM）的 key：向用户中心要「这个人的」，不共用一把。

为什么按人取
~~~~~~~~~~~~
网关的额度是按人算的：友空间登录的人算在 `yonyou` 那个 team 上，每人一份。整个系统
共用一把 key 的话，网关只知道「合同审查花了多少」，不知道是谁花的,既做不到按人限额，
也没法在有人烧超时找到是谁。

为什么走服务令牌，不用用户的 session token
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
本服务是「换票即弃、自己签 JWT」的形态：``user_center.exchange_ticket()`` 验完签就把
用户中心那枚 token 丢掉，请求时手上只有自己签的 JWT。按用户会话设计的接口这里用不了。

所以用本服务自己的 ``X-Service-Token``,跟 ``user_center.yonyou_token()`` 同一个模式。
它证明的是**系统身份**不是用户身份：用户中心那边仍然会查授权表确认这个人有没有本系统
的权限，不会因为是自己人就放行。

**本模块不缓存**（2026-09-08）。缓存在**请求作用域**里，见 ``provider_store._Scope.gateway_key``：
一个请求最多要一次，请求结束就丢。原先是进程内长缓存，理由是 key 由
``HMAC(密钥, "<来源>:<工号>")`` 派生、同一来源的同一个人永远同一把，要回来的值一定相同 —— 值是相同的，
但**状态**会变：网关那边把 key 删掉之后（用户中心「先查后建」会照原值重建），攥着旧值的副本
只会一直 401，直到 pod 重启，而那时候没人会把两件事联系起来。重取的代价是一次内网 HTTP
（用户中心稳态下只向网关做一次 ``/key/info``），跟一次十几秒的模型调用比可以忽略。

key 被管理员停用或额度烧尽也是 401，那种情况重取回来的还是同一把（派生的），所以**不重试**：
网关自己的错误说明会原样出现在报错里（见 ``client._body_hint``），让人看见真实原因。

**别把 key 存进数据库、别写进日志。** 它是长期凭证，没有有效期。
"""
from __future__ import annotations

from app.request_tracing import traced

import logging

import httpx

from app.config import get_settings

_log = logging.getLogger(__name__)

class LlmKeyError(Exception):
    """要不到 key。``status`` 用于映射 HTTP 码，``detail`` 直接给前端看。"""

    def __init__(self, detail: str, status: int = 502) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status = status


@traced
def fetch_key(external_user_id: str, *, src: str = "yonyou", timeout: float = 10, sync_profile: bool = False) -> str:
    """向用户中心要这个人在本系统的网关 key。

    ``external_user_id`` 就是 ``user_account.external_user_id``，对应 ``src`` 的来源侧 userId。
    工号由用户中心自己解析（它有通讯录），本服务不用关心「有没有工号、抽不到怎么回落」
    那套口径,两边各解析一次必然会分叉。

    失败一律抛，不返回 None。要不到 key 就不该继续调模型：静默降级成「用系统公共 key」
    会把这个人的花销记到别人头上，额度限制也就形同虚设。
    """
    settings = get_settings()
    if not settings.user_center_base or not settings.user_center_service_token:
        raise LlmKeyError(
            "AI 网关未配置：请设置 user_center_base / user_center_service_token", status=503)
    if src not in ("wecom", "yonyou"):
        raise LlmKeyError("AI 网关身份来源必须是 wecom 或 yonyou", status=500)
    if not external_user_id:
        # 空的 external_user_id 会让用户中心回 404，但那时候已经绕了一圈。
        # 这种情况是本地账号没建立 SSO 映射（历史手工账号），直说比让他看 404 强。
        raise LlmKeyError("这个账号没有统一登录映射，请从用户中心重新进入本系统", status=403)

    url = settings.user_center_base.rstrip("/") + "/api/llm/key"
    try:
        r = httpx.get(url,
                      params={"app": settings.user_center_app_key, "src": src,
                              "user": external_user_id, **({"sync_profile": "1"} if sync_profile else {})},
                      headers={"X-Service-Token": settings.user_center_service_token},
                      timeout=timeout)
    except httpx.HTTPError as exc:
        raise LlmKeyError(f"连不上用户中心：{exc}", status=502) from exc

    # 五种码的处置完全不同，别合并成一句「AI 服务不可用」——
    # 401 是运维配错、403 是这个人要去申请权限、404 是他没从友空间登录过，
    # 三条给用户看的话该说的话完全不一样。
    if r.status_code == 401:
        raise LlmKeyError(
            "用户中心拒绝了本服务的 X-Service-Token：请核对 user_center_service_token", status=502)
    if r.status_code == 403:
        raise LlmKeyError("你没有本系统的 AI 使用权限，请联系管理员在用户中心开通", status=403)
    if r.status_code == 404:
        raise LlmKeyError("用户中心查不到你的友空间账号，请从友空间重新进入本系统", status=403)
    if r.status_code != 200:
        raise LlmKeyError(f"用户中心发 key 失败（HTTP {r.status_code}）", status=502)

    key = ((r.json() or {}).get("data") or {}).get("key")
    if not key:
        raise LlmKeyError("用户中心没返回 key", status=502)
    return key


@traced
def warm_on_login(external_user_id: str, *, src: str = "yonyou") -> None:
    """登录时顺手在网关那边把这个人建出来（user + 入 team + 发 key）。

    **best-effort，绝不阻断登录。** 网关挂了、权限还没配、用户中心抖一下 —— 这些都不该
    让人登不进合同审查。跟「换不到 key 就别调模型」不矛盾：那是**用**的时候必须硬失败，
    这里是登录时的预热，失败了第一次真用 AI 时会重新要。

    超时特意压到 3 秒：默认那 10 秒挂在登录路径上太长，而预热失败本来就无所谓。

    预热不为了填缓存（本模块不缓存），而是让人**出现在网关的 yonyou team 里** —— 用户中心
    收到这一发会走「查不到就建 user、入 team、发 key」，于是 team 名单反映"谁有本系统权限"，
    而不是"谁用过 AI"。
    """
    try:
        fetch_key(external_user_id, src=src, timeout=3, sync_profile=True)
    except Exception as exc:  # noqa: BLE001  # 预热失败对登录没有任何影响，只记一笔
        _log.warning("登录预热网关 key 失败 user=%s: %s", external_user_id, exc)
