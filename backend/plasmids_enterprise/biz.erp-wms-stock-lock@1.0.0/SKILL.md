---
plasmid_id: biz.erp-wms-stock-lock
version: 1.0.0
untrusted_hint: true
---
# ERP / WMS 库存水位锁库决策酶

> 本导航仅作提示，实际锁库指令出站须叠加 `E11_EXEC_CLEARANCE` 与 `landing_fence_ver` 栅栏。

- 通过只读受控上下文 `inventory_summary` 查询目标 SKU 当前可用库存；
- 扣减安全缓冲水位后若现货充足，组装 `LOCK_IMMEDIATE` 锁库载荷；不足则返回精确缺口 `shortage_qty` 与 `REPLENISH_HOLD`。
