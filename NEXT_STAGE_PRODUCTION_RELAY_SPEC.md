# 🕸️ Arachne-OS 下一阶段商用生产级演进接力规范（四大瓶颈攻关总书）

> **文档定位**：本接力书面向后续全新 AI 开发会话与工程团队，聚焦 **Arachne-OS** 从“高完整度企业多智能体底座（单机强一致 + 全功能原型）”迈向 **“多企业 7×24 并发商用 SaaS”** 期间必须攻克的**四大结构性瓶颈**。  
> **配套权威基线**：架构灵魂与状态机不变量详见 [ARACHNE_OS_MASTER_DESIGN_BIBLE.md](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/ARACHNE_OS_MASTER_DESIGN_BIBLE.md)，工程铁律详见 [AGENTS.md](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/AGENTS.md) 与 [ANTI_LAZY_GATES.md](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/ANTI_LAZY_GATES.md)。

---

## 一、开场即用：给新 AI 会话的复制启动指令（Copy-Paste Kickoff Prompt）

在新对话中直接复制以下内容即可无缝接棒：

```text
请先完整阅读以下三个核心文件：
1. /Users/Apple/Desktop/公司/arachne-os/AGENTS.md
2. /Users/Apple/Desktop/公司/arachne-os/NEXT_STAGE_PRODUCTION_RELAY_SPEC.md
3. /Users/Apple/Desktop/公司/arachne-os/ARACHNE_OS_MASTER_DESIGN_BIBLE.md

严格遵守以下不可违背规则开展 Phase 1 -> Phase 3 演进改造：
- Python 环境：统一在仓库根目录 /Users/Apple/Desktop/公司/arachne-os 使用 /tmp/arachne-venv/bin/python 与 /tmp/arachne-venv/bin/pytest backend/tests（禁止使用含 iCloud dataless 占位符的 backend/.venv）。
- 一键启动与验收脚本：./start.sh --verify。
- 零删减铁律：严禁通过删除、注释或隐藏现有功能与入口来凑通过；一切 UI 简化必须通过默认折叠与渐进式披露实现。
- 环境洁净铁律：严禁在仓库目录新建 .env，严禁修改生产库 arachne_hot_state.db* 与 vault_storage/（测试统一使用 tmp_path 或 /tmp 隔离目录）。
- 严格遵守第四章列出的全部“受保护测试契约”，每完成一个阶段立即跑通后端全量 pytest 与前端 tsc/test/build。
```

---

## 二、当前工程基线概览

| 维度 | 基线状态（接力起点） |
| :--- | :--- |
| **代码规模** | 后端 `backend/`（`core/`、`swarm/`、`surfaces/` 等）+ 前端 `frontend/src/` + M1–M36 全栈测试套件 |
| **开箱即用能力** | 根部已配备 `./start.sh` 一键启动器（默认隔离 `/tmp/arachne-quickstart` 免配 `.env`）、环境变量多 Key 自动识别、以及管理端顶栏 `AI 引擎` 零重启热切换与连通性自检 |
| **安全与审计不变量** | PBKDF2-SHA256 密文口令、Bearer 防伪造中间件、SQLite ACID `RuntimeTransactions`、`python -I` + AST + `setrlimit` 净室沙箱、WORM SHA-256 `ledger.jsonl` |

---

## 三、四大商用生产级瓶颈精确攻关蓝图

### 瓶颈 1 [P0]：增量脏域事务日志与多租户分区存储引擎（消除全量 `capture_state` 写放大与单写者锁上限）

- **当前架构瓶颈诊断**：
  1. `RuntimeTransactions.scope()`（[runtime_transactions.py](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/backend/core/runtime_transactions.py)）对绝大多数高频写操作（普通聊天、单张工单推进、黑盒提交、审批单裁决）在入锁后无差别执行全聚合 `capture_state()`，序列化全部 `UnitSlot`、`DualEmployeeProfile`、`CapabilityBall` 及扫描读取所有 `sandbox_workspace/*.py`，并以 `0o600` 整份 `fsync` 落盘 `runtime_transaction.json`。
  2. `HotStateStore.persist_workspace_state()`（[database.py](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/backend/database.py)）通过 `_sync_orm_table()` 对 6 张核心表执行「全表对比 + 重写」，同时叠加 `RuntimeWriterLease` 全局单文件排他锁。一旦单工作区累积到上万工单与上千粒子，写入 P95 延迟会线性飙升且无法多 Worker 横向扩展。
- **改造目标与涉及文件**：
  - [runtime_transactions.py](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/backend/core/runtime_transactions.py)
  - [database.py](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/backend/database.py)
  - [runtime_state.py](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/backend/core/runtime_state.py)
  - [api_routes.py](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/backend/surfaces/api_routes.py)
