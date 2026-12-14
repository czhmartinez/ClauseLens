"""本组织用户中心对接 —— 本服务**只验签，不签发**身份。

拓扑：用户中心（clauselens-user-center）持有企微/友空间凭证、查通讯录、算准入名单，
签出一枚 HMAC token；本服务拿到后本地验签就知道"这次请求是谁"。所以这里
**不需要** Redis、不需要企微/用友的任何密钥、不需要自己实现一遍 SSO。

需要的配置只有三项（见 config.Settings）：

    user_center_base            http://127.0.0.1:8090/user-center
    user_center_app_key         contract-review        ← 用户中心「系统管理」里登记的 app_key
    user_center_session_secret  <与用户中心 WECOM_SESSION_SECRET 完全一致>

验签格式必须与用户中心 ``wecom_auth/session.py::_sign_envelope`` 逐字节一致：

    token   = b64url(json_payload) "." b64url(hmac_sha256(secret, b64url_payload))
    payload = {"sub", "name", "exp", "employee_no", "dept_name", "apps", "src", ...}

这段是照抄用户中心 ``integration/verify_session.py`` 的核心（那个文件是给 Flask 项目
整份拷走用的；本项目是 FastAPI + pydantic-settings，所以只搬那 20 行验签，配置改走
get_settings()）。**用户中心改了签名算法，这里必须同步改。**

已知代价（别以为没有）：
* 共享对称密钥 —— 任一接入方被攻破即可伪造全体 token。内网可接受。
* 无吊销 —— token 有效到 exp 为止，离职/移出名单不会立即失效，靠 TTL 收敛。
"""
from __future__ import annotations

from app.request_tracing import traced

import base64
import hashlib
import hmac
import json
import time
from typing import Any, Literal

import httpx

from app.config import get_settings


class UserCenterError(Exception):
    """票据换不出身份。``status`` 用于映射 HTTP 码，``detail`` 直接给前端看。"""

    def __init__(self, detail: str, status: int = 401) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status = status


