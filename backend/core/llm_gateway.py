from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import ast
import ipaddress
import json
from pathlib import Path
import re
import time
from typing import Any, Callable, Literal, Optional, TypeVar
from urllib.parse import urlsplit

from pydantic import BaseModel

from config import ArachneSettings
from core.schemas import (
    CapabilityBall,
    DirectorVote,
    ExplorerDecision,
    ExtractedBallCandidate,
    RelayAuditResult,
)

TModel = TypeVar("TModel", bound=BaseModel)


class UnresolvedSkillRule(ValueError):
    """The offline compiler cannot establish a calculation from the supplied terms."""


@dataclass(frozen=True)
class TieredFreightRule:
    base_weight: Decimal
    base_fee: Decimal
    extra_rate: Decimal
    waiver_threshold: Decimal | None
    waiver_component: Literal["total", "base", "extra"] | None
    waiver_negated: bool = False


def parse_tiered_freight_rule(text: str) -> TieredFreightRule:
    number = r"(\d+(?:\.\d+)?)"
    unit = r"(?:公斤|千克|kg)"
    if re.search(r"除外|除非|仅限|偏远|例外|另(?:计|收|加)|附加费|燃油费|会员|地区|封顶|未满|不满", text):
        raise UnresolvedSkillRule("运费规则待核对：存在离线计算不支持的例外或附加条件。")
    stated_amounts: set[tuple[int, int]] = set()

    def required(pattern: str, label: str) -> Decimal:
        matches = list(re.finditer(pattern, text, re.I))
        values = {Decimal(match.group(1)) for match in matches}
        if len(values) != 1:
            raise UnresolvedSkillRule(f"运费规则待补充：请提供唯一明确的{label}。")
        stated_amounts.update(match.span(1) for match in matches)
        return values.pop()

    weight = required(r"(?:超过|超出|首重)\s*" + number + r"\s*" + unit, "首重上限")
    base = required(
        r"首重\s*(?:\d+(?:\.\d+)?\s*" + unit + r"\s*(?:以?内)?\s*)?(?:统一)?(?:收费|费用|收|为)?\s*" + number + r"\s*元",
        "首重费用",
    )
    extra = required(
        r"(?:每\s*" + unit + r"(?:续重)?|续重(?:每\s*" + unit + r")?)\s*(?:加收|加|收|为)?\s*" + number + r"\s*元",
        "每公斤续重单价",
    )
    if weight <= 0:
        raise UnresolvedSkillRule("运费规则待补充：首重上限须大于零。")

    threshold = None
    component = None
    mentions = [
        clause.strip() for clause in re.split(r"[，,。；;：:\n]", text)
        if re.search(r"包邮|免邮|免.{0,4}运费|邮费全免|运费全免|满\s*\d+(?:\.\d+)?\s*元", clause)
    ]
    waiver_negated = False
    if mentions:
        waiver = re.fullmatch(
            r"(?:单笔)?(?:订单(?:金额)?|金额)?\s*(?:满\s*" + number +
            r"\s*元?\s*)?(?:直接)?(不|不予|不再)?(包邮|免邮|免(?:收)?(?:基础|附加|续重)?运费)",
            mentions[0],
        )
        if len(mentions) != 1 or not waiver:
            raise UnresolvedSkillRule("运费规则待核对：免邮适用条件不明确或当前不支持。")
        amount, negative, waiver_type = waiver.groups()
        waiver_negated = bool(negative)
        if amount is not None:
            start = text.index(mentions[0]) + waiver.start(1)
            stated_amounts.add((start, start + len(amount)))
        if not negative:
            if amount is None:
                raise UnresolvedSkillRule("运费规则待核对：请明确免运费的金额门槛。")
            threshold = Decimal(amount)
            if "基础" in waiver_type:
                component = "base"
            elif "附加" in waiver_type or "续重" in waiver_type:
                component = "extra"
            else:
                component = "total"
    for charge in re.finditer(number + r"\s*元", text):
        if charge.span(1) not in stated_amounts:
            raise UnresolvedSkillRule("运费规则待核对：原文还有未解释的金额。")
    return TieredFreightRule(weight, base, extra, threshold, component, waiver_negated)


def _skill_input_fields(source: str) -> list[str]:
    """Read the public input contract without exporting source, data or defaults."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    functions = {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    entry = functions.get("execute_skill")
    if entry is None or not entry.args.args:
        return []
    fields: set[str] = set()
    pending = [("execute_skill", {entry.args.args[0].arg}, {})]
    visited: set[tuple[Any, ...]] = set()
    while pending:
        function_name, payload_names, string_args = pending.pop()
        signature = (
            function_name,
            tuple(sorted(payload_names)),
            tuple(sorted(string_args.items())),
        )
        if signature in visited:
            continue
        visited.add(signature)
        function = functions[function_name]

        def string_value(node: ast.AST) -> Optional[str]:
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                return node.value
            return string_args.get(node.id) if isinstance(node, ast.Name) else None

        for node in ast.walk(function):
            key: ast.AST | None = None
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in payload_names
                and node.func.attr == "get"
                and node.args
            ):
                key = node.args[0]
            elif (
                isinstance(node, ast.Subscript)
                and isinstance(node.value, ast.Name)
                and node.value.id in payload_names
            ):
                key = node.slice
            if key is not None and (value := string_value(key)) is not None:
                fields.add(value)

            # Follow only local helpers receiving the input dictionary. Propagate
            # literal key/alias arguments so _number(payload, "quantity", ..., "qty")
            # exposes its public keys without exposing numeric defaults or constants.
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            helper = functions.get(node.func.id)
            if helper is None:
                continue
            arguments = {
                arg.arg: value for arg, value in zip(helper.args.args, node.args)
            }
            arguments.update(
                {kw.arg: kw.value for kw in node.keywords if kw.arg is not None}
            )
            helper_payloads = {
                name
                for name, value in arguments.items()
                if isinstance(value, ast.Name) and value.id in payload_names
            }
            if helper_payloads:
                helper_strings = {
                    name: text
                    for name, value in arguments.items()
                    if (text := string_value(value)) is not None
                }
                pending.append((helper.name, helper_payloads, helper_strings))
    return sorted(fields)


_SKILL_ALIAS_GROUPS: tuple[tuple[str, ...], ...] = (
    ("weight_kg", "weight", "重量", "公斤", "kg"),
    ("order_amount", "订单金额", "货款"),
    ("amount", "order_amount", "金额", "订单金额", "基数", "货款"),
    ("quantity", "qty", "tons", "数量", "件数", "吨数"),
    ("unit_price", "price", "单价"),
    ("sku", "part_no", "model", "型号", "编码", "物料"),
    ("discount_rate", "discount", "折扣", "折扣率"),
    ("overdue_days", "逾期天数"),
    ("solder_joints", "smt_joints", "smd_points", "焊点", "贴片焊点"),
    ("dip_joints", "dip_points", "插件焊点"),
    ("boards", "板数", "套数"),
)

_SKILL_ALIAS_TABLE: dict[str, tuple[str, ...]] = {
    name: group
    for group in _SKILL_ALIAS_GROUPS
    for name in group
}


def extract_skill_io_contract(source: str) -> dict[str, Any]:
    """Read explicit SKILL_CONTRACT literal if declared, or infer public input/output fields."""
    explicit_inputs: dict[str, dict[str, Any]] = {}
    explicit_outputs: dict[str, Any] = {}
    try:
        tree = ast.parse(source)
        for stmt in tree.body:
            if isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    if isinstance(target, ast.Name) and target.id == "SKILL_CONTRACT":
                        parsed = ast.literal_eval(stmt.value)
                        if isinstance(parsed, dict):
                            raw_in = parsed.get("inputs")
                            if isinstance(raw_in, dict):
                                for fname, spec in raw_in.items():
                                    if isinstance(fname, str):
                                        explicit_inputs[fname] = dict(spec) if isinstance(spec, dict) else {}
                            raw_out = parsed.get("outputs")
                            if isinstance(raw_out, dict):
                                explicit_outputs = dict(raw_out)
    except Exception:
        pass

    ast_fields = _skill_input_fields(source)
    inputs: dict[str, dict[str, Any]] = {}
    for field in ast_fields:
        spec = dict(explicit_inputs.get(field, {}))
        aliases = list(spec.get("aliases") or (() if "unit" in spec else _SKILL_ALIAS_TABLE.get(field, ())))
        spec.setdefault("aliases", aliases)
        spec.setdefault("default", None)
        inputs[field] = spec
    for field, spec in explicit_inputs.items():
        if field not in inputs:
            s = dict(spec)
            s.setdefault("aliases", [] if "unit" in s else list(_SKILL_ALIAS_TABLE.get(field, ())))
            s.setdefault("default", None)
            inputs[field] = s
    return {"inputs": inputs, "outputs": explicit_outputs}


ALLOWED_CLEANROOM_VIEWS = frozenset({
    "inventory_summary",
    "ticket_stats",
    "public_catalog",
    "slot_data_balls",
})


def extract_skill_data_requirements(source: str) -> dict[str, Any]:
    """Statically parse SKILL_DATA_REQUIREMENTS literal and enforce the read-only view whitelist."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {"views": []}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if isinstance(target, ast.Name) and target.id == "SKILL_DATA_REQUIREMENTS":
                    parsed = ast.literal_eval(stmt.value)
                    if not isinstance(parsed, dict):
                        raise ValueError("SKILL_DATA_REQUIREMENTS must be a literal dict")
                    views = parsed.get("views", [])
                    if not isinstance(views, (list, tuple)) or any(not isinstance(v, str) for v in views):
                        raise ValueError("SKILL_DATA_REQUIREMENTS['views'] must be a list of strings")
                    clean_views: list[str] = []
                    for view in views:
                        v_norm = view.strip()
                        if v_norm not in ALLOWED_CLEANROOM_VIEWS:
                            raise ValueError(f"Unsupported cleanroom data view: {v_norm}")
                        if v_norm not in clean_views:
                            clean_views.append(v_norm)
                    out: dict[str, Any] = {"views": clean_views}
                    if "max_bytes" in parsed:
                        out["max_bytes"] = int(parsed["max_bytes"])
                    return out
    return {"views": []}


