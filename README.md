# 🕸️ Arachne-OS — 活体蛛网式多智能体企业操作系统

> **定位**：用「确定性工程铁笼」包裹「概率性大模型智能」，以 **岗人分离容器（UnitSlot）× 四类权能小球（CapabilityBall）× 人即黑盒 API（BLACKBOX_HUMAN）× WORM 不可篡改黑匣子**，帮助真实企业渐进式完成从「AI 副驾」到「人机协同 / 师徒反转」的安全演化。

---

## 一、AI 开箱即用：一条命令直接启动

无需手工折腾环境变量、无需提前准备云端 API Key（内置确定性推理与沙箱引擎直接跑通全业务链路）；已有 DeepSeek / OpenAI / 阿里云百炼 / 本地 Ollama 也可在界面右上角 **1 秒热切换接入**。

```bash
cd /Users/Apple/Desktop/公司/arachne-os
./start.sh
```

启动完成后打开浏览器访问 **[http://localhost:5173](http://localhost:5173)**：
- **默认快捷演示密码**：`arachne2026`（仅作用于 `/tmp/arachne-quickstart` 内存隔离环境，**绝不污染仓库生产库，也不会创建 `.env`**）
- 在右侧人员名录点击任意账号卡片（推荐先选管理岗如老板或部门主管，可同时体验初始化新企业与 AI 引擎配置），密码框自动聚焦后输入 `arachne2026` 即可进入工作台。

### 在界面内 10 秒接入真实大模型（无需重启）
1. 以 `manager` 或 `boss` 身份登录后，点击顶部导航栏右侧 **`AI 引擎`** 按钮（或打开 **`更多工具 → AI 引擎即插即用`**）；
2. 一键选择预设模板：**零配置内置引擎（开箱即用）** / **DeepSeek** / **OpenAI** / **阿里云百炼（通义千问）** / **本地 Ollama（免云端 Key）**；
3. 填入你的 API Key（Ollama 无需填），点击 **`测试连接`** 验证延迟与可用性，再点 **`保存并立即生效`** 即可在线热切换（仅驻留安全运行内存，不落盘明文密钥）。

---

## 二、`./start.sh` 常用模式一览

| 命令 | 说明 |
| :--- | :--- |
| `./start.sh` | **默认开箱模式**：自动校验 `/tmp/arachne-venv` 与前端构建工具，使用隔离 `/tmp/arachne-quickstart` 数据区启动前后端（默认密码 `arachne2026`） |
| `./start.sh --reset` | 清空 `/tmp/arachne-quickstart` 沙箱演练库后全新重启 |
| `./start.sh --prod` | 挂载仓库目录持久库（`arachne_hot_state.db` 与 `vault_storage/`），遵循当前环境安全口令配置 |
| `./start.sh --verify` | 不常驻服务，一键运行全量后端 `pytest`、Python AST 校验、前端 `tsc` + `npm test` + `npm run build` 完整门禁 |

> 提示：如果启动前你的终端环境变量已导出 `LLM_API_KEY`、`DEEPSEEK_API_KEY`、`OPENAI_API_KEY` 或 `DASHSCOPE_API_KEY`，`./start.sh` 与后端网关会自动识别并启用云端实时模型（优先级：`LLM_API_KEY` > `DEEPSEEK_API_KEY` > `OPENAI_API_KEY` > `DASHSCOPE_API_KEY`）。

---

## 三、核心特性精要

在聊天框勾选「申请执行」可提交业务动作，并可填写订单号或设备编号。使用已绑定账号的企微文本通道时，首行写 `/execute` 或 `/execute EQ-448`，下一行写申请正文。系统缺少授权、适任执行者或回执时，工单保持待处理。发起人和受派复核人可在「证据待办」查看缺口、补充事项编号或提交可访问的独立来源。登记来源后，原工单仍须满足自身的结案条件。

1. **矿洞火把冷启动 & 企业创世裂变**：输入任意行业简介即可勾勒部门岗壳骨架，支持逐岗点亮SOP/公式/红线或一键构建多部门完整组织。
2. **岗人分离与 A/B 双面画像**：权能永久随岗不随人；员工见 A 面创新积分激励，管理层见 B 面三维可替代度与红线探针，出口经 Pydantic 字节级物理脱敏。
3. **三体企微门面 & 边缘免疫回滚**：私聊 L1 零成本脱敏、高压线强制主管特批、财务/法务 `BLACKBOX_HUMAN` 最小字段隔离与发票正则强校验、边缘哨所 `LOCAL_ROLLBACK` 局部子树倒退不误伤兄弟部门。
4. **净室自进化与平行演练场**：口述规则生成 Python `execute_skill` 算子 → AST 静态白名单 + `python -I` 隔离子进程 + `setrlimit` 内存限额 → 独立复核发布；全天仿真与蒙特卡洛推演在完全克隆隔离目录运行，零污染生产库。

---

## 四、如何判断一次协作实际做了什么

自定义 DAG 根据任务文本匹配发起岗位当前可用的技能，再按技能的输入要求决定能否运行。核算记录包含技能、实际入参及隔离子进程的输出。新增一个节点、引用一条规则或生成一轮讨论都不能证明实际调度过执行者。预设演练可以使用假设数据，业务执行另需绑定执行器、授权及回执。

2026-11-18 的离线对照对同一批 8 个请求分别运行了 11 月 17 日版本、启用证据门禁但关闭补查的版本，以及启用门禁和补查的版本。三组均使用独立临时数据区，云模型调用次数均为零。

| 同一项输入 | 11 月 17 日版本 | 启用证据门禁 | 再启用只读补查 |
| --- | --- | --- | --- |
| 两行订单原文合计 660 元 | 按首行 360 元结案 | 挂起 | 挂起，派出补查 |
| 20 件 × 180 元，原文合计 3,500 元 | 按 3,600 元结案 | 挂起 | 挂起，派出补查 |
| 3 件合计 100 元，单价未给 | 按 99.99 元结案 | 挂起 | 挂起，派出补查 |
| 信息齐全的 7 件 × 38 元 | 记为完成，266 元 | 登记 266 元草稿 | 登记同一草稿，无需补查 |
| 两项改排班申请，其中一项有独立台账 | 两项都记为完成 | 两项都挂起 | 只有已登记的事项匹配到一条独立来源，两项仍待执行 |

金额错误由证据门禁截住。只读核查者找到了独立来源，供有权人员复核。相同错单再发一次仍会挂起。另一次目录单价查询仅得到普通回复，没有得到所查价格。以上是固定回归样本，尚未测量陌生系统上的任务完成率。旧版对照来自提交 `d728576`，当前版本的两组对照可运行 `pytest backend/tests/test_harness_ablation.py` 复核。

## 五、核心文档索引

- [AGENTS.md](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/AGENTS.md) — AI 编程协作宪法、五大铁律与实测运行规程
- [ARACHNE_OS_MASTER_DESIGN_BIBLE.md](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/ARACHNE_OS_MASTER_DESIGN_BIBLE.md) — Arachne-OS 顶层设计哲学、本体论、状态机与安全架构总纲
- [ANTI_LAZY_GATES.md](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/ANTI_LAZY_GATES.md) — 零妥协反偷懒静态与端到端 red-team 验收红线
- [NEXT_STAGE_PRODUCTION_RELAY_SPEC.md](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/NEXT_STAGE_PRODUCTION_RELAY_SPEC.md) — 面向商用多租户演进的四大瓶颈专项工程接力规范
