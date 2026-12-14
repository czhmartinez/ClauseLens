"""友空间表单接口：``queryFormData`` —— 按 pkBo + pkBoins 取一份合同表单。

调用链：本服务 → 用友网关（access_token 向用户中心要，见 core/user_center.py）。
合同审查只读表单，不写。

返回结构为什么要"猜"
~~~~~~~~~~~~~~~~~~~
用友表单的字段名是**建表时生成的**，带随机后缀：``htmc_*``（合同名称）、
``gzfj_*``（附件）、``gzr_*``（关注人）。同一个表单模型在
不同租户/不同版本下后缀都不一样，所以**不能按字段名取值**，只能按前缀 + 值的形状认：

    gzfj_*  值是 JSON 字符串，解出来有 files[]      → 附件（要审的合同就在这儿）
    gzr_*   值是 JSON 字符串，解出来是 [{userId,userName}]  → 关注人
    htmc_*  普通字符串                              → 合同名称

固定字段（``createuser`` / ``startdept`` / ``status`` / ``ts`` / ``pk_boins``）是平台的，
那几个可以直接按名字取。

# ponytail: 前缀是从用友给的样例里读出来的经验规则，不是契约。真实表单里冒出新前缀时，
# 走 raw 兜底（原始 data 原样带回），而不是在这里堆特例。
"""
from __future__ import annotations

from app.request_tracing import traced

import json
from typing import Any

import httpx
from urllib.parse import urlsplit

from app.core import user_center as uc

_FORM_PATH = "/yonbip/uspace/openapi/iform/queryFormData"


def _loads(v: Any) -> Any:
    """用友把嵌套结构塞成 JSON 字符串。解不动就原样返回，别抛。"""
    if not isinstance(v, str) or not v.strip():
        return None
    try:
        return json.loads(v)
    except ValueError:
        return None


def _files_in(value: Any) -> list[dict[str, Any]]:
    """把一个字段值里的附件列表认出来 —— **按形状认，不认字段前缀**。

    一种格式的附件在 ``gzfj_*``、
    裹在 ``{"files": [...]}`` 里；另一种格式的附件字段中，
    值直接就是一个 file 列表，文件 id 也不叫 ``fileKey`` 而是 ``fid`` / ``newFileId``。
    前缀是建表时生成的，认前缀等于赌运气，所以改成认形状：能解成 JSON、
    里面是 dict 列表、每项同时有"地址"和"文件名"，那就是附件。

    关注人（``gzr_*``，只有 userId/userName）和普通字段不满足这个形状，不会被误认。

    值也可能直接是列表或对象而不是 JSON 字符串：审批单页面接口把流程附件放在
    ``instanceAttachments`` 原生数组里，开放接口若照此返回，
    只认字符串会把它静默丢掉。这类文件标 ``form_field=False``，挑主合同时排在表单附件字段之后。
    """
    form_field = isinstance(value, str)
    blob = _loads(value) if form_field else value
    items = blob.get("files") if isinstance(blob, dict) else blob
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for f in items:
        if not isinstance(f, dict):
            continue
        url, name = f.get("url") or "", f.get("filename") or f.get("name") or ""
        if not url or not name:
            continue
        out.append({
            "name": name,
            "url": url,
            "file_key": f.get("fileKey") or f.get("fid") or f.get("newFileId") or "",
            "content_type": f.get("type") or "",
            "size": f.get("filesize") or f.get("size") or 0,
            # signType=1 是签署后的版本；要审的通常是它，但这里只如实带出，不替调用方挑
            "sign_type": str(f.get("signType") or ""),
            "form_field": form_field,
        })
    return out


def parse_form(data: dict[str, Any]) -> dict[str, Any]:
    """``queryFormData`` 的 data → 归一化结构。纯函数，不联网，自检钉在测试里。

    ``files`` 里每一项保留 ``fileKey`` —— 下载附件要用它，别只留 url。
    """
    title, files, watchers = "", [], []
    for key, value in data.items():
        found = _files_in(value)
        if found:
            files.extend(found)
        elif key.startswith("gzr_"):
            for w in _loads(value) or []:
                if isinstance(w, dict) and w.get("userId"):
                    watchers.append({"user_id": w["userId"], "name": w.get("userName") or ""})
        elif key.startswith("htmc_") and isinstance(value, str) and value.strip():
            title = value.strip()

    return {
        "title": title,
        "files": files,
        "watchers": watchers,
        "creator": data.get("createuser") or "",
        "modifier": data.get("modifyuser") or "",
        "dept_id": data.get("startdept") or "",
        "org_id": data.get("startorg") or "",
        "status": data.get("status") or "",
        "created_at": data.get("ts") or "",
        "pk_boins": data.get("pk_boins") or "",
        "raw": data,          # 前缀规则漏掉的字段还能从这儿捞，不至于卡住联调
    }


