---
plasmid_id: core.blind-corroboration-checker
version: 1.0.0
untrusted_hint: true
---
# 独立血缘与独立阅读人双轴校验酶

- 统计经核验的非同源 `lineage_id` 数量对照 `required_sources`；
- 独立统计去重 `actor_id` 阅读签证人数对照 `required_readers`；
- 二者同时达标才返回 `corroborated = true`。
