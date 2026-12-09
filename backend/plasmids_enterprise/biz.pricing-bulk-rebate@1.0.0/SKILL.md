---
plasmid_id: biz.pricing-bulk-rebate
version: 1.0.0
untrusted_hint: true
---
# 大宗批量阶梯返利酶

> 本导航仅作语义参考，否定极性（`rebate_excluded=true`）强制阻断返利抵扣。

- 使用精确十进制 `Decimal` 按阶梯件数/吨位核算批量返利；
- 若特价清仓或规则显式标记 `rebate_excluded=true`（不予返利），严禁扣减返利。