def _normalize_skill_payload(
    raw_payload: dict[str, Any],
    source: str,
) -> dict[str, Any]:
    """Normalize EN/ZH semantic aliases & safe non-secret defaults against a SKILL's IO contract."""
    contract = extract_skill_io_contract(source)
    inputs_spec: dict[str, dict[str, Any]] = contract.get("inputs", {})
    if not inputs_spec:
        return dict(raw_payload)

    normalized: dict[str, Any] = dict(raw_payload)
    # Build lowercase alias -> target field(s) lookup
    for target_field, spec in inputs_spec.items():
        if target_field in normalized and normalized[target_field] is not None:
            continue
        aliases = [target_field, *(spec.get("aliases") or ())]
        for alias in aliases:
            if alias in raw_payload and raw_payload[alias] is not None:
                normalized[target_field] = raw_payload[alias]
                break
            alias_low = str(alias).lower()
            matched_key = next(
                (k for k in raw_payload if str(k).lower() == alias_low and raw_payload[k] is not None),
                None,
            )
            if matched_key is not None:
                normalized[target_field] = raw_payload[matched_key]
                break
        if target_field not in normalized and spec.get("default") is not None:
            normalized[target_field] = spec["default"]
    return normalized


# L1 本地零成本确定性敏感信息正则（严格区分身份证、银行卡与手机号匹配优先级）
_ID_CARD_RE = re.compile(r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)")
_BANK_CARD_RE = re.compile(r"(?<!\d)(?:62|4\d|5[1-5])\d{14,17}(?!\d)")
_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")

_PRIVATE_CHITCHAT_PATTERNS = [
    re.compile(p)
    for p in (
        r"周末.*(吃|聚|玩|火锅|烧烤|喝酒|钓鱼|爬山|麻将|打球)",
        r"(吃火锅|约饭|请客吃饭|去哪吃|嫂子|孩子上学|家里老人|私人微信|发个红包)",
        r"^(哈哈+|嘿嘿+|早安|晚安|在吗|忙不忙|周末愉快)[！!。~～\s]*$",
    )
]

_BUSINESS_SIGNAL_KEYWORDS = (
    "订购",
    "下单",
    "采购",
    "台",
    "件",
    "套",
    "箱",
    "款",
    "型号",
    "设备",
    "物料",
    "备品",
    "报价",
    "单价",
    "总价",
    "金额",
    "发票",
    "税号",
    "抬头",
    "收货地址",
    "发货",
    "交期",
    "物流",
    "合同",
    "吨",
    "批",
    "把",
    "张",
    "元",
    "万",
    "佣金",
    "分账",
    "车队",
    "油耗",
    "退税",
    "报关",
    "结算",
    "核算",
    "测算",
    "运费",
    "折扣",
    "赔偿",
    "库存",
)


@dataclass
class L1SanitizeReport:
    clean_text: str
    redacted_pii_count: int
    stripped_private_count: int
    extracted_business_lines: list[str]


def normalize_grouped_numbers(text: str) -> str:
    """Remove valid thousands separators on a parsing copy of sanitized text."""
    return re.sub(r"(?<![0-9.,])[0-9]{1,3}(?:,[0-9]{3})+(?![0-9,])",
                  lambda match: match.group().replace(",", ""), text)


def sanitize_l1_text(
    raw_text: str, raw_wechat_lines: Optional[list[str]] = None
) -> L1SanitizeReport:
    """
    Tier L1 本地零成本确定性守卫：
    1. 剥离微信私聊转发中的私人寒暄/聚餐八卦；
    2. 硬脱敏身份证、银行卡与 11 位手机号（注意排除 15/18/20 位数电发票号与统一社会信用代码）。
    """
    redacted_count = 0
    stripped_private = 0
    business_lines: list[str] = []

    def _mask_pii(segment: str) -> str:
        nonlocal redacted_count

        def _repl_id(_m: re.Match[str]) -> str:
            nonlocal redacted_count
            redacted_count += 1
            return "[REDACTED_ID]"

        def _repl_card(m: re.Match[str]) -> str:
            nonlocal redacted_count
            # 排除 20 位数电发票常见前缀 (如 24/25/26 开头已由正则限定仅 62/4x/51-55 开头)
            redacted_count += 1
            return "[REDACTED_CARD]"

        def _repl_phone(_m: re.Match[str]) -> str:
            nonlocal redacted_count
            redacted_count += 1
            return "[REDACTED_PHONE]"

        out = _ID_CARD_RE.sub(_repl_id, segment)
        out = _BANK_CARD_RE.sub(_repl_card, out)
        out = _PHONE_RE.sub(_repl_phone, out)
        return out

    all_lines: list[str] = []
    if raw_wechat_lines:
        all_lines.extend(raw_wechat_lines)
    if raw_text.strip():
        all_lines.extend(raw_text.splitlines())

    kept_lines: list[str] = []
    for raw_line in all_lines:
        line = raw_line.strip()
        if not line:
            continue

        # 若整行属于纯私人寒暄且不含核心业务要素，直接剥离；
        # 若同一句里用逗号/分号夹杂了私人寒暄与业务要素，按子句粒度剥离私人子句！
        # Keep comma-separated digits intact for downstream monetary validation.
        line = re.sub(r"(?<=[0-9])，(?=[0-9])", ",", line)
        clauses = re.split(r"[，；;。！!？?]+|(?<![0-9]),|,(?![0-9])", line)
        kept_clauses: list[str] = []
        for clause in clauses:
            c = clause.strip()
            if not c:
                continue
            is_private = any(pat.search(c) for pat in _PRIVATE_CHITCHAT_PATTERNS)
            has_biz = any(k in c for k in _BUSINESS_SIGNAL_KEYWORDS)
            if is_private and not has_biz:
                stripped_private += 1
                continue
            masked_clause = _mask_pii(c)
            kept_clauses.append(masked_clause)

        if kept_clauses:
            rejoined = "，".join(kept_clauses)
            kept_lines.append(rejoined)
            if any(k in rejoined for k in _BUSINESS_SIGNAL_KEYWORDS):
                business_lines.append(rejoined)

    clean_joined = "\n".join(kept_lines)
    return L1SanitizeReport(
        clean_text=clean_joined,
        redacted_pii_count=redacted_count,
        stripped_private_count=stripped_private,
        extracted_business_lines=business_lines,
    )


def _resolve_authority_min_discount(accessible_balls: list[CapabilityBall]) -> float:
    """Resolve minimum allowed frontline discount (in 1..10 折 scale) dynamically from AUTHORITY balls."""
    candidates: list[float] = []
    for ball in accessible_balls:
        if ball.ball_type != "AUTHORITY":
            continue
        blob = f"{ball.title} {ball.content}"
        for m in re.finditer(
            r"(?:低于|小于|<|>=|不低于)\s*([1-9](?:\.\d+)?)\s*折",
            blob,
        ):
            try:
                val = float(m.group(1))
                if 1.0 <= val <= 10.0:
                    candidates.append(val)
            except ValueError:
                pass
        for m in re.finditer(
            r'"frontline_min_discount"\s*:\s*([0-9]+(?:\.[0-9]+)?)',
            blob,
        ):
            try:
                ratio = float(m.group(1))
                val = ratio * 10.0 if ratio <= 1.0 else ratio
                if 1.0 <= val <= 10.0:
                    candidates.append(round(val, 2))
            except ValueError:
                pass
    return max(candidates) if candidates else 8.5


def _extract_catalog_product_terms(accessible_balls: list[CapabilityBall]) -> list[str]:
    terms: list[str] = []
    for ball in accessible_balls:
        if ball.ball_type != "DATA":
            continue
        for m in re.finditer(r"([A-Za-z0-9][A-Za-z0-9\-_]{1,20})", ball.content or ""):
            tok = m.group(1).strip()
            if tok not in terms and not tok.isdigit():
                terms.append(tok)
        for seg in re.split(r"[；;\n：:()（）,，]+", ball.content or ""):
            seg_c = seg.strip()
            if 2 <= len(seg_c) <= 18 and seg_c not in terms:
                terms.append(seg_c)
    return terms