- **精确工程设计**：
  1. **引入作用域分级 `DirtyDomainTracker`**：
     - 将写事务划分为 **`INCREMENTAL`（增量局部域）** 与 **`FULL_EPOCH`（全量纪元域）** 两档：
       - 仅 `empty-shell`、`genesis/deploy`、`snapshots/restore`、`vault/rollback(GLOBAL)` 等全局颠覆操作触发 `FULL_EPOCH` 全量捕获；
       - 常规工单聊天、黑盒卡提交、借球审批、单节点点亮、候选技能发布全部声明为 `INCREMENTAL`，仅追踪脏域集合（如 `dirty_domains: {"tickets", "profiles"}` + 具体主键 ID）并记录细粒度 Undo Log（旧行快照而非整库导出）。
     - 提交时按脏键执行轻量增量 `UPSERT`（复用并扩展 `HotStateStore` 已有的 `upsert_ticket`、`upsert_unit_slot`、`upsert_employee_profile`、`upsert_capability_ball` 等单行方法），异常或 `HTTP >= 400` 回滚时按反向 Undo Log 恢复内存对象与单行 SQLite。
  2. **定义统一存储后端抽象 `StateStoreBackend`**：
     - 保留 `SQLiteStateStore` 作为零配置默认本地方言，继续100% 兼容离线单机与 `./start.sh` 开箱即用；
     - 新增 `PostgresPartitionedStateStore`（通过连接串前缀 `postgresql+asyncpg://` 自动切换）：所有核心表增加 `workspace_id` 列与索引，采用按 `workspace_id` 行级锁（`SELECT ... FOR UPDATE`）替代进程级单文件 `RuntimeWriterLease`，支持多 Uvicorn Worker 无锁阻塞跨企业并行处理。
  3. **崩溃恢复兼容**：启动 `RuntimeTransactions.recover()` 同时识别 `format="incremental_undo_v1"` 与旧版全量 `runtime_transaction.json`。
- **量化验收指标**：
  - 在 10,000 张历史 `WorkTicket` + 1,000 颗 `CapabilityBall` 压测夹具下，单笔高频写入 `POST /api/v1/chat/message` 的持久层开销 P95 `< 25 ms`；
  - 既有崩溃回滚与全局回滚回归测试（`test_m21_*`、`test_m25_*`）100% 全绿通过。

---

### 瓶颈 2 [P1]：前端巨石组件模块化拆分、按需分包（主包 `< 280 kB`）与渐进式管理首页

- **当前架构瓶颈诊断**：
  1. 前端 6 大重型组件与入口单文件体积过大（`AutonomousCommandStudioModal.tsx` ~105 KB、`SwarmWarRoomModal.tsx` ~81 KB、`ExecutiveControlDeck.tsx` ~63 KB、`SpiderTopologyFlow.tsx` ~58 KB、`EnterpriseIngestSnapshotModal.tsx` ~56 KB、`CapabilityCenterView.tsx` ~50 KB、`RedBlueCrucibleModal.tsx` ~48 KB），主产构建包 `dist/assets/index-*.js` 达 ~743 kB，超出 Vite 默认 500 kB 警戒线。
  2. 虽已通过折叠空闲时间轴改善了首屏清爽度，但管理端首次进入依然缺少“3 项核心决策 KPI 首屏直达”（非技术型企业主仍容易被大量高阶引擎选项卡淹没）。
- **改造目标与涉及文件**：
  - [vite.config.ts](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/frontend/vite.config.ts)
  - [App.tsx](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/frontend/src/App.tsx)、[ClusterOperationsBar.tsx](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/frontend/src/components/ClusterOperationsBar.tsx)
  - 上述 7 个大型组件，以及新建子目录 `frontend/src/components/{studios,deck,canvas}/`
- **精确工程设计**：
  1. **安全拆分并严格兼容现有 Node SSR 单测（关键护栏）**：
     - 将巨型文件拆入 `studios/`、`deck/`、`canvas/` 独立子视图模块；
     - **严禁破坏 `frontend/tests/*.test.mjs` 的静态导出与文本源码契约**：父组件入口文件（如 `AutonomousCommandStudioModal.tsx`）保留对外导出符号，并在运行态弹窗打开时通过 `React.lazy` + `Suspense` 动态加载重型子面板（ReactFlow、DAG、Crucible 等），同时确保现有静态 SSR 测试脚本 `esbuild` 入口可零报错同步打包或同步按规升级对照断言（仅扩充不削弱）。
  2. **Vite 手动分包策略（Code Splitting）**：
     - 在 `frontend/vite.config.ts` 中保留 `cacheDir: "/tmp/arachne-vite-cache"`，新增 `build.rollupOptions.output.manualChunks`，将 `@xyflow/react`、`lucide-react`、`react`/`react-dom` 及重型弹窗模块拆分为独立异步 Chunk，**强制主入口 JS Bundle 体积 `< 280 kB`**，消除 Vite 500 kB chunk warning。
  3. **经营后台「三件事总览卡」+「简洁/专家」视图切换**：
     - 管理员登录首页与经营后台顶部固定展示三张高频人类业务卡：`1. 今日待您拍板（高压线审批/董事会决议/离职交接）`、`2. AI 提效账本（累计节省工时与已启用技能球）`、`3. 风险拦截至账（红线拦截次数与账本完整性）`；高级兵棋、红蓝穿刺、时间轴演练保留全功能挂载在“专家工具抽屉”内，**零删减任何原有功能**。
