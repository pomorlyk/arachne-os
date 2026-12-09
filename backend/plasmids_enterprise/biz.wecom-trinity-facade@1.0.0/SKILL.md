---
plasmid_id: biz.wecom-trinity-facade
version: 1.0.0
untrusted_hint: true
---
# 企微 L1 公私剥离与三态门面分流酶

> 本质粒声明 `views: []`，绝不触碰任何后台高敏业务视图。

- 对入站文本中的大陆手机号（11 位）与身份证号（18 位）执行脱敏掩码；
- 根据会话来源与关键词分流至 `#1 COPILOT`、`#2 GOVERNANCE` 或 `#3 AUDIT`。
