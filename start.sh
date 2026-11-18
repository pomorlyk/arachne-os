#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="${ARACHNE_VENV_DIR:-/tmp/arachne-venv}"
QUICKSTART_DIR="${ARACHNE_QUICKSTART_DIR:-/tmp/arachne-quickstart}"
BACKEND_PORT="${ARACHNE_BACKEND_PORT:-8000}"
FRONTEND_PORT="${ARACHNE_FRONTEND_PORT:-5173}"

MODE="quickstart"
for arg in "$@"; do
  case "$arg" in
    --prod)
      MODE="prod"
      ;;
    --reset)
      MODE="reset"
      ;;
    --verify)
      MODE="verify"
      ;;
    -h|--help)
      cat <<'EOF'
Arachne-OS 一键启动与验收工具 (AI 开箱即用)

用法:
  ./start.sh           以 /tmp/arachne-quickstart 隔离库启动前后端（默认演示密码 arachne2026）
  ./start.sh --reset   清空 /tmp/arachne-quickstart 演练数据后重新启动
  ./start.sh --prod    挂载仓库持久化库 ./arachne_hot_state.db 与 ./vault_storage 启动
  ./start.sh --verify  运行后端 pytest、Python AST、前端 tsc/test/build 全量门禁校验
EOF
      exit 0
      ;;
    *)
      echo "未知参数: $arg (支持 --prod / --reset / --verify)" >&2
      exit 2
      ;;
  esac
done

ensure_python_env() {
  if [[ ! -x "$VENV_DIR/bin/python" || ! -x "$VENV_DIR/bin/pytest" ]]; then
    echo ">>> 初始化 Python 隔离环境: $VENV_DIR ..."
    python3 -m venv "$VENV_DIR"
    "$VENV_DIR/bin/pip" install --upgrade pip >/dev/null
    "$VENV_DIR/bin/pip" install -r "$ROOT_DIR/backend/requirements.txt"
  fi
}

ensure_frontend_deps() {
  if [[ ! -x "$ROOT_DIR/frontend/node_modules/.bin/vite" || ! -x "$ROOT_DIR/frontend/node_modules/.bin/tsc" ]]; then
    echo ">>> 检查并安装前端依赖 (优先使用本地离线缓存)..."
    (cd "$ROOT_DIR/frontend" && (npm ci --prefer-offline || npm install))
  fi
}

# 将常见厂商环境变量自动映射至统一网关参数（零 .env 写入）
if [[ -z "${LLM_API_KEY:-}" && -z "${DEEPSEEK_API_KEY:-}" && -z "${OPENAI_API_KEY:-}" && -n "${DASHSCOPE_API_KEY:-}" ]]; then
  export LLM_API_KEY="$DASHSCOPE_API_KEY"
  export LLM_BASE_URL="${LLM_BASE_URL:-https://dashscope.aliyuncs.com/compatible-mode/v1}"
  export LLM_MODEL_L2_FAST="${LLM_MODEL_L2_FAST:-qwen-plus}"
  export LLM_MODEL_L3_REASONER="${LLM_MODEL_L3_REASONER:-qwen-max}"
fi

ensure_python_env
ensure_frontend_deps

if [[ "$MODE" == "verify" ]]; then
  echo ">>> [1/4] 运行后端全量自动化测试 (pytest)..."
  (cd "$ROOT_DIR" && "$VENV_DIR/bin/pytest" -q -c "$ROOT_DIR/backend/pytest.ini" -p no:cacheprovider --tb=short "$ROOT_DIR/backend/tests")

  echo ">>> [2/4] 运行全库 Python AST 语法与反偷懒静态检查..."
  "$VENV_DIR/bin/python" -c '
import ast, pathlib, re, sys
root = pathlib.Path("'"$ROOT_DIR"'")
py_files = [p for p in (root / "backend").rglob("*.py") if ".venv" not in p.parts]
for p in py_files:
    ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
sloth_hits = []
pat = re.compile(r"\b(TODO|FIXME)\b|NotImplementedError")
for folder in [root / "backend/core", root / "backend/swarm", root / "backend/surfaces", root / "frontend/src"]:
    for p in folder.rglob("*"):
        if p.is_file() and p.suffix in {".py", ".ts", ".tsx"}:
            txt = p.read_text(encoding="utf-8", errors="ignore")
            if pat.search(txt):
                sloth_hits.append(str(p.relative_to(root)))