def verify_session(token: str) -> dict[str, Any] | None:
    """校验用户中心签发的 token，返回 payload；非法 / 过期 / 未配密钥一律 None。

    失败关闭：密钥没配就谁都进不来，而不是"没配就放行"。
    """
    secret = get_settings().user_center_session_secret.encode("utf-8")
    if not secret or not token or "." not in token:
        return None
    payload_b64, sig = token.rsplit(".", 1)
    expect = base64.urlsafe_b64encode(
        hmac.new(secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
    ).rstrip(b"=").decode("ascii")
    if not hmac.compare_digest(expect, sig):
        return None
    try:
        raw = base64.urlsafe_b64decode(payload_b64 + "=" * (-len(payload_b64) % 4))
        payload = json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if int(payload.get("exp", 0)) <= int(time.time()):
        return None
    return payload


def has_access(payload: dict[str, Any]) -> bool:
    """本系统在不在这个人的准入名单里。

    ``apps`` claim 由用户中心签发时盖上，形状 ``{"<app_key>": [<角色>...]}``。
    **准入只看 key 在不在**；claim 缺失（老 token）一律拒绝，不是放行。
    """
    app_key = get_settings().user_center_app_key
    if not app_key:
        return True
    return app_key in (payload.get("apps") or {})


def app_roles(payload: dict[str, Any]) -> list[str]:
    """这个人在本系统的角色（用户中心「权限管理」里那个下拉挑的）。空列表 = 普通用户。"""
    return list((payload.get("apps") or {}).get(get_settings().user_center_app_key) or [])


@traced
def exchange_ticket(ticket: str, *, src: Literal["wecom", "yonyou"] = "yonyou") -> dict[str, Any]:
    """一次性 ``sso_ticket`` → 已验签的 payload。

    两步，缺一不可：

    1. 拿票去用户中心换 token（票是一次性的，**必须由服务端换**，前端换了后端就没得验）
    2. **本地验签**那枚 token —— 不信这次 HTTP 响应的 JSON，只信 HMAC。
       少了这一步，能冒充用户中心域名的人就能伪造任意身份。

    友空间的票走 ``/api/yonyou/exchange``；企微那侧是 ``/api/wecom/exchange``，
    两边互相拒收对方的票（用户中心那边按 ``src`` claim 隔离），所以这里也不共用。

    返回的 payload **不含**用户的 session token：本服务不留任何用户凭证。
    """
    settings = get_settings()
    if not settings.user_center_base or not settings.user_center_session_secret:
        raise UserCenterError("统一登录未配置：请设置 user_center_base / user_center_session_secret",
                              status=503)
    url = settings.user_center_base.rstrip("/") + f"/api/{src}/exchange"
    try:
        r = httpx.post(url, json={"ticket": ticket}, timeout=10)
    except httpx.HTTPError as exc:
        raise UserCenterError(f"连不上用户中心：{exc}", status=502) from exc
    if r.status_code != 200:
        # 401 = 票无效/已用/过期，这是最常见的一种（刷新页面重复用票）
        raise UserCenterError("票据无效、已使用或已过期，请从友空间重新进入",
                              status=401 if r.status_code == 401 else 502)
    token = (r.json().get("data") or {}).get("token") or ""
    payload = verify_session(token)
    if payload is None:
        # 换回来的东西验不过签 —— 要么密钥两边不一致，要么这个"用户中心"是假的
        raise UserCenterError("用户中心返回的 token 验签失败：请核对 user_center_session_secret",
                              status=502)
    if payload.get("src") != src:
        raise UserCenterError("用户中心返回的身份来源与换票入口不一致", status=502)
    if not has_access(payload):
        raise UserCenterError("你没有本系统的访问权限，请联系管理员在用户中心开通", status=403)
    # 到此为止：用户的 session token 用完即弃，本服务一个字节都不留。
    # （2026-09-02 前这里会把它带出去给 refresh_yonyou_token 预热用友凭证——那条路已改成
    #  用本服务自己的 X-Service-Token 自取，不再借用户的会话。）
    return payload


# --- 用友应用级 access_token（向用户中心要，本服务不持有 appSecret）-------------
#
# 这枚 token 是**应用级**的：整个 contract-review 共用一把，与"谁登录了"无关。
#
# 怎么取（2026-09-02 改）：用本服务自己的 ``user_center_service_token`` 走
# ``X-Service-Token`` 直接向用户中心要，**不需要任何用户上下文**。
# 之前是"用户换票登录那一刻，顺手拿他的 session token 换一把缓存进程里"——那条路有两个洞：
#   * 多副本：A 副本换的票 B 副本看不见 → 用户刚从友空间进来，查表单却被 409 赶回去；
#   * 单副本也中招：pod 重启（每次滚动发版）后，早先登录的用户查表单同样 409。
# 现在任何副本、任何时刻都能自取，进程缓存退化成**纯优化**：冷了自己填，不再把用户赶走。
#
# 缓存不加锁：并发查表单最多让几个请求各发一次内部 HTTP，而用户中心那边本来就有 Redis
# 缓存扛着（见其 client.get_access_token），重复取的代价可以忽略，不值一个锁。
_TOKEN_CACHE: dict[str, Any] = {"value": "", "expires_at": 0.0, "gateway_url": ""}


def _cached_token() -> tuple[str, str] | None:
    if _TOKEN_CACHE["value"] and _TOKEN_CACHE["expires_at"] > time.time():
        return _TOKEN_CACHE["value"], _TOKEN_CACHE["gateway_url"]
    return None


def _fetch_yonyou_token() -> tuple[str, str]:
    """向用户中心自取一枚用友 access_token 并缓存。失败一律抛 UserCenterError。"""
    settings = get_settings()
    if not settings.user_center_base or not settings.user_center_service_token:
        raise UserCenterError(
            "用友接口未配置：请设置 user_center_base / user_center_service_token", status=503)
    try:
        r = httpx.get(settings.user_center_base.rstrip("/") + "/api/yonyou/token",
                      params={"app": settings.user_center_app_key},
                      headers={"X-Service-Token": settings.user_center_service_token}, timeout=10)
    except httpx.HTTPError as exc:
        raise UserCenterError(f"连不上用户中心：{exc}", status=502) from exc
    if r.status_code == 401:
        # 配错密钥和"用户没权限"是两回事：这条是运维问题，别让用户去友空间重进白折腾
        raise UserCenterError(
            "用户中心拒绝了本服务的 X-Service-Token：请核对 user_center_service_token 与用户中心该系统的登记值",
            status=502)
    if r.status_code != 200:
        raise UserCenterError(f"用户中心取用友凭证失败（HTTP {r.status_code}）", status=502)
    try:
        data = (r.json() or {}).get("data") or {}
    except ValueError as exc:
        raise UserCenterError("用户中心返回的不是 JSON", status=502) from exc
    token = data.get("access_token")
    if not token:
        raise UserCenterError("用户中心没返回 access_token（该系统可能未开通友空间）", status=502)
    gateway = data.get("gateway_url") or ""
    _TOKEN_CACHE.update({
        "value": token,
        # 用剩余寿命的 9 成，别卡着到期边界发请求；用户中心那边的 expires_at 是绝对秒
        "expires_at": time.time() + max((float(data.get("expires_at", 0)) - time.time()) * 0.9, 0),
        "gateway_url": gateway,
    })
    return token, gateway


@traced
def yonyou_token() -> tuple[str, str]:
    """当前可用的 ``(access_token, gateway_url)``；缓存冷了就自己去取。"""
    return _cached_token() or _fetch_yonyou_token()


def invalidate_yonyou_token() -> None:
    """用友回 310036（token 已失效）时作废这枚，下次调用会重新自取。"""
    _TOKEN_CACHE.update({"value": "", "expires_at": 0.0, "gateway_url": ""})