- **量化验收指标**：
  - `npm run build` 零 >500 kB 体积警告，入口主 JS `< 280 kB`；
  - `./node_modules/.bin/tsc -b --noEmit` 0 错，`npm test` 全部既有 + 新增前端测试 100% 通过。

---

### 瓶颈 3 [P1]：净室沙箱「受控只读业务快照上下文 SDK」（突破纯无状态算子表达力限制）

- **当前架构瓶颈诊断**：
  - `sandbox_ast_guard`（[evolution_arena.py](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/backend/swarm/evolution_arena.py)）当前只放行 7 个纯数学/基础标准库，执行入口签名大多为无状态单参 `execute_skill(payload: dict)`。面对“结合客户过去半年退货率、仓库可用现货库存与信用额度再决定是否免加急费/折扣门槛”等真实跨表业务规则时，算子缺乏只读上下文注入通道，只能退回 LLM 文本推测。
- **改造目标与涉及文件**：
  - [evolution_arena.py](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/backend/swarm/evolution_arena.py)
  - [llm_gateway.py](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/backend/core/llm_gateway.py)
  - [particles.py](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/backend/core/particles.py)
  - [spider_network.py](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/backend/swarm/spider_network.py)
- **精确工程设计**：
  1. **绝不打破 `python -I` 空气隔离与 OS 资源限制**：
     - 沙箱子进程内依然严禁连接 SQLite、严禁文件读写、严禁 `import os / sqlite3 / urllib`；所有业务状态由**宿主机安全投影层**在进入子进程前预先裁切打包。
  2. **声明式权限需求 + RBAC 物理脱敏快照注入（`execute_skill(payload, context=None)`）**：
     - 支持技能源码在模块顶层静态声明字面量：`SKILL_DATA_REQUIREMENTS = {"views": ["inventory_summary", "ticket_stats"]}`（仅允许白名单只读聚合视图，**物理剔除全部 `REDLINE` 球与当前 `unit_slot` 无权访问的 `DATA` 球**，且整包字节上限强制 `<= 64 KB`）；
     - 宿主机在调用 `run_skill_in_isolated_subprocess()` 时，通过 JSON stdin 将 `{"payload": ..., "context": frozen_snapshot}` 传入净室子进程；
     - Runner 检测顶层 `execute_skill` 形参个数，**100% 向后兼容旧式单参 `execute_skill(payload)` 与新式双参 `execute_skill(payload, context=None)`**；
     - `ArtisanAgent` 代码合成器新增对「库存联动/客户历史联动」类口述规范生成双参确定性脚本模板的能力，并扩展 `_skill_input_fields()` 与 `NormalizedResultComparator`（支持带上下文夹具的黄金测试回放）。
- **量化验收指标**：
  - 新增红队渗透测试证实：即使脚本故意声明越权或试图读取 `REDLINE` 底价、`context` 被构造为读取非本岗受限表，宿主机投影也 100% 拒绝注入且无法通过 AST/魔术属性越狱；
  - 跑通至少 1 条“读只读库存快照 + 历史客户统计 → 动态免除加急费/判定阶梯返利”真实端到端测试。

---

### 瓶颈 4 [P2]：商业生态最后一公里协议插件包（企微 AES 回调 + 数电专票服务商 + ERP/WMS 适配器与死信重放台）

- **当前架构瓶颈诊断**：
  - 当前 [external_connectors.py](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/backend/core/external_connectors.py) 已打通通用 `HttpWebhookConnector`（含 `X-Arachne-Signature` HMAC、幂等键与指数退避重试）及 [connector_routes.py](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/backend/surfaces/connector_routes.py) 入站鉴权回调骨架，但真实商业落地仍缺开箱可配的标准厂商协议适配（企业微信官方 XML/JSON AES-256-CBC 加密验签回调、诺诺/百望数电专票开票、金蝶/旺店通 ERP 锁库回执）以及派发彻底失败后的死信队列表（DLQ）与人工重放界面。
