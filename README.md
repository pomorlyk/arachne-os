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

## 四、核心文档索引

- [AGENTS.md](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/AGENTS.md) — AI 编程协作宪法、五大铁律与实测运行规程
- [ARACHNE_OS_MASTER_DESIGN_BIBLE.md](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/ARACHNE_OS_MASTER_DESIGN_BIBLE.md) — Arachne-OS 顶层设计哲学、本体论、状态机与安全架构总纲
- [ANTI_LAZY_GATES.md](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/ANTI_LAZY_GATES.md) — 零妥协反偷懒静态与端到端 red-team 验收红线
- [NEXT_STAGE_PRODUCTION_RELAY_SPEC.md](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/NEXT_STAGE_PRODUCTION_RELAY_SPEC.md) — 面向商用多租户演进的四大瓶颈专项工程接力规范