@traced
def query_form(pk_bo: str, pk_boins: str, app_source: str = "", *, _retried: bool = False) -> dict[str, Any]:
    """按表单模型 id + 实例 id 取表单数据。失败一律抛 ``UserCenterError``。

    ``_retried`` 是内部标志：token 失效（310036）时作废缓存自取一枚新的**重来一次**，
    只重来一次。多副本下这是必需的 —— 每个副本各缓存各的 token，A 副本作废了 B 副本
    照旧拿着死 token 用，用户会随机撞 409。而这个 token 本服务能自取（X-Service-Token），
    根本不必把人打发回友空间重进。
    """
    if not pk_bo or not pk_boins:
        raise uc.UserCenterError("pk_bo / pk_boins 必填", status=400)
    token, gateway = uc.yonyou_token()
    try:
        r = httpx.post(gateway.rstrip("/") + _FORM_PATH, params={"access_token": token},
                       json={"pkBo": pk_bo, "pkBoins": pk_boins, "appSource": app_source},
                       timeout=15)
    except httpx.HTTPError as exc:
        raise uc.UserCenterError(f"连不上用友网关：{exc}", status=502) from exc
    if r.status_code != 200:
        raise uc.UserCenterError(f"用友接口 HTTP {r.status_code}", status=502)
    try:
        body = r.json()
    except ValueError as exc:
        raise uc.UserCenterError("用友接口返回的不是 JSON", status=502) from exc

    # 业务码：文档示例是数字 200，实测又回过字符串 "200" —— 两种都认，别写死一种。
    # **token 失效回的是 HTTP 200 + code 310036**，按状态码判会把它当成"查到了空表单"。
    code = str(body.get("code"))
    if code == "310036":
        uc.invalidate_yonyou_token()          # 本副本缓存的那枚废了
        if not _retried:
            return query_form(pk_bo, pk_boins, app_source, _retried=True)   # 自取新 token 再来一次
        raise uc.UserCenterError("用友凭证反复失效：请检查用户中心该系统的友空间配置", status=502)
    if code not in ("200", "00000"):
        raise uc.UserCenterError(f"用友接口报错 {code}：{str(body.get('message'))[:120]}", status=502)

    data = body.get("data")
    if not isinstance(data, dict) or not data:
        raise uc.UserCenterError("查不到该表单（pk_bo / pk_boins 不匹配）", status=404)
    return parse_form(data)


def pick_contract_file(files: list[dict[str, Any]]) -> dict[str, Any] | None:
    """一份表单里挑出"要审的那个文件"；**没附件就是 None，不是错误**。

    优先 ``signType != "1"`` 的原件 —— 合同审查是**签之前**的事，签署版是结果不是待审稿。
    只有一个附件时这条规则不生效，就是它。

    人在友空间表单里还没传合同就点了"AI审核合同"是常事，那只是"没有可带的文件"，
    照常让他在 /intake 手动传即可 —— 不该当异常抛。

    表单附件字段（电子合同）里有候选时只在其中挑：流程附件里的技术协议、报价单等
    同样识别为「其他附件」，不能顶替表单里那份合同；表单字段没有合同时才从流程附件里挑。
    """
    from app.services.attachments import classify
    candidates = [f for f in files if classify(f.get("name", ""), "")[0] == "archive"]
    candidates = [f for f in candidates if f.get("form_field", True)] or candidates
    return next((f for f in candidates if f.get("sign_type") != "1"), candidates[0] if candidates else None)


@traced
def download_file(url: str) -> bytes:
    """把表单附件下回来（服务端下载：这枚 access_token 不能出后端）。

    与 ``query_form`` 同一个坑：**用友出错也回 HTTP 200**，body 是 JSON。
    只看状态码的话会把一段错误 JSON 当成合同正文存进库，所以这里必须验一下形状。

    ``url`` 可能是相对路径（本组织合同表单给的就是 ``/yonbip-ec-iform/filesystem/...``），
    这时拼**网关的 host 根**，不是网关那条带 ``/iuap-api-gateway`` 的完整前缀
    —— 2026-09-03 实测：带前缀 404，host 根 200 且首字节是 ``%PDF-``。
    """
    if not url:
        raise uc.UserCenterError("该附件没有下载地址", status=502)
    token, gateway = uc.yonyou_token()
    if url.startswith("/"):
        url = f"{urlsplit(gateway).scheme}://{urlsplit(gateway).netloc}{url}"
    try:
        r = httpx.get(url, params={"access_token": token}, timeout=60, follow_redirects=True)
    except httpx.HTTPError as exc:
        raise uc.UserCenterError(f"下载附件失败：{exc}", status=502) from exc
    if r.status_code != 200:
        raise uc.UserCenterError(f"下载附件 HTTP {r.status_code}", status=502)
    if r.headers.get("content-type", "").startswith("application/json") or r.content[:1] == b"{":
        raise uc.UserCenterError(f"用友没给文件，给的是错误：{r.text[:120]}", status=502)
    return r.content
