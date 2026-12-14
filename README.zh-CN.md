# ClauseLens · 合同审查与起草

[English](README.md) · [上游接入文档](UPSTREAM-INTEGRATION.md) · [许可协议](LICENSE) · [可复现演示](DEMO.md) · [第三方声明](THIRD-PARTY-NOTICES.md)

ClauseLens 是一个中英文双语合同工作台。它能按你自己的规则和模板检查合同，把合同正文、审批字段和附件放在一起核对，并保留审查依据。既可以独立使用，也可以接入现有 OA、ERP 或 CLM。

## 能做什么

- **合同接入与核对：** 手动上传或由上游系统提交合同，把提取出的主体、日期、金额与审批字段及附件对照。
- **按规则审查：** 维护规则、模板、条款和法律参考资料，逐条查看审查问题和证据。 组织规则支持通过 [Excel、CSV 或 JSON 导入](RULE-IMPORT.md)。
- **起草与版本比对：** 按模板和谈判立场辅助起草，对比修改前后的条款，并保留审查记录。
- **中英文切换：** 工作台支持简体中文和英文。切换界面语言不会改写合同或用户录入的内容。

内置规则和示例合同均为虚构演示材料，不包含客户合同、密钥或企业内部规则库。法律审查需要配置适用的参考资料和模型；系统不会替你批准合同，也不替代专业法律审查。

## 本地运行

准备 Node 22、npm 10（见[前端配置](frontend/package.json)）、Python 3.12（见[后端配置](backend/pyproject.toml)）、`uv` 和 `redis-server`。

在项目根目录运行：

```sh
(cd backend && uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -e .)
(cd frontend && npm ci)
bash start-local.sh
```

首次运行时为本地账号 `local-admin` 设置至少 12 个字符的独立密码。打开 **http://127.0.0.1:5178**，登录后可用[虚构合同](samples/)试跑，工具栏可切换语言和外观（跟随系统、浅色、深色）。登录页同样可以切换外观，选择会保存在当前浏览器。前端、后端和 Redis 默认只监听本机的 5178、8008 和 6388 端口。数据库和初始化状态保存在 `backend/.clauselens/`，不要随源码发布。

服务器部署请先参考[后端数据库配置](backend/README.md)。前端用 `npm run build` 构建，使用 `VITE_API_BASE_URL` 指定 API 地址；部署在子目录时使用 `VITE_BASE_PATH`。本地启动脚本不用于生产。处理真实合同前，请先配置 HTTPS、访问权限、备份、经授权的模型端点和数据处理规则。

## 接入上游系统

[通用接入 API](UPSTREAM-INTEGRATION.md) 接受文本或 PDF、DOCX、TXT 文件，可附标准化审批字段。同一来源、单号、版本和请求体的重试会返回原记录；内容变更需使用新版本。接入不会自动发起审查、批准合同或回写上游。

## 许可与商用

ClauseLens 项目代码采用 [PolyForm Noncommercial License 1.0.0](LICENSE)，属于**源码公开**。超出许可范围的使用须另行取得权利人的书面授权；商业授权请联系项目维护者。第三方组件，包括随项目分发的字体和运行时资源，仍按各自许可使用，不由本项目协议替代。
