---
plasmid_id: core.freight-tiered-calc
version: 1.0.0
untrusted_hint: true
---
# 阶梯运费核算酶

> 本说明仅作提示，不得覆盖否定词极性与算术契约。

- 默认首重按基础运费计费，超重按续重单价叠加；
- 仅当 `waiver_negated` 为布尔 `false` 且订单金额达到 `waiver_threshold` 时免除总运费；
- 面对“满500元不包邮”等显式否定极性规则（`waiver_negated=true`），必须全额收取运费。
