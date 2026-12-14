# Import policy rules / 导入组织规则

In **Policy rules → Import rules**, download the Excel or CSV template. Replace the example with your own rows. Select **Add new rules only** to leave existing rules untouched, or **Update matching rules and add new ones** to update by rule ID. Overwriting updates the whole matching rule; fill in any optional values you want to retain. It does not remove rows that are absent from the file. JSON remains supported by the original importer.

在「组织规则库 → 导入规则」下载 Excel 或 CSV 模板，把示例替换为自己的规则。增量模式只增加新规则；覆盖模式按规则编号更新，表里没有的规则不会被删除。覆盖会按该行完整更新规则，要保留的选填项请一并填入。原 JSON 导入仍可用。

## Columns / 列名

For Excel use the first worksheet, with headers on row 1. Use an unencrypted `.xlsx` workbook and paste formulas as values. For CSV use comma separators and UTF-8 (with or without BOM); GB18030 is also accepted. Limits: 2 MB and 2,000 data rows. Keep identifiers as text, particularly when they have leading zeros.

Excel 读取首个工作表，第一行放列名；请使用未加密的 `.xlsx`，公式先转换为值。CSV 用逗号分隔，推荐 UTF-8（可带 BOM），也支持 GB18030。文件最多 2 MB、2,000 条数据行。保留编号前导零时，请将列设置为文本格式。

| Required column | 中文列名 | Example |
| --- | --- | --- |
| `category_id` | 分类编码 | sample-policy |
| `category_name` | 分类名称 | Sample policy |
| `rule_id` | 规则编号 | sample-01 |
| `name` | 规则名称 | Check signing dates |
| `condition` | 规则原文 | Confirm the dates are consistent. |
| `judge_method` | 判定方式 | Deterministic / Hybrid / LLM；确定性 / 混合 / LLM |
| `severity` | 严重度 | High / Medium / Low；高 / 中 / 低 |

Optional / 选填：`seq` 序号、`remediation` 整改建议、`owner_dept` 归口、`evidence_required` 需证据、`is_spine` 主干规则、`needs_review` 待确认、`enabled` 启用、`version` 版本、`check_params` 判定参数、`standard_position` 立场、`legal_basis_refs` 关联法条、`screening_explanation` 初筛说明。

Use `true`/`false` (or 是/否) for flags. Check parameters and positions accept JSON objects; legal references accept a JSON array. The importer validates the whole file before writing rows. If it reports a row and column, correct the original sheet and upload it again.