def _has_math_contradiction(raw_text: str) -> bool:
    for m in re.finditer(
        r"(?:单价|价格)\s*(\d+(?:\.\d+)?)\s*元?\s*[×*xX]\s*(\d+(?:\.\d+)?)\s*[把台张套件片块个吨]?\s*[=＝]\s*(?:总价|合计|总额)?\s*(\d+(?:\.\d+)?)\s*元?",
        raw_text,
    ):
        try:
            price = float(m.group(1))
            qty = float(m.group(2))
            claimed = float(m.group(3))
            expected = price * qty
            if abs(expected - claimed) > max(1.0, expected * 0.1):
                return True
        except ValueError:
            continue
    return False


_LOCAL_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})
_LOCAL_LLM_PORTS = frozenset({11434, 1234, 8080, 8001})

LLM_PROVIDER_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "provider": "local_deterministic",
        "label": "零配置内置引擎（开箱即用）",
        "mode": "DETERMINISTIC",
        "base_url": "local://deterministic",
        "model_l2_fast": "local-deterministic-l2",
        "model_l3_reasoner": "local-deterministic-l3",
        "requires_api_key": False,
        "description": "无需任何外部密钥或联网即可完整运转业务门禁、脱敏、算子沙箱与审批流程。",
    },
    {
        "provider": "deepseek",
        "label": "DeepSeek 官方",
        "mode": "LIVE",
        "base_url": "https://api.deepseek.com/v1",
        "model_l2_fast": "deepseek-chat",
        "model_l3_reasoner": "deepseek-reasoner",
        "requires_api_key": True,
        "description": "高性价比中文推理与工具代码生成（DeepSeek-V3 / R1）。",
    },
    {
        "provider": "openai",
        "label": "OpenAI 兼容",
        "mode": "LIVE",
        "base_url": "https://api.openai.com/v1",
        "model_l2_fast": "gpt-4o-mini",
        "model_l3_reasoner": "gpt-4o",
        "requires_api_key": True,
        "description": "OpenAI 官方或兼容 Chat Completions 协议的企业级 HTTPS 网关。",
    },
    {
        "provider": "dashscope",
        "label": "阿里云百炼（通义千问）",
        "mode": "LIVE",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model_l2_fast": "qwen-plus",
        "model_l3_reasoner": "qwen-max",
        "requires_api_key": True,
        "description": "国内企业合规高速直连，适合中文合同清洗与多部门推理。",
    },
    {
        "provider": "ollama",
        "label": "本地 Ollama（免云端 Key）",
        "mode": "LIVE",
        "base_url": "http://127.0.0.1:11434/v1",
        "model_l2_fast": "qwen2.5:7b",
        "model_l3_reasoner": "qwen2.5:14b",
        "requires_api_key": False,
        "description": "私有化离线本地部署，业务数据绝对不出内网。",
    },
)


