# Submission demo: one purchase, one discrepant amount

All parties and records in this demo are fictional. Use a disposable local instance initialized with the steps in [README](README.md), not a live customer instance. No model key or legal reference library is needed.

## Run it

From the repository root, after starting the local app:

```sh
backend/.venv/bin/python backend/scripts/replay_submission_demo.py
```

Enter the password you set for `local-admin` during local setup. The script prints two relative `open_path` links; open them under the frontend address (default: `http://127.0.0.1:5178`). This replay creates **two synthetic contract records** in the local database. It does not send records to another system, and it does not run a model or approve a contract.

## What to show

1. **First revision.** An upstream approval lists **CNY 12,500**. The [contract](samples/submission/purchase-agreement.txt) and [award notice](samples/submission/采购定标单.txt) both show **CNY 12,000**. On the intake page, open **Attachments** and find the amount comparison. The three sources appear together, with an explicit **CNY 500** difference and a mismatch status.
2. **Second revision.** The fictional upstream approval is corrected to CNY 12,000 and passed as a new revision. Open the second record and check the amount row again: all three inputs agree, without changing the original record.
3. **Retry.** The script also repeats each identical intake request. Both retries return their existing records instead of creating duplicates.

The demo proves evidence-based amount reconciliation and retry behavior, not legal validity or automated approval. Optional OCR and the Word add-in are not part of this demo.

## 中文演示提示

从项目根目录运行上方脚本，输入本地管理员密码。在脚本给出的两条链接里分别打开「附件 → 三方对齐 → 合同金额」。第一版审批为 **12,500 元**，合同与定标单均为 **12,000 元**，页面标出相差 **500 元**；第二版修正审批数字后三方一致。脚本会验证原样重试不重复入库。全程使用虚构材料，无需配置模型。

## Browser evidence / 浏览器实测

- [Revision 1 — CNY 500 mismatch / 第一版金额不一致](docs/demo/amount-mismatch.png)
- [Revision 2 — all three amounts match / 第二版金额一致](docs/demo/amount-match.png)

These captures come from the synthetic replay. Original document titles and parties remain in their source language.
