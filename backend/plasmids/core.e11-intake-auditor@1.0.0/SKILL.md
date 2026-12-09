---
plasmid_id: core.e11-intake-auditor
version: 1.0.0
untrusted_hint: true
---
# E11 接单核验酶

> 本说明仅供人类或提示词参考（untrusted prompt），执行真值以 `enzyme.py` 与宿主 E11 校验为准。

1. 检查交付物是否明确（`clear`）、输出字段是否越出许可白名单（`permitted_fields`）；
2. 检查行集合完备性（无缺失行、无重复行）及是否存在证据索引；
3. 当声明 `source_total` 时强制要求明细行逐行验算并在 0.01 元容差内闭环。
