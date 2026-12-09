---
plasmid_id: core.lifecycle-health-stimulus
version: 1.0.0
untrusted_hint: true
---
# 周期性只读生命周期健康评估酶

> 替代后台无限主动巡检引擎，仅由只读事件泵定期投递 `PERIODIC_LIFECYCLE_STIMULUS`。

- `pending_tickets <= 0` 时严格禁止触发裂变（`allow_fission = false`）；
- 对长时间零调用且命中漂移标签的旧质粒仅输出只读下线建议 `deprecation_candidates`。