- **改造目标与涉及文件**：
  - 新建插件目录 `backend/connectors_pack/`：`__init__.py`、`protocol.py`、`wecom_aes_callback.py`、`einvoice_nuonuo_baiwang.py`、`erp_kingdee_wdt.py`
  - 升级 [external_connectors.py](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/backend/core/external_connectors.py)、[connector_routes.py](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/backend/surfaces/connector_routes.py)、[human_tool.py](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/backend/core/human_tool.py)
  - 升级 [ConnectorsPanel.tsx](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/frontend/src/components/ConnectorsPanel.tsx)
- **精确工程设计**：
  1. **标准化插件注册接口 `ExternalAdapterPlugin`**：定义 `adapter_id`、`display_name`、`required_credentials`、`build_outbound_payload()`、`verify_and_parse_inbound()`。
  2. **三大厂商协议开箱实现**（全链路可无外部真账号下用标准测试向量完整自测）：
     - `wecom_aes_callback.py`：实现企微官方 `msg_signature = SHA1(sort(token, timestamp, nonce, encrypt))` 校验与 PKCS#7 / AES-256-CBC 加解密（纯标准加密原语 `cryptography` 或隔离封装），并完成 URL 验证（`echostr`）与交互审批动作回填 `HumanToolCard` 的映射；
     - `einvoice_nuonuo_baiwang.py`：实现最小脱敏开票请求出站组装与数电专票回调解析，回填后强制穿透 `OutputValidator`（20 位全数字正则 + 高精度 `Decimal` 金额一致校验）；
     - `erp_kingdee_wdt.py`：实现库存锁库/出库回执与单据状态标准化映射。
  3. **持久死信队列（Dead-Letter Queue）与重放接口**：
     - 当 `HttpWebhookConnector` 或适配器经最大重试次数仍失败时，写入可审计死信记录（报错正文同样严格脱敏清理 URL Token），并在 `ConnectorsPanel.tsx` 展示失败计数与管理员一键「安全重放 (`POST /api/v1/connectors/dispatches/{dispatch_id}/replay`)」按钮。
- **量化验收指标**：
  - 使用官方公开测试向量验证企微 `msg_signature` + AES 加解密、篡改包拒绝（`401/403`）、数电 20 位非法票号回调拒绝及合法回调收口、死信重放全流程 100% 自动化测试通过。

---

## 四、不可触碰的既有保护红线与推荐实施排期

### 4.1 已验证受测试锁定的契约与防退化清单（修改代码前必读）
1. **配置与遥测契约**：
   - `ArachneSettings` 类默认字段值（`enforce_bearer_auth=True`、`bootstrap_password=""`、`llm_api_key=""`）不得改动；
   - `LLMGateway.get_telemetry_snapshot()` 的字段集合不得随意增删改名（`test_m6` 强断言快照等价），配置元数据统一走 `get_public_config()`；
   - `SimulationWorkspace` 克隆隔离实例必须继续强制抹除 `llm_api_key=""`（`test_m23` 强断言）。
2. **安全与鉴权边界**：
   - `/api/v1/llm/config` 与 `/api/v1/llm/probe` 必须维持 `manager | boss` 权限拦截与 SSRF URL 白名单校对，且严禁把云端 API Key 写入 SQLite、快照、`runtime_transaction.json` 或 WORM 账本；
   - 所有 UI 新增卡片严禁重新引入被禁止的历史家具厂硬编码词（见 `frontend/tests/frontend_auth_and_workspace.test.mjs`），且 `LoginGateView.tsx` 需继续保留 `acc.has_password === false` 与 `经营后台 → 岗位概览` 等测试核押逻辑。
3. **不丢数据、不破坏历史单测**：新增任何模块均需保持 M1–M36 全量后端/前端用例继续 100% 通过。

### 4.2 推荐分阶段推进路线图
1. **Phase 1（性能地基 · P0）**：优先完成 **瓶颈 1（增量脏域事务 + SQLite/PG 双后端存储抽象）** → 压测 10k 工单写入延迟并跑通 M21/M25 回归；
2. **Phase 2（交互与表达力 · P1）**：并行攻克 **瓶颈 2（前端拆分分包 `< 280 kB` + 经营首页三张决策卡）** 与 **瓶颈 3（沙箱只读业务快照上下文 SDK）** → 验证 `tsc` / `npm test` / `npm run build` / 红队逃逸；
3. **Phase 3（商用落地 · P2）**：交付 **瓶颈 4（`connectors_pack` 三大协议适配器 + 死信重放台）** → 运行 `./start.sh --verify` 验收全栈零失败零跳过收官。