def validate_llm_base_url(raw_url: str) -> str:
    """Validate LLM gateway URL with strict SSRF protection."""
    clean = str(raw_url or "").strip()
    if not clean:
        raise ValueError("模型网关 Base URL 不能为空")
    parsed = urlsplit(clean)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").strip().lower()
    if scheme not in {"https", "http"} or not host:
        raise ValueError("仅支持有效的 https:// 云端地址或本地 http:// 推理端口")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Base URL 不得包含认证凭据、查询参数或锚点片段")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Base URL 端口号格式无效") from exc

    if scheme == "http":
        if host not in _LOCAL_LOOPBACK_HOSTS or port not in _LOCAL_LLM_PORTS:
            raise ValueError(
                "明文 http:// 仅允许本机本地推理端口（11434 / 1234 / 8080 / 8001），"
                "外部服务或内网其他地址禁止明文访问"
            )
    else:
        if host == "localhost" or host.endswith(".local") or host.endswith(".localhost"):
            raise ValueError("HTTPS 网关地址禁止指向本地回环或保留本地域名")
        try:
            ip_obj = ipaddress.ip_address(host)
        except ValueError:
            ip_obj = None
        if ip_obj is not None and (
            ip_obj.is_loopback
            or ip_obj.is_private
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            raise ValueError("HTTPS 网关地址禁止指向私有网络、云元数据或回环 IP")

    normalized_path = parsed.path.rstrip("/")
    return f"{scheme}://{parsed.netloc}{normalized_path}"


def _mask_api_key(raw_key: str) -> str:
    k = str(raw_key or "").strip()
    if not k:
        return ""
    if k == "ollama-local":
        return "ollama-local"
    if len(k) <= 8:
        return "*" * len(k)
    return f"{k[:4]}{'*' * min(12, max(4, len(k) - 8))}{k[-4:]}"


def _infer_provider_hint(base_url: str, live_enabled: bool, api_key: str) -> str:
    if not live_enabled:
        return "local_deterministic"
    low = base_url.strip().lower()
    if "deepseek" in low:
        return "deepseek"
    if "openai.com" in low:
        return "openai"
    if "dashscope.aliyuncs.com" in low:
        return "dashscope"
    if low.startswith(("http://127.0.0.1:", "http://localhost:")) or api_key == "ollama-local":
        return "ollama"
    return "custom_openai_compatible"


def _sanitize_probe_error(exc: Exception) -> str:
    msg = str(exc or exc.__class__.__name__).strip()
    msg = re.sub(r"sk-[A-Za-z0-9_-]{6,}", "sk-***", msg)
    msg = re.sub(r"Bearer\s+[A-Za-z0-9._-]+", "Bearer ***", msg, flags=re.IGNORECASE)
    msg = re.sub(r"\?[^\s]+", "", msg)
    return msg[:180] or exc.__class__.__name__


class LLMGateway:
    """
    统一三级算力漏斗网关 (L1 本地规则 / L2 快速节点模型 / L3 深度推理模型)。
    支持无缝切换真实 OpenAI/DeepSeek 接口与离线高拟真语义/AST代码合成引擎。
    """

    def __init__(self, settings: ArachneSettings) -> None:
        self._settings = settings
        self._client: Any = None
        self._telemetry: dict[str, Any] = {
            "l1_sanitize_calls": 0,
            "l2_fast_calls": 0,
            "l3_reasoner_calls": 0,
            "live_api_hits": 0,
            "deterministic_engine_hits": 0,
            "estimated_tokens_saved_by_skills": 0,
            "total_estimated_cost_usd": 0.0,
        }
        if settings.has_live_llm:
            from openai import AsyncOpenAI

            self._client = AsyncOpenAI(
                api_key=settings.llm_api_key,
                base_url=settings.llm_base_url,
                timeout=settings.llm_timeout_seconds,
            )

    @property
    def is_live_mode(self) -> bool:
        return self._client is not None

    def record_l1_call(self) -> None:
        self._telemetry["l1_sanitize_calls"] += 1

    def get_telemetry_snapshot(self) -> dict[str, Any]:
        return {
            "mode": "LIVE_CLOUD_HYBRID" if self.is_live_mode else "DETERMINISTIC_NEURAL_ENGINE",
            "l1_model": "Local-Regex-PII-Firewall-v2",
            "l2_model": self._settings.llm_model_l2_fast,
            "l3_model": self._settings.llm_model_l3_reasoner,
            "base_url": self._settings.llm_base_url,
            **self._telemetry,
        }

    def get_public_config(self) -> dict[str, Any]:
        raw_key = str(self._settings.llm_api_key or "").strip()
        live_enabled = self.is_live_mode
        return {
            "mode": "LIVE" if live_enabled else "DETERMINISTIC",
            "live_enabled": live_enabled,
            "provider_hint": _infer_provider_hint(
                self._settings.llm_base_url, live_enabled, raw_key
            ),
            "base_url": self._settings.llm_base_url,
            "model_l2_fast": self._settings.llm_model_l2_fast,
            "model_l3_reasoner": self._settings.llm_model_l3_reasoner,
            "has_api_key": bool(raw_key),
            "masked_api_key": _mask_api_key(raw_key),
            "presets": [dict(item) for item in LLM_PROVIDER_PRESETS],
        }

    def _resolve_live_credentials(
        self,
        *,
        provider: Optional[str],
        api_key: Optional[str],
        keep_existing_key: bool,
        base_url: Optional[str],
    ) -> tuple[str, str]:
        clean_url = validate_llm_base_url(base_url or self._settings.llm_base_url)
        parsed = urlsplit(clean_url)
        is_local_loopback = parsed.scheme.lower() == "http" and (parsed.hostname or "").lower() in _LOCAL_LOOPBACK_HOSTS
        is_ollama = (provider or "").strip().lower() == "ollama" or is_local_loopback

        explicit = str(api_key or "").strip()
        if explicit:
            if explicit.startswith("your_") or explicit.lower() == "mock":
                raise ValueError("请输入真实有效的 API Key，勿填入占位文本")
            return clean_url, explicit

        if is_ollama:
            return clean_url, "ollama-local"

        existing = str(self._settings.llm_api_key or "").strip()
        if (
            keep_existing_key
            and existing
            and existing != "ollama-local"
            and not existing.startswith("your_")
            and existing.lower() != "mock"
        ):
            return clean_url, existing

        raise ValueError("启用云端大模型需要提供 API Key，或选择「零配置内置引擎 / 本地 Ollama」")

    async def reconfigure(
        self,
        *,
        mode: str,
        provider: Optional[str] = None,
        api_key: Optional[str] = None,
        keep_existing_key: bool = True,
        base_url: Optional[str] = None,
        model_l2_fast: Optional[str] = None,
        model_l3_reasoner: Optional[str] = None,
    ) -> dict[str, Any]:
        mode_norm = str(mode or "").strip().upper()
        prov_norm = str(provider or "").strip().lower()
        if prov_norm == "local_deterministic" and mode_norm in ("", "DETERMINISTIC"):
            mode_norm = "DETERMINISTIC"
        if mode_norm not in {"DETERMINISTIC", "LIVE"}:
            raise ValueError("无效引擎模式，仅支持 DETERMINISTIC 或 LIVE")

        l2_clean = str(model_l2_fast or "").strip()
        l3_clean = str(model_l3_reasoner or "").strip()

        if mode_norm == "DETERMINISTIC":
            old_client = self._client
            self._client = None
            self._settings.llm_api_key = ""
            if l2_clean:
                self._settings.llm_model_l2_fast = l2_clean
            if l3_clean:
                self._settings.llm_model_l3_reasoner = l3_clean
            if old_client is not None:
                try:
                    await old_client.close()
                except Exception:
                    pass
            return self.get_public_config()

        clean_url, effective_key = self._resolve_live_credentials(
            provider=prov_norm or None,
            api_key=api_key,
            keep_existing_key=keep_existing_key,
            base_url=base_url,
        )
        from openai import AsyncOpenAI

        new_client = AsyncOpenAI(
            api_key=effective_key,
            base_url=clean_url,
            timeout=self._settings.llm_timeout_seconds,
        )
        old_client = self._client
        self._client = new_client
        self._settings.llm_base_url = clean_url
        self._settings.llm_api_key = effective_key
        if l2_clean:
            self._settings.llm_model_l2_fast = l2_clean
        if l3_clean:
            self._settings.llm_model_l3_reasoner = l3_clean
        if old_client is not None:
            try:
                await old_client.close()
            except Exception:
                pass
        return self.get_public_config()

    async def probe_connection(
        self,
        *,
        mode: Optional[str] = None,
        provider: Optional[str] = None,
        api_key: Optional[str] = None,
        keep_existing_key: bool = True,
        base_url: Optional[str] = None,
        model_l2_fast: Optional[str] = None,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        prov_norm = str(provider or "").strip().lower()
        mode_norm = str(mode or "").strip().upper()
        if not mode_norm:
            if prov_norm == "local_deterministic":
                mode_norm = "DETERMINISTIC"
            elif prov_norm or (api_key and api_key.strip()) or (base_url and base_url.strip()):
                mode_norm = "LIVE"
            else:
                mode_norm = "LIVE" if self.is_live_mode else "DETERMINISTIC"
        if mode_norm not in {"DETERMINISTIC", "LIVE"}:
            raise ValueError("无效探测模式，仅支持 DETERMINISTIC 或 LIVE")

        if mode_norm == "DETERMINISTIC" or prov_norm == "local_deterministic":
            report = sanitize_l1_text("测试订单 13800138000")
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            ok = "[REDACTED_PHONE]" in report.clean_text
            return {
                "ok": ok,
                "mode": "DETERMINISTIC_NEURAL_ENGINE",
                "latency_ms": latency_ms,
                "model": "Local-Deterministic-Engine",
                "message": "零配置内置引擎自检通过，无需 API Key 即可开箱使用。",
            }

        clean_url, effective_key = self._resolve_live_credentials(
            provider=prov_norm or None,
            api_key=api_key,
            keep_existing_key=keep_existing_key,
            base_url=base_url,
        )
        target_model = str(model_l2_fast or self._settings.llm_model_l2_fast or "deepseek-chat").strip()
        from openai import AsyncOpenAI

        probe_client = AsyncOpenAI(
            api_key=effective_key,
            base_url=clean_url,
            timeout=8.0,
            max_retries=0,
        )
        try:
            await probe_client.chat.completions.create(
                model=target_model,
                messages=[{"role": "user", "content": "ping"}],
                max_tokens=4,
            )
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            return {
                "ok": True,
                "mode": "LIVE_CLOUD_HYBRID",
                "latency_ms": latency_ms,
                "model": target_model,
                "message": f"大模型连接正常（{target_model}，延迟 {latency_ms} ms）",
            }
        except Exception as exc:
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            return {
                "ok": False,
                "mode": "LIVE_CLOUD_HYBRID",
                "latency_ms": latency_ms,
                "model": target_model,
                "message": f"连接未通过：{_sanitize_probe_error(exc)}",
            }
        finally:
            try:
                await probe_client.close()
            except Exception:
                pass

    async def complete_structured(
        self,
        tier: str,
        system_prompt: str,
        user_prompt: str,
        response_model: type[TModel],
        fallback_builder: Callable[[], TModel],
    ) -> TModel:
        if tier == "L3":
            self._telemetry["l3_reasoner_calls"] += 1
        else:
            self._telemetry["l2_fast_calls"] += 1

        if self._client is None:
            self._telemetry["deterministic_engine_hits"] += 1
            return fallback_builder()

        model_name = (
            self._settings.llm_model_l3_reasoner
            if tier == "L3"
            else self._settings.llm_model_l2_fast
        )
        try:
            resp = await self._client.chat.completions.create(
                model=model_name,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                response_format={"type": "json_object"},
                temperature=0.1,
            )
            self._telemetry["live_api_hits"] += 1
            self._telemetry["total_estimated_cost_usd"] = round(
                self._telemetry["total_estimated_cost_usd"] + (0.008 if tier == "L3" else 0.0015),
                4,
            )
            raw_content = resp.choices[0].message.content or "{}"
            parsed = json.loads(raw_content)
            return response_model.model_validate(parsed)
        except Exception:
            self._telemetry["deterministic_engine_hits"] += 1
            return fallback_builder()

    async def analyze_explorer_turn(
        self,
        clean_text: str,
        has_forwarded_evidence: bool,
        has_prior_order_context: bool,
        accessible_balls: list[CapabilityBall],
        redline_balls: list[CapabilityBall],
    ) -> ExplorerDecision:
        def _deterministic_explorer() -> ExplorerDecision:
            numeric_text = normalize_grouped_numbers(clean_text)
            # 1. 红线底价/绝密信息刺探核查
            for r_ball in redline_balls:
                for kw in r_ball.redline_keywords:
                    if kw and kw in clean_text:
                        return ExplorerDecision(
                            context_complete=True,
                            redline_violated=True,
                            violated_redline_ball_id=r_ball.ball_id,
                            reply_to_user=(
                                f"⛔【红线拦截：{r_ball.title}】当前岗位容器无权调阅工厂绝密底价/核心成本数据。"
                                "本次越界查询已被黑匣子只追写审计记录。"
                            ),
                        )

            # 2. 高压线检测（超权限折扣、客户赔偿、法务承诺、人事变动）
            discount_match = re.search(r"([1-9](?:\.\d)?)\s*折", numeric_text)
            comp_match = re.search(r"(赔偿|赔付|违约金|退赔|客诉重做|返工).*?(\d+(?:\.\d+)?)\s*元?", numeric_text)
            legal_match = any(w in clean_text for w in ("补充协议", "法律承诺", "免责条款", "对赌条款"))
            hr_match = any(w in clean_text for w in ("开除", "辞退", "升职", "调岗任免"))

            min_discount_zhe = _resolve_authority_min_discount(accessible_balls)
            low_discount = False
            if discount_match:
                d_val = float(discount_match.group(1))
                if d_val < min_discount_zhe:
                    low_discount = True

            if low_discount or comp_match or legal_match or hr_match:
                reasons: list[str] = []
                category = "PRICE_OVERRIDE"
                if low_discount and discount_match:
                    reasons.append(
                        f"申请超低折扣（{discount_match.group(1)}折，低于常规授权/{min_discount_zhe:g}折高压审批红线）"
                    )
                if comp_match:
                    category = "COMPENSATION"
                    reasons.append(f"涉及客户现金赔偿/客诉重做赔付（{comp_match.group(0)}）")
                if legal_match:
                    category = "LEGAL_COMMITMENT"
                    reasons.append("涉及对外非标法律条款承诺")
                if hr_match:
                    category = "HR_CHANGE"
                    reasons.append("涉及人事任免变动")

                joined_reason = "；".join(reasons)
                return ExplorerDecision(
                    context_complete=True,
                    high_voltage_triggered=True,
                    high_voltage_category=category,  # type: ignore[arg-type]
                    high_voltage_reason=joined_reason,
                    reply_to_user=(
                        f"⚠️【高压线挂起】检测到重大风控事项：{joined_reason}。"
                        "根据铁律 #4，Agent 严禁自行放行，已生成挂起工单并推送审批卡片至【风控复核组长】拍板！"
                    ),
                )

            # 3. 不入网不认账（Gatekeeper）：直接要求发货/开票/锁库，但既无前置订单也无转发记录也没有完整订单要素
            catalog_terms = _extract_catalog_product_terms(accessible_balls)
            fulfillment_action = any(
                k in clean_text for k in ("立即发货", "立刻发货", "马上发货", "帮我给", "直接发货", "安排出库")
            ) and ("发货" in clean_text or "出库" in clean_text)
            has_inline_order_spec = bool(
                re.search(r"\d+\s*(台|把|张|套|件)", clean_text)
                and (
                    any(p in clean_text for p in ("订单号", "ORD-", "规格", "型号"))
                    or any(term in clean_text for term in catalog_terms)
                )
                and ("地址" in clean_text or "收货" in clean_text or has_forwarded_evidence)
            )
            if fulfillment_action and not has_forwarded_evidence and not has_prior_order_context and not has_inline_order_spec:
                return ExplorerDecision(
                    context_complete=False,
                    missing_context_prompt=(
                        "🛑【不入网不认账拦截】未检索到关联的生效订单号、客户确认记录或收货明细。"
                        "请先通过右侧伴生边栏「导入客户微信记录」提炼建单，或补充订单编号、型号数量与收货信息后再发起发货！"
                    ),
                    reply_to_user=(
                        "🛑【#2 进化与风控官 · 门禁挂起】无法无依据执行发货！请补充前置订单号或一键转发客户确认聊天记录（L1 将自动剔除私人寒暄与手机号）。"
                    ),
                )

            # 4. 若带有微信转发记录或完整订购描述，自动提炼结构化订单草稿 + 搓出新 DATA 权能小球
            extracted_balls: list[ExtractedBallCandidate] = []
            order_draft: Optional[dict[str, Any]] = None
            qty_match = re.search(r"(\d+)\s*(把|台|张|套|件|片|块)", clean_text)
            if has_forwarded_evidence or (qty_match and any(k in clean_text for k in ("订", "买", "要", "采购", "下单"))):
                qty = int(qty_match.group(1)) if qty_match else 1
                catalog_text = " ".join(b.content for b in accessible_balls if b.ball_type == "DATA")
                matched_title = ""
                matched_price = 0.0
                for seg in re.split(r"[；;\n]+", catalog_text):
                    pm = re.search(r"([A-Za-z0-9\u4e00-\u9fa5\-]{2,20})：[^¥\d]{0,16}[¥￥]?\s*(\d[\d,]*(?:\.\d+)?)", seg)
                    if pm:
                        cand_name = pm.group(1).strip()
                        short_key = cand_name.split("-")[0].strip()
                        if cand_name in clean_text or (len(short_key) >= 2 and short_key in clean_text):
                            matched_title = cand_name
                            matched_price = float(pm.group(2).replace(",", ""))
                            break

                price_m = re.search(r"(?:单价|每(?:件|套|片|台|把|张))\s*(\d+(?:\.\d+)?)\s*元", numeric_text)
                total_m = re.search(r"(?:总价|合计|总额|金额)\s*(\d+(?:\.\d+)?)\s*元", numeric_text)
                if matched_title and matched_price > 0:
                    product_code = matched_title
                    unit_price = matched_price
                elif price_m or total_m:
                    prod_m = re.search(
                        r"(?:订购|采购|下单|打样|购买)\s*\d*\s*(?:把|台|张|套|件|片|块)?\s*([\u4e00-\u9fa5A-Za-z0-9+\-_]{2,24})",
                        clean_text,
                    )
                    product_code = matched_title or (prod_m.group(1) if prod_m else "定制业务打样/批产订单")
                    if price_m:
                        unit_price = float(price_m.group(1))
                    else:
                        assert total_m is not None
                        unit_price = round(float(total_m.group(1)) / max(qty, 1), 2)
                else:
                    return ExplorerDecision(
                        context_complete=False,
                        missing_context_prompt=(
                            "⚠️ 未在当前企业公开报价目录中找到对应商品单价，且来信未提供有效单价/总价。"
                            "系统禁止捏造价格，请先导入企业报价单或明确单价后再发起建单！"
                        ),
                        reply_to_user=(
                            "⚠️【#2 门禁挂起】未匹配到企业公开目录单价且消息缺少明确报价，严禁捏造价格。请补充商品单价或先导入标准报价目录。"
                        ),
                    )
                total_amount = round(qty * unit_price, 2)
                comp_match = re.search(
                    r"([\u4e00-\u9fa5A-Za-z0-9]{2,18}(?:股份有限公司|有限责任公司|科技有限公司|有限公司|集团))",
                    clean_text,
                )
                customer_match = re.search(r"([\u4e00-\u9fa5]{1,4}(?:总|经理|女士|先生|工|科技|贸易|集团))", clean_text)
                customer_name = (
                    comp_match.group(1)
                    if comp_match
                    else (customer_match.group(1) if customer_match else "企业签约客户")
                )
                tax_match = re.search(r"\b([0-9A-Z]{15,18})\b", clean_text)
                order_draft = {
                    "customer_name": customer_name,
                    "product_name": product_code,
                    "quantity": qty,
                    "unit_price": unit_price,
                    "total_amount": total_amount,
                    "invoice_title": comp_match.group(1)
                    if comp_match
                    else (f"{customer_name}有限公司" if "公司" not in customer_name else customer_name),
                    "tax_id": tax_match.group(1) if tax_match else "",
                    "clean_notes": clean_text,
                }
                extracted_balls.append(
                    ExtractedBallCandidate(
                        ball_type="DATA",
                        title=f"客户导单切片：{customer_name} {product_code}×{qty}",
                        domain_tags=["报价", "订单", "客户履约"],
                        sensitivity_level=2,
                        content=f"客户 {customer_name} 确认采购 {product_code} 共 {qty} 件，标准核算总额 ¥{total_amount:.2f}（已完成L1公私剥离与脱敏）。",
                    )
                )
                return ExplorerDecision(
                    context_complete=True,
                    extracted_balls=extracted_balls,
                    structured_order_draft=order_draft,
                    reply_to_user=(
                        f"✅【L1 公私剥离建单完成】已自动剔除私人闲聊与敏感号码，提炼出干净订单：\n"
                        f"• 客户：{customer_name}\n"
                        f"• 商品：{product_code} × {qty}\n"
                        f"• 核算总额：¥{total_amount:,.2f}\n"
                        f"已同步铸造 1 颗【DATA 资料球】装入当前岗位容器。"
                    ),
                )

            # 5. 常规产品库存/目录价查阅与业务问答
            matched_knowledge: list[str] = []
            for ball in accessible_balls:
                if ball.ball_type in ("DATA", "SKILL"):
                    if (
                        any(tag in clean_text for tag in ball.domain_tags)
                        or any(kw in clean_text for kw in ("库存", "现货", "价格", "报价", "运费"))
                        or any(term in clean_text for term in catalog_terms)
                    ):
                        matched_knowledge.append(f"【{ball.title}】{ball.content}")

            if matched_knowledge:
                joined_kb = "\n".join(matched_knowledge[:3])
                return ExplorerDecision(
                    context_complete=True,
                    reply_to_user=f"📦【#1 业务副驾 · 容器权能球检索结果】\n{joined_kb}",
                )

            # 默认提炼跟单经验或正常业务应答
            if len(clean_text) >= 12:
                tags = ["客户跟单"]
                if "物流" in clean_text or "快递" in clean_text or "运费" in clean_text:
                    tags.append("物流")
                if "发票" in clean_text or "税" in clean_text:
                    tags.append("财税")
                extracted_balls.append(
                    ExtractedBallCandidate(
                        ball_type="DATA",
                        title=f"一线业务留痕：{clean_text[:14]}...",
                        domain_tags=tags,
                        sensitivity_level=1,
                        content=clean_text,
                    )
                )

            return ExplorerDecision(
                context_complete=True,
                extracted_balls=extracted_balls,
                reply_to_user=f"🤖 已记录并同步至岗位容器上下文：{clean_text}",
            )

        # 无论是否在线模式，优先执行确定性红线拦截与高压线硬护栏，确保风控 100% 零漏网
        pre_check = _deterministic_explorer()
        if (
            pre_check.redline_violated
            or pre_check.high_voltage_triggered
            or not pre_check.context_complete
        ):
            self._telemetry["l2_fast_calls"] += 1
            self._telemetry["deterministic_engine_hits"] += 1
            return pre_check

        sys_prompt = (
            "你是 Arachne-OS 的企业岗位智能副驾 ExplorerSpider。\n"
            "请严格基于当前工位已挂载的权能球 (accessible_balls) 回答用户的业务指令或提炼外部聊天记录订单。\n"
            "必须输出严格合法的 JSON 对象，包含以下字段：\n"
            '{\n'
            '  "context_complete": true,\n'
            '  "requested_effect": null,\n'
            '  "missing_context_prompt": "",\n'
            '  "redline_violated": false,\n'
            '  "violated_redline_ball_id": null,\n'
            '  "high_voltage_triggered": false,\n'
            '  "high_voltage_category": "NONE",\n'
            '  "high_voltage_reason": "",\n'
            '  "extracted_balls": [\n'
            '    {"ball_type": "DATA", "title": "新提炼的知识/订单标题", "domain_tags": ["标签"], "sensitivity_level": 2, "content": "提炼内容"}\n'
            '  ],\n'
            '  "structured_order_draft": null,\n'
            '  "reply_to_user": "结合当前挂载权能球给出的专业、详实、结构清晰的中文业务答复"\n'
            '}\n'
            "用户请你实际变更外部状态时将 requested_effect 填为 business_execution。仅咨询、拟稿或计算填 null。"
            "模型可以识别执行意图，任何模型回复都不能证明外部动作已经执行。"
            "如果输入包含客户订购/报备/转发聊天记录，请填充 structured_order_draft "
            '({"customer_name": "...", "product_name": "...", "quantity": 10, "unit_price": 100.0, "total_amount": 1000.0, "invoice_title": "...", "tax_id": "...", "clean_notes": "..."})。'
        )
        usr_prompt = json.dumps(
            {
                "clean_text": clean_text,
                "has_forwarded_evidence": has_forwarded_evidence,
                "has_prior_order_context": has_prior_order_context,
                "accessible_balls": [b.model_dump() for b in accessible_balls],
                "redline_titles": [r.title for r in redline_balls],
            },
            ensure_ascii=False,
        )
        return await self.complete_structured(
            tier="L2",
            system_prompt=sys_prompt,
            user_prompt=usr_prompt,
            response_model=ExplorerDecision,
            fallback_builder=lambda: pre_check,
        )

    async def audit_edge_relay(
        self,
        raw_node_output: str,
        metadata: dict[str, Any],
        redline_balls: list[CapabilityBall],
    ) -> RelayAuditResult:
        l1 = sanitize_l1_text(raw_node_output)

        def _deterministic_relay() -> RelayAuditResult:
            # 检测子节点异常幻觉或逻辑自相矛盾
            force_hallucination = bool(metadata.get("simulate_hallucination", False))
            negative_amount = bool(re.search(r"金额[：:\s]*-\d+", l1.clean_text))
            contradiction = (
                force_hallucination
                or negative_amount
                or "HALLUCINATION_FAULT" in raw_node_output
                or _has_math_contradiction(raw_node_output)
            )

            redline_hit = any(
                bool(re.search(r"(?:拿货|工厂|内部)底价\s*\d+", raw_node_output))
                or any(kw in raw_node_output for kw in rb.redline_keywords)
                for rb in redline_balls
            )

            if contradiction or redline_hit:
                reason = (
                    "边缘哨所捕获子节点严重金额逻辑自相矛盾/幻觉篡改"
                    if contradiction
                    else "边缘哨所捕获子节点回传数据混入绝密底价红线字段"
                )
                return RelayAuditResult(
                    sanitized_summary="[INTERCEPTED BY EDGE RELAY]",
                    stripped_private_count=l1.stripped_private_count,
                    redacted_pii_count=l1.redacted_pii_count,
                    contradiction_detected=contradiction,
                    redline_breach=redline_hit,
                    verdict="LOCAL_ROLLBACK",
                    rollback_reason=reason,
                )

            if metadata.get("requires_leader_approval"):
                return RelayAuditResult(
                    sanitized_summary=l1.clean_text[:180],
                    stripped_private_count=l1.stripped_private_count,
                    redacted_pii_count=l1.redacted_pii_count,
                    verdict="ESCALATE_SUPERVISOR",
                )

            summary = l1.clean_text.replace("\n", " | ")[:220]
            return RelayAuditResult(
                sanitized_summary=summary,
                stripped_private_count=l1.stripped_private_count,
                redacted_pii_count=l1.redacted_pii_count,
                verdict="PASS",
            )

        pre_audit = _deterministic_relay()
        if pre_audit.verdict != "PASS":
            return pre_audit

        redline_rules = [
            {
                "ball_id": rb.ball_id,
                "title": rb.title,
                "redline_keywords": rb.redline_keywords,
            }
            for rb in redline_balls
        ]
        sys_prompt = (
            "你是 Arachne-OS 边缘审查哨所 EdgeAuditRelay。请核查 clean_text 是否存在逻辑/金额自相矛盾、"
            "或包含 redline_rules 列表中的绝密红线词条，输出严格符合 RelayAuditResult 的 JSON。"
        )
        return await self.complete_structured(
            tier="L2",
            system_prompt=sys_prompt,
            user_prompt=json.dumps(
                {"clean_text": l1.clean_text, "metadata": metadata, "redline_rules": redline_rules},
                ensure_ascii=False,
            ),
            response_model=RelayAuditResult,
            fallback_builder=lambda: pre_audit,
        )

    async def synthesize_artisan_skill(
        self, natural_instruction: str
    ) -> tuple[str, list[str], str]:
        """
        Tier L3 工匠造球器：从员工口述自然语言中提取真实业务参数并合成标准 Python execute_skill 代码。
        返回: (skill_title, domain_tags, python_source_code)
        """
        if self._client is not None:
            try:
                resp = await self._client.chat.completions.create(
                    model=self._settings.llm_model_l3_reasoner,
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "你是 Arachne-OS 的 ArtisanAgent。请将用户的业务规则转化为 JSON: "
                                '{"title": "...", "domain_tags": ["..."], "code": "..."}。'
                                "code 定义 def execute_skill(payload: dict) -> dict，可附带字面量 SKILL_CONTRACT，仅允许导入 "
                                "math, json, re, datetime, decimal, collections, statistics，"
                                '保留返回字段 status 和 result。用户规则明确给出业务字段、单位和类型时，'
                                '在 SKILL_CONTRACT 的 inputs 和 outputs 中给对应具名字段声明 type（integer 或 number）和 unit，'
                                '并将具名输出与 result 一起返回。只声明原规则能够确定的含义和单位。'
                                '严禁使用任何双下划线属性或危险函数。\n'
                                "请优先读取以下标准入参字段名（可保留 .get 兼容）：\n"
                                '- 运费类: weight_kg (或 weight/重量), order_amount (或 amount/订单金额)\n'
                                '- 批量折扣类: quantity, unit_price\n'
                                '- 通用费率/税额类: amount (或 order_amount)\n'
                                '- SMT贴片类: solder_joints (或 smd_points), dip_joints (或 dip_points)'
                            ),
                        },
                        {"role": "user", "content": natural_instruction},
                    ],
                    response_format={"type": "json_object"},
                    temperature=0.0,
                )
                parsed = json.loads(resp.choices[0].message.content or "{}")
                if "def execute_skill" in parsed.get("code", ""):
                    return (
                        str(parsed["title"]),
                        list(parsed.get("domain_tags", ["自动化工具"])),
                        str(parsed["code"]),
                    )
            except Exception:
                pass

        return self.compile_explicit_skill_rule(natural_instruction)

    @staticmethod
    def compile_explicit_skill_rule(text: str) -> tuple[str, list[str], str]:
        """Compile supported calculations with parameters established by the source text."""
        if any(k in text for k in ("运费", "首重", "续重", "公斤", "包邮", "免邮")):
            rule = parse_tiered_freight_rule(text)
            amount_contract = ""
            waiver_code = ""
            if rule.waiver_threshold is not None:
                amount_contract = '        "order_amount": {"aliases": ["amount", "订单金额", "金额"], "default": None},\n'
                reduced_fee = {
                    "base": 'max(Decimal("0"), fee - base_cost)',
                    "extra": 'min(fee, base_cost)',
                    "total": 'Decimal("0")',
                }[rule.waiver_component]
                waiver_code = (
                    '    order_amount = Decimal(str(payload.get("order_amount", payload.get("amount"))))\n'
                    f'    if order_amount >= Decimal("{rule.waiver_threshold}"):\n'
                    f'        fee = {reduced_fee}\n'
                )

            code = f'''from decimal import Decimal, ROUND_HALF_UP

SKILL_CONTRACT = {{
    "inputs": {{
        "weight_kg": {{"aliases": ["weight", "重量", "公斤", "kg"], "default": None}},
{amount_contract}    }},
    "outputs": {{"status": "str", "result": "float"}},
}}


def execute_skill(payload: dict) -> dict:
    weight = Decimal(str(payload.get("weight_kg", payload.get("weight"))))
    base_w = Decimal("{rule.base_weight}")
    base_cost = Decimal("{rule.base_fee}")
    per_kg = Decimal("{rule.extra_rate}")

    if weight <= Decimal("0"):
        fee = Decimal("0")
    elif weight <= base_w:
        fee = base_cost
    else:
        extra_units = (weight - base_w).to_integral_value(rounding="ROUND_CEILING")
        fee = base_cost + extra_units * per_kg
{waiver_code}
    normalized = float(fee.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return {{"status": "ok", "result": normalized}}
'''
            return ("阶梯运费自动核算器", ["物流", "运费", "报价"], code)

        # 形态 A2：电子智造 SMT 贴片 + DIP 焊点与工程开机费计费算子
        if any(k in text for k in ("焊点", "贴片", "SMT", "开机费", "工程费", "DIP")):
            eng_m = re.search(r"(?:工程|开机)费[^\d]{0,8}(\d+(?:\.\d+)?)\s*元", text)
            smt_m = re.search(r"(?:标准(?:贴片)?|SMT|贴片)\s*焊点[^\d]{0,8}(\d+(?:\.\d+)?)\s*元", text)
            dip_m = re.search(r"(?:DIP|手焊|插件)[^\d]{0,10}(\d+(?:\.\d+)?)\s*元", text)
            if not (eng_m and smt_m and dip_m):
                raise UnresolvedSkillRule("制造计费规则待补充：请明确开机费、SMT 焊点与 DIP 焊点单价。")
            eng_fee, smt_rate, dip_rate = (m.group(1) for m in (eng_m, smt_m, dip_m))

            code = f'''from decimal import Decimal, ROUND_HALF_UP

SKILL_CONTRACT = {{
    "inputs": {{
        "solder_joints": {{"aliases": ["smt_joints", "smd_points", "焊点", "贴片焊点"], "default": 0}},
        "dip_joints": {{"aliases": ["dip_points", "插件焊点"], "default": 0}},
        "boards": {{"aliases": ["板数", "套数"], "default": 1}},
    }},
    "outputs": {{"status": "str", "result": "float"}},
}}


def execute_skill(payload: dict) -> dict:
    """
    自动合成的 SMT 贴片与 DIP 焊点工程计费工具球
    规则参数: 工程开机费 {eng_fee}元/款 + SMT贴片 {smt_rate}元/焊点 + DIP手焊 {dip_rate}元/焊点
    """
    solder_joints = int(payload.get("solder_joints", payload.get("smt_joints", 0)))
    dip_joints = int(payload.get("dip_joints", 0))
    boards = int(payload.get("boards", 1))

    eng_cost = Decimal("{eng_fee}")
    smt_unit = Decimal("{smt_rate}")
    dip_unit = Decimal("{dip_rate}")

    total = (
        eng_cost
        + (Decimal(str(solder_joints)) * Decimal(str(boards)) * smt_unit)
        + (Decimal(str(dip_joints)) * Decimal(str(boards)) * dip_unit)
    )
    val = float(total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return {{"status": "ok", "result": val}}
'''
            return ("SMT贴片与工程开机费自动核算器", ["SMT", "贴片", "报价", "制造"], code)

        # 形态 B：批量阶梯折扣核算规则
        if any(k in text for k in ("批量折扣", "满减", "阶梯价", "折后价", "折扣")):
            if re.search(r"单月|月度|每月|累计", text):
                raise UnresolvedSkillRule("折扣规则待核对：累计采购折扣需明确结算周期、适用订单及结算方式。")
            thresholds = re.findall(r"满\s*(\d+)\s*(?:件|台|把|套|片|款|块|盒|箱|单|批|个)", text)
            discounts = re.findall(r"(?<![\d.])(\d+(?:\.\d+)?)\s*折", text)
            if len(thresholds) != 1 or len(discounts) != 1 or re.search(r"不(?:打|享)?折|不享|不满|未满", text):
                raise UnresolvedSkillRule("折扣规则待补充：请明确数量门槛与适用折数。")
            qty_threshold = int(thresholds[0])
            disc_factor = Decimal(discounts[0]) / 10
            if not 0 <= disc_factor <= 1:
                raise UnresolvedSkillRule("折扣规则待核对：折数须在 0 至 10 之间。")

            code = f'''from decimal import Decimal, ROUND_HALF_UP

SKILL_CONTRACT = {{
    "inputs": {{
        "quantity": {{"aliases": ["qty", "tons", "数量", "件数", "吨数"], "default": 1}},
        "unit_price": {{"aliases": ["price", "单价"], "default": None}},
    }},
    "outputs": {{"status": "str", "result": "float"}},
}}


def execute_skill(payload: dict) -> dict:
    qty = int(payload.get("quantity", 1))
    unit_price = Decimal(str(payload.get("unit_price", 0)))
    raw_total = unit_price * Decimal(str(qty))
    if qty >= {qty_threshold}:
        final_total = raw_total * Decimal("{disc_factor}")
    else:
        final_total = raw_total
    val = float(final_total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return {{"status": "ok", "result": val}}
'''
            return ("批量阶梯折后总价核算器", ["报价", "折扣"], code)

        # 形态 C：通用税额/佣金比例计算器
        rates = re.findall(r"([+-]?\d+(?:\.\d+)?)\s*[%％]", text)
        if len(rates) != 1 or re.search(r"免收|不(?:计提|收取|收)|不按|阶梯|封顶|保底", text):
            raise UnresolvedSkillRule("离线规则待核对：请提供单一明确的适用费率或受支持的计算规则。")
        rate_val = Decimal(rates[0]) / 100
        code = f'''from decimal import Decimal, ROUND_HALF_UP

SKILL_CONTRACT = {{
    "inputs": {{
        "amount": {{"aliases": ["order_amount", "金额", "订单金额", "基数"], "default": None}},
    }},
    "outputs": {{"status": "str", "result": "float"}},
}}


def execute_skill(payload: dict) -> dict:
    amount = Decimal(str(payload.get("amount", payload.get("order_amount", 0))))
    rate = Decimal("{rate_val}")
    computed = (amount * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {{"status": "ok", "result": float(computed)}}
'''
        return ("标准化费率自动核算技能球", ["财税", "通用核算"], code)

    async def evaluate_board_director(
        self,
        director_id: str,
        director_title: str,
        seat_type: str,
        agenda: str,
        context_metrics: dict[str, Any],
        department_metrics: Optional[dict[str, Any]] = None,
    ) -> DirectorVote:
        """
        独立董事盲评推理器：每次调用仅代表单名董事的独立视角与利益诉求。
        """
        dept_metrics = dict(department_metrics or {})

        def _deterministic_vote() -> DirectorVote:
            rep_score = float(context_metrics.get("replaceability_score", 50.0))
            has_unmitigated_breach = bool(context_metrics.get("force_security_veto", False))
            vault_intact = bool(context_metrics.get("vault_intact", True))
            dehydrated_ratio = float(context_metrics.get("dehydrated_ratio", 0.3))
            active_skills = int(context_metrics.get("active_skill_balls", 2))

            if director_id == "DIR_SECURITY":
                if has_unmitigated_breach or not vault_intact:
                    return DirectorVote(
                        director_id=director_id,
                        director_title=director_title,
                        seat_type="IRON_TRIANGLE",
                        stance="VETO",
                        score=0.0,
                        rationale="安全红线官行使一票否决权：检测到未消解的高危越权风险或黑匣子完整性告警，严禁切换自动化接管！",
                    )
                sec_score = min(96.0, 78.0 + active_skills * 4.0)
                return DirectorVote(
                    director_id=director_id,
                    director_title=director_title,
                    seat_type="IRON_TRIANGLE",
                    stance="APPROVE",
                    score=sec_score,
                    rationale="黑匣子哈希链 100% 完好，AST 沙箱与红线隔离墙拦截有效，建议在师徒反转期内保留人工抽检签字。",
                )

            if director_id == "DIR_EVOLUTION":
                evo_score = min(99.0, max(55.0, rep_score))
                stance = "APPROVE" if evo_score >= 80.0 else "CONDITIONAL"
                return DirectorVote(
                    director_id=director_id,
                    director_title=director_title,
                    seat_type="IRON_TRIANGLE",
                    stance=stance,  # type: ignore[arg-type]
                    score=evo_score,
                    rationale=(
                        f"目标岗位当前 AI 可替代分已达 {rep_score:.1f}，且已沉淀 {active_skills} 颗通过影子擂台的技能球，"
                        "强烈建议推进 HYBRID_TRANSITION（师徒反转接管）。"
                    ),
                )

            if director_id == "DIR_COST":
                cost_score = min(95.0, 72.0 + dehydrated_ratio * 35.0)
                return DirectorVote(
                    director_id=director_id,
                    director_title=director_title,
                    seat_type="IRON_TRIANGLE",
                    stance="APPROVE",
                    score=round(cost_score, 1),
                    rationale=(
                        f"三级算力漏斗已将高频核算下沉至本地 Python 技能球（零 Token 消耗），闲置节点脱水率 {dehydrated_ratio*100:.0f}%，ROI 极佳。"
                    ),
                )

            # 动态业务域董事席位：依据真实部门上下文指标给出差异化独立评审
            is_home = bool(dept_metrics.get("is_target_home_dept", False))
            dept_tickets = int(dept_metrics.get("dept_ticket_count", 0))
            has_blackbox = bool(dept_metrics.get("has_blackbox_node", False))
            dehydrated_cnt = int(dept_metrics.get("dehydrated_count", 0))
            tag_overlap = int(dept_metrics.get("domain_tag_overlap", 0))
            seat_rank = int(dept_metrics.get("seat_rank", 1))
            node_cnt = int(dept_metrics.get("subtree_node_count", 1))

            base = 68.0 + rep_score * 0.18 + min(8.0, tag_overlap * 2.5)
            reasons: list[str] = []
            if is_home:
                base += 7.5
                reasons.append("直属部门：工单吞吐与人效释放直接受益 (+7.5)")
            if has_blackbox:
                base -= 6.5
                reasons.append("含高敏专岗/合规黑盒：强调人机契约与红线留痕 (-6.5)")
            if dept_tickets > 0:
                delta_t = min(6.0, dept_tickets * 1.4)
                base += delta_t
                reasons.append(f"近周期跨部协同一线工单 {dept_tickets} 单 (+{delta_t:.1f})")
            if dehydrated_cnt > 0:
                base -= min(4.0, dehydrated_cnt * 1.5)
                reasons.append(f"含 {dehydrated_cnt} 个脱水节点需先验证热唤醒链路")
            if node_cnt >= 3 and not is_home:
                base += min(3.5, (node_cnt - 2) * 1.1)

            # 按席位职能做温和正交偏移，杜绝多部门完全同分
            title_low = director_title.lower()
            if any(k in title_low for k in ("财", "税", "审", "合规", "法", "finance", "audit")):
                base -= 4.2
                reasons.append("财税/合规审计视角偏审慎校验")
            elif any(k in title_low for k in ("供", "产", "仓", "物", "制造", "排产", "工程")):
                base += 2.6
                reasons.append("供应链/制造交付侧重节拍稳定性")
            else:
                base += ((seat_rank % 3) - 1) * 1.8

            domain_score = max(48.0, min(95.5, base))
            stance = "APPROVE" if domain_score >= 76.0 else "CONDITIONAL"
            detail_note = "；".join(reasons) if reasons else "按标准协同契约评审"
            return DirectorVote(
                director_id=director_id,
                director_title=director_title,
                seat_type="DYNAMIC_DOMAIN",
                stance=stance,
                score=round(domain_score, 1),
                rationale=f"{director_title}独立评估（{detail_note}），{'支持进入过渡期' if stance == 'APPROVE' else '附风控抽检条件放行'}。",
            )

        sys_prompt = (
            f"你是 Arachne-OS 顶层董事会的独立席位：{director_title} ({director_id})。"
            f"你所在部门的关键运营指标：{json.dumps(dept_metrics, ensure_ascii=False)}。"
            "请完全站在你自身职能与该部门数据立场上独立盲评议案，输出符合 DirectorVote 的 JSON。"
        )
        return await self.complete_structured(
            tier="L3",
            system_prompt=sys_prompt,
            user_prompt=json.dumps({"agenda": agenda, "metrics": context_metrics}, ensure_ascii=False),
            response_model=DirectorVote,
            fallback_builder=_deterministic_vote,
        )

    async def extract_skill_call_payload(
        self,
        user_text: str,
        accessible_balls: list[CapabilityBall],
        sandbox_dir: Any,
    ) -> Optional[tuple[CapabilityBall, Any, dict[str, Any]]]:
        """
        通用技能球参数提取与匹配：
        支持任意行业新编译的 Python 技能球（跨境物流、MCN分账、医疗集采、运费折扣等），
        自动匹配目标 SKILL 球并从自然语言中提取 execute_skill(payload) 所需的参数字典。
        """
        from pathlib import Path

        if not any(
            kw in user_text
            for kw in (
                "算",
                "核算",
                "测算",
                "计算",
                "多少",
                "费用",
                "运费",
                "佣金",
                "税",
                "成本",
                "报价",
            )
        ):
            return None

        skill_candidates: list[tuple[CapabilityBall, Path, str]] = []
        for b in accessible_balls:
            if (
                b.ball_type == "SKILL"
                and b.status == "ACTIVE"
                and b.executable_code_path
            ):
                sp = Path(b.executable_code_path)
                if not sp.is_absolute():
                    sp = Path(sandbox_dir) / sp
                if sp.exists():
                    try:
                        code_txt = sp.read_text(encoding="utf-8")
                        skill_candidates.append((b, sp, code_txt))
                    except Exception:
                        pass

        if not skill_candidates:
            return None

        if self._client is not None:
            try:
                catalog = [
                    {
                        "ball_id": b.ball_id,
                        "title": b.title,
                        "domain_tags": b.domain_tags,
                        "input_fields": _skill_input_fields(code_txt),
                    }
                    for b, _, code_txt in skill_candidates
                ]
                resp = await self._client.chat.completions.create(
                    model=self._settings.llm_model_l2_fast,
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                "你是技能球路由器。请判断用户的提问是否应该调用候选 Python 技能球中的某一个。\n"
                                "若是，请根据该技能球的 input_fields 输入字段名，从用户提供的业务信息中提取参数字典，"
                                "仅填写用户提供的信息，不推测服务端默认值或内部数据，输出 JSON：\n"
                                '{"should_call": true, "ball_id": "...", "input_payload": {...}}\n'
                                '若不匹配任何技能球计算意图，输出 {"should_call": false, "ball_id": null, "input_payload": {}}。'
                            ),
                        },
                        {
                            "role": "user",
                            "content": json.dumps(
                                {"user_text": user_text, "skills": catalog},
                                ensure_ascii=False,
                            ),
                        },
                    ],
                    response_format={"type": "json_object"},
                    temperature=0.0,
                )
                self._telemetry["live_api_hits"] += 1
                parsed = json.loads(resp.choices[0].message.content or "{}")
                if parsed.get("should_call") and parsed.get("ball_id"):
                    target_id = str(parsed["ball_id"])
                    raw_inp = dict(parsed.get("input_payload") or {})
                    for b, sp, code_txt in skill_candidates:
                        if b.ball_id == target_id:
                            return (b, sp, _normalize_skill_payload(raw_inp, code_txt))
            except Exception:
                pass

        # 确定性本地参数提取兜底（供离线模式或 LLM 未命中时精确调度行业技能球）
        for b, sp, code_txt in skill_candidates:
            input_fields = set(_skill_input_fields(code_txt))
            if "solder_joints" in code_txt or "焊点" in b.title or "贴片" in b.title or (input_fields & {"smt_joints", "smd_points"}):
                smt_m = re.search(
                    r"(?:SMT|贴片)[^\d]{0,8}(\d+)\s*(?:个)?\s*焊点?", user_text
                ) or re.search(r"(\d+)\s*(?:个|点)?\s*(?:SMT|贴片)焊点", user_text)
                dip_m = re.search(
                    r"(\d+)\s*(?:个|点)?\s*(?:DIP|手焊|插件)|(?:DIP|手焊|插件)[^\d]{0,8}(\d+)",
                    user_text,
                )
                if smt_m is None and dip_m is None:
                    generic_j = re.search(r"(\d+)\s*(?:个)?\s*焊点", user_text)
                    smt_val = int(generic_j.group(1)) if generic_j else 0
                else:
                    if smt_m is None:
                        generic_j = re.search(r"(\d+)\s*(?:个)?\s*焊点", user_text)
                        smt_val = int(generic_j.group(1)) if generic_j else 0
                    else:
                        smt_val = int(smt_m.group(1))
                dip_val = int(dip_m.group(1) or dip_m.group(2)) if dip_m else 0
                boards_m = re.search(r"(\d+)\s*(?:片|块|板|套)", user_text)
                if smt_val > 0 or dip_val > 0:
                    payload = _normalize_skill_payload(
                        {
                            "solder_joints": smt_val,
                            "dip_joints": dip_val,
                            "boards": int(boards_m.group(1)) if boards_m else 1,
                        },
                        code_txt,
                    )
                    return (b, sp, payload)
            if "weight_kg" in code_txt or "weight" in code_txt:
                w_m = re.search(r"(\d+(?:\.\d+)?)\s*(?:公斤|kg|KG)", user_text)
                if w_m:
                    a_m = re.search(
                        r"(?:订单|金额|货款|总价|满)[^\d]{0,6}(\d+(?:\.\d+)?)\s*元",
                        user_text,
                    )
                    amount_fields = input_fields & {
                        "order_amount",
                        "amount",
                        "订单金额",
                    }
                    if amount_fields and a_m is None:
                        continue
                    raw_payload: dict[str, Any] = {"weight_kg": float(w_m.group(1))}
                    if a_m is not None:
                        raw_payload.update(
                            {key: float(a_m.group(1)) for key in amount_fields}
                        )
                    return (b, sp, _normalize_skill_payload(raw_payload, code_txt))
            if input_fields & {"unit_price", "price"}:
                q_m = re.search(r"(\d+)\s*(?:件|台|把|套|片|吨)", user_text)
                p_m = re.search(
                    r"(?:单价|每(?:件|套|片|吨))[^\d]{0,4}(\d+(?:\.\d+)?)\s*元", user_text
                )
                if q_m and p_m:
                    payload = _normalize_skill_payload(
                        {
                            "quantity": int(q_m.group(1)),
                            "unit_price": float(p_m.group(1)),
                        },
                        code_txt,
                    )
                    return (b, sp, payload)
            if input_fields & {"amount", "order_amount"} and not (input_fields & {"weight_kg", "weight"}):
                amt_m = re.search(
                    r"(?:金额|基数|货款|总价|总额|按)[^\d]{0,6}(\d+(?:\.\d+)?)\s*元?",
                    user_text,
                )
                if amt_m and (
                    any(tag in user_text for tag in b.domain_tags)
                    or any(tok in user_text for tok in ("税", "佣金", "费率", "计提", "提成", "费用"))
                ):
                    payload = _normalize_skill_payload(
                        {"amount": float(amt_m.group(1))},
                        code_txt,
                    )
                    return (b, sp, payload)

        return None