if sloth_hits:
    print("发现禁用待办标记:", sloth_hits)
    sys.exit(1)
print(f"AST 校验通过: {len(py_files)} 个 Python 文件 0 错误; 源码 0 处 TODO/FIXME/NotImplementedError。")
'

  echo ">>> [3/4] 运行前端 TypeScript 编译与契约单测..."
  (cd "$ROOT_DIR/frontend" && ./node_modules/.bin/tsc -b --noEmit && npm test)

  echo ">>> [4/4] 运行前端生产包构建..."
  (cd "$ROOT_DIR/frontend" && npm run build)

  echo ">>> 全部门禁验收通过!"
  exit 0
fi

if [[ "$MODE" == "reset" ]]; then
  echo ">>> 重置隔离快捷演练数据区: $QUICKSTART_DIR"
  rm -rf "$QUICKSTART_DIR"
  MODE="quickstart"
fi

if [[ "$MODE" == "quickstart" ]]; then
  mkdir -p "$QUICKSTART_DIR/vault" "$QUICKSTART_DIR/sandbox"
  export SQLITE_DB_URL="sqlite+aiosqlite:///$QUICKSTART_DIR/hot.db"
  export VAULT_STORAGE_DIR="$QUICKSTART_DIR/vault"
  export SANDBOX_WORKSPACE_DIR="$QUICKSTART_DIR/sandbox"
  export ENFORCE_BEARER_AUTH="${ENFORCE_BEARER_AUTH:-true}"
  export BOOTSTRAP_PASSWORD="${BOOTSTRAP_PASSWORD:-arachne2026}"
else
  echo ">>> 以生产持久化目录运行 (零修改 .env)..."
fi

BACKEND_PID=""
FRONTEND_PID=""

cleanup() {
  if [[ -n "$FRONTEND_PID" ]] && kill -0 "$FRONTEND_PID" 2>/dev/null; then
    kill "$FRONTEND_PID" 2>/dev/null || true
  fi
  if [[ -n "$BACKEND_PID" ]] && kill -0 "$BACKEND_PID" 2>/dev/null; then
    kill "$BACKEND_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

echo ">>> 启动 Arachne-OS 后端服务 (127.0.0.1:$BACKEND_PORT)..."
(
  cd "$ROOT_DIR/backend"
  PYTHONUNBUFFERED=1 "$VENV_DIR/bin/uvicorn" main:app --host 127.0.0.1 --port "$BACKEND_PORT"
) &
BACKEND_PID=$!

echo ">>> 等待后端健康自检 (/api/v1/system/health)..."
READY=0
for _ in $(seq 1 40); do
  if "$VENV_DIR/bin/python" -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:$BACKEND_PORT/api/v1/system/health', timeout=1).read()" >/dev/null 2>&1; then
    READY=1
    break
  fi
  if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
    echo "后端进程提前退出，请检查端口 $BACKEND_PORT 是否被占用。" >&2
    exit 1
  fi
  sleep 0.5
done

if [[ "$READY" -ne 1 ]]; then
  echo "等待后端就绪超时 (20s)。" >&2
  exit 1
fi

echo ">>> 启动 Arachne-OS 前端控制台 (http://localhost:$FRONTEND_PORT)..."
(
  cd "$ROOT_DIR/frontend"
  npm run dev -- --port "$FRONTEND_PORT" --host localhost
) &
FRONTEND_PID=$!

cat <<EOF

====================================================================
  Arachne-OS 已就绪 (AI 开箱即用模式: $MODE)
  访问控制台 : http://localhost:$FRONTEND_PORT
  后端接口   : http://127.0.0.1:$BACKEND_PORT/api/v1/system/health
EOF
if [[ "$MODE" == "quickstart" ]]; then
  cat <<EOF
  快捷演示密 : $BOOTSTRAP_PASSWORD (隔离运行区: $QUICKSTART_DIR)
EOF
fi
cat <<'EOF'
  切换真模型 : 管理员登录后点右上角「AI 引擎」，5 预设秒切无须重启
  停止服务   : 按 Ctrl+C 自动安全回收全部前后端子进程
====================================================================

EOF

wait
