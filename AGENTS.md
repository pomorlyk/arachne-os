# AGENTS.md — Arachne-OS 工程宪法与 AI 协作开发规范

## 1. 项目定位与文档架构
**Arachne-OS** 是一套以 **“活体蛛网多智能体协同 + 确定性工程铁笼 + 岗人分离与渐进式师徒反转”** 为内核的企业操作系统。本仓库仅保留 5 份权威文档（严禁再制造碎片进度废稿）：
1. [README.md](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/README.md) — 用户开箱指南与 `./start.sh` 速查手册
2. [AGENTS.md](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/AGENTS.md) — AI Agent 开发规范、环境准绳与不可逾越的工程铁律
3. [ARACHNE_OS_MASTER_DESIGN_BIBLE.md](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/ARACHNE_OS_MASTER_DESIGN_BIBLE.md) — 核心设计哲学、本体论与状态机总纲
4. [ANTI_LAZY_GATES.md](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/ANTI_LAZY_GATES.md) — 反偷懒静态扫描与红队专项测试红线
5. [NEXT_STAGE_PRODUCTION_RELAY_SPEC.md](file:///Users/Apple/Desktop/%E5%85%AC%E5%8F%B8/arachne-os/NEXT_STAGE_PRODUCTION_RELAY_SPEC.md) — 下一阶段商用级四大瓶颈攻关接力规范

---

## 2. 运行、测试与环境硬性准绳（必读，否则必踩坑）

### Python 与 Pytest 环境
- **必须使用 `/tmp/arachne-venv/bin/python` 与 `/tmp/arachne-venv/bin/pytest`**，且在**仓库根目录 `/Users/Apple/Desktop/公司/arachne-os`** 执行测试并显式传入 `backend/tests`（或 `-c backend/pytest.ini`）：
  ```bash
  cd /Users/Apple/Desktop/公司/arachne-os
  /tmp/arachne-venv/bin/pytest -q -p no:cacheprovider --tb=short backend/tests
  ```
- ⚠️ **禁止使用 `backend/.venv`**：由于本目录位于 macOS Desktop iCloud 同步区，`backend/.venv` 曾出现大量 `SF_DATALESS` 虚影文件会导致导入阻塞；请始终使用 `/tmp/arachne-venv`（或直接调用 `./start.sh --verify`）。

### 前端构建与单测环境
```bash
cd /Users/Apple/Desktop/公司/arachne-os/frontend
./node_modules/.bin/tsc -b --noEmit && npm test && npm run build
```
- `frontend/vite.config.ts` 已固定 `cacheDir: "/tmp/arachne-vite-cache"`，请勿移除该配置，避免在 Desktop 目录写大缓存触发 iCloud 锁定。

### 一键启动与验收
- `./start.sh`：自动检查环境并以 `/tmp/arachne-quickstart` 隔离运行全栈（默认密码 `arachne2026`，零侵入生产数据、零 `.env` 写入）。
- `./start.sh --verify`：一键串行跑完后端全量测试、Python AST 校验与前端 `tsc` / `npm test` / `npm run build`。

---

## 3. 仓库核心目录地图
```text
arachne-os/
├── start.sh                        # AI 开箱即用一键启动与全门禁校验脚本
├── .env.example                    # 环境变量参考模板（严禁在仓库内创建真实 .env 泄露密钥）
├── backend/
│   ├── config.py                   # 配置加载（自动识别 LLM_API_KEY / DEEPSEEK_API_KEY / OPENAI_API_KEY）
│   ├── database.py                 # SQLite 写穿持久化与子树恢复引擎
│   ├── main.py                     # FastAPI 网关 + Bearer 防伪造中间件 + ACID 事务包裹
│   ├── core/                       # 铁笼基座（WORM黑匣子、容器、粒子、PBKDF2交接、LLM网关、连接器、隔离仿真、时光机）
│   ├── swarm/                      # 活体群智（矿洞探路、企业创世、蛛网调度、边缘哨所、净室进化擂台、董事会、DAG、蒙特卡洛、红蓝熔炉）
│   ├── surfaces/                   # REST/WebSocket 路由、企微三态网关、AI 运行态配置接口
│   └── tests/                      # 全套 M1–M36 自动化单元、集成与红队测试
└── frontend/
    ├── src/                        # React 18 + TS + Tailwind + React Flow 控制台与开箱 AI 快连弹窗
    └── tests/                      # 契约、权限与 UI 回归单测
```

---

## 4. 不可违越的五大工程铁律（Iron Laws）

1. **零删减与渐进式披露铁律（Zero Feature Castration）**
   - 严禁以“简化系统、解决冲突或过审测试”为由删除、注释或退化现有功能与安全校验。复杂后台操作统一通过“默认折叠空闲控件 + 1 键预设 + 菜单分组”实现开箱简洁体验。
2. **黑匣子只追写与局部倒退隔离铁律（WORM + Subtree Rollback）**
   - `core/blackbox_vault.py` 严禁存在任何 `update* / delete* / remove* / truncate* / overwrite*` 接口；边缘 `LOCAL_ROLLBACK` 仅追加 `ROLLBACK_SEAL` 并重置异常子树，严禁冲毁正常兄弟子树或历史 `boundary_probes` 违规计数。
3. **双层沙箱与受控算子铁律（AST Guard + `python -I` + `setrlimit`）**
   - 自进化生成脚本必须通过 `sandbox_ast_guard`（仅放行纯计算白名单库，封杀 `__` 属性链逃逸与危险内置调用），并在清空宿主密钥的 `python -I` + `setrlimit` 隔离子进程中运行。
4. **物理级 RBAC 脱敏与防自锁防伪造铁律**
   - 严禁靠前端 CSS 隐藏敏感指标；`role_view=employee` 与 `finance_tool` 的字段剥离必须在后端 Pydantic 出口物理执行。
   - 中间件严格以 Bearer Token 认证身份覆盖操作人身份字段；云端 AI 密钥绝不写入 SQLite、`runtime_transaction.json` 或测试响应体。
5. **模型网关防 SSRF 与零密钥开箱可用铁律**
   - 所有热配置的模型网关 URL 必须经 `validate_llm_base_url()` 校对（云端强制 `https://` 且拦截私网/环回/云元数据 IP；`http://` 仅放行显式本地回环推理端口如 Ollama `11434`）。
   - 无云端 API Key 时，本地 L1 脱敏与确定性引擎必须保持 100% 稳定可用，且不得将离线模拟假装成真实云端调用。

---

## 5. 生产库与密钥洁净禁令
- **严禁修改生产态文件**：`/Users/Apple/Desktop/公司/arachne-os/arachne_hot_state.db*`、`vault_storage/`、`sandbox_workspace/skill_*.py`；所有开发测试必须在 `tmp_path` 或 `/tmp/` 隔离目录执行。
- **严禁提交或落盘 `.env`**：若需真实测试 Key，请通过终端环境变量临时注入或在启动后通过顶部 `AI 引擎` 弹窗写入运行内存（仅内存生效，重启自动清空）。
