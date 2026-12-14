# ClauseLens 上游系统接入 / Upstream integration v1

适用于 OA、ERP、CLM 或自建审批系统。上游把自己的字段映射为下面的统一请求，由服务器主动向 ClauseLens 推送。不依赖用友单据 ID、企业微信登录或特定用户中心，不接受下载 URL。旧的供应商专用入口默认不注册；只有在已授权且配置完整的原有部署中才启用 `LEGACY_UPSTREAM_ADAPTER_ENABLED=true`，无需为新项目启用。

Upstream applications push normalized requests server-to-server. Vendor-specific credentials and form IDs are not part of v1. The legacy adapter is opt-in and is not required.

## 1. 鉴权和能力发现 / Authentication and discovery

- 使用单独创建的最小权限本地账号，从 `POST /auth/login` 获得 ClauseLens 访问令牌。由上游后端保管，不在 URL 或前端暴露。请求使用 `Authorization: Bearer <token>`。V1 不接受代填他人身份、供应商 SSO 票据或长期静态密钥；合同归属当前令牌账号，读取沿用系统现有权限。
- 调用 `GET /integration/v1/capabilities` 获取支持的合同类型、敏感度、字段及当前数据声明版本。上传前从 `GET /contracts/data-notice` 核对声明并获得授权。
- 以部署实际 API 基址（如同源代理的 `/api`）为准，Swagger 路径为 `/docs`。生产环境使用 HTTPS，在网关设置请求体上限；JSON 内 Base64 体积约为原文件的 4/3。文件解码后仍受 `MAX_UPLOAD_MB` 限制。文本模式上限 200 万字符。

## 2. 提交 / Submit

`POST /integration/v1/contracts` · `Content-Type: application/json`

```json
{
  "source": {"system": "example-erp", "record_id": "DEMO-001", "revision": "1"},
  "document": {
    "kind": "text",
    "filename": "example.txt",
    "text": "Synthetic service agreement. This document is for integration testing only."
  },
  "sensitivity": "standard",
  "data_notice_version": "v1.0",
  "data_notice_accepted": true,
  "approval_fields": {"contract_no": "DEMO-001", "supplier": "Example Supplier"}
}
```

- 文件可改为 `{"kind":"file","filename":"example.pdf","file_base64":"<Base64 bytes>"}`，支持 PDF、DOCX、TXT。提交字节，不传鉴权或下载地址。
- `contract_type` 可选，必须是当前 ClauseLens 类型字典的名称；未传时不强行匹配供应商类型。确需指定制式模板可传 `template_code`，仍须按原有偏离逻辑审查。
- 审批字段可选：`contract_company`（买方）、`supplier`、`contract_name`、`contract_no`、`contract_amount`（含税总额，按合同币种）。上游自定义表头由调用方映射；系统按已有合同、附件、审批字段三方核对逻辑使用，不把上游值当成合同原文或权威结论。
- `sensitivity` 为必填：`standard`、`trade_secret`、`overseas_sensitive`、`classified`。有明确密级标识或更严格的本地判别信号时只升不降，返回实际分级；该检测不是完整的分类保证，调用方仍负责正确声明。
- 首次成功返回 `201`；同一登录账号、来源、单号、版本且请求内容相同的重试返回 `200`、`replayed: true` 和原合同 ID。内容变化必须更换版本号，否则返回 `409`。不同来源或账号不会因单号相同而共用接入记录。不要对同一版本用不同 Base64 表示或修改任意请求字段。

## 3. 按需后续操作 / Continue explicitly

1. 使用返回的 `contract_id` 和 `open_path` 跳到已接入合同。链接不携带 token；必须由已登录且有权限的人打开。挂在子路径时，把 `open_path` 拼到实际前端基址。
2. 附件单独调用 `POST /contracts/{contract_id}/attachments`（multipart 字段 `file`）。先补齐附件再审查。
3. 用 `POST /review/{contract_id}/internal` 或页面显式发起内规审查，需要常法的再走原常法步骤。审查结果使用 `GET /review/{review_id}`。接入不会自动发起审查、批准业务流程、注册回调或回写任何上游系统。
4. 对外部署前，用真实目标系统的脱敏样例确认账号、映射、附件、审计及限流。现在提供的是通用契约，不代表已和任何第三方平台完成联调。

## 升级 / Upgrade

桌面 SQLite 由本项目的 `scripts/bootstrap_local.py` 补齐两列和唯一索引；请先备份再重启。已有 Alembic 迁移记录且已到 `0031` 的数据库，备份后执行 `alembic upgrade head`。本次新增迁移为 `0032`，不导入历史上游公司数据。
