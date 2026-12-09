---
plasmid_id: core.inventory-waiver-context
version: 1.0.0
untrusted_hint: true
---
# 库存与客史联动免加急及返利酶（2 参受控只读上下文）

> 严禁直接访问数据库，只读取宿主注入的 `inventory_summary` 与 `ticket_stats` 视图。

- 当目标 SKU 现货 `stock_tons >= 5` 且历史 `return_rate <= 0.05` 时免收加急费；
- 订单金额 `>= 5000` 元且低退货率时按 `2%` 计算阶梯返利。
