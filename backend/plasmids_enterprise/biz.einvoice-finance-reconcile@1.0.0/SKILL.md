---
plasmid_id: biz.einvoice-finance-reconcile
version: 1.0.0
untrusted_hint: true
---
# 数电专票三单对账酶

> 本导航仅作语义参考，票号与税额精度校验以宿主与净室算子为准。

- 发票号码必须严格匹配 20 位数电发票或 8 位传统专票全数字格式；
- 使用十进制 `Decimal` 核算不含税额、税额与价税合计，并比对核准金额（允许 0 误差）。
