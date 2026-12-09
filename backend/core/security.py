"""Shared request authorization. Roles and acting identities come from the session."""
from __future__ import annotations

import json
from typing import Any
from fastapi import HTTPException, Request


def get_authenticated_account(request: Request) -> Any | None:
    account = getattr(request.state, "authenticated_account", None)
    if account is not None:
        return account
    rt = request.app.state.runtime
    header = request.headers.get("authorization")
    if header:
        try:
            account = rt.auth_custody.resolve_bearer_token(header)
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        request.state.authenticated_account = account
        return account
    if not rt.settings.enforce_bearer_auth:
        return getattr(request.state, "demo_claimed_account", None)
    raise HTTPException(status_code=401, detail="未提供有效的 Bearer 登录凭证")


def require_bearer_account(request: Request) -> Any:
    if not request.headers.get("authorization"):
        raise HTTPException(status_code=401, detail="未提供有效的 Bearer 登录凭证")
    return get_authenticated_account(request)


def require_roles(request: Request, *roles: str) -> Any | None:
    account = get_authenticated_account(request)
    if account is not None and account.role_view not in roles:
        raise HTTPException(status_code=403, detail="当前登录账号无权执行此操作")
    return account


def require_self_or_roles(request: Request, user_id: str, *roles: str) -> Any | None:
    account = get_authenticated_account(request)
    if account is not None and user_id != account.user_id and account.role_view not in roles:
        raise HTTPException(status_code=403, detail="禁止访问其他账号的私有数据")
    return account


def authorize_view(account: Any, role_view: str) -> None:
    """Finance is a distinct capability; equal hierarchy rank grants no access."""
    actual = "finance_tool" if account.role_view == "blackbox" else account.role_view
    allowed = {actual, "employee"}
    if actual == "boss":
        allowed.update({"manager", "leader"})
    elif actual == "manager":
        allowed.add("leader")
    if role_view not in allowed:
        raise HTTPException(status_code=403, detail=f"当前登录账号无权访问 {role_view} 视图")


def _is_self_leave_return_request(request: Request, account: Any) -> bool:
    rt = getattr(getattr(request, "app", None), "state", None)
    rt = getattr(rt, "runtime", None) if rt is not None else None
    auth_svc = getattr(rt, "auth_custody", None) if rt is not None else None
    if auth_svc is None:
        return False
    meta = getattr(auth_svc, "account_directory", {}).get(account.user_id, {})
    if not isinstance(meta, dict) or meta.get("_disabled") or meta.get("is_active") is False:
        return False
    leave = meta.get("_leave_delegation")
    if not isinstance(leave, dict) or not leave.get("slot_id"):
        return False
    raw_body = getattr(request, "_body", None)
    if not raw_body:
        return False
    try:
        parsed = json.loads(raw_body)
    except (ValueError, UnicodeDecodeError):
        return False
    if not isinstance(parsed, dict):
        return False
    actor_uid = parsed.get("actor_user_id")
    if isinstance(actor_uid, str) and actor_uid.strip() and actor_uid.strip() != account.user_id:
        return False
    new_uid = str(parsed.get("new_user_id") or "").strip()
    target_sid = str(parsed.get("target_slot_id") or "").strip()
    return new_uid == account.user_id and target_sid == str(leave.get("slot_id") or "").strip()


def authorize_operation(request: Request, demo_mode: bool = False) -> None:
    """Deny management operations before parsing user-controlled payloads."""
    path = request.url.path.rstrip("/")
    if path.startswith("/api/v1/auth/accounts/") and path.endswith("/password"):
        require_roles(request, "manager", "boss")
    elif path.startswith("/api/v1/board/"):
        require_roles(request, "boss")
    elif path.startswith((
        "/api/v1/connectors/", "/api/v1/snapshots/", "/api/v1/simulation/",
        "/api/v1/wargame/", "/api/v1/genesis/", "/api/v1/exploration/",
        "/api/v1/crucible/", "/api/v1/missions/", "/api/v1/pipelines/",
        "/api/v1/swarm/", "/api/v1/llm/",
    )) or path in {"/api/v1/llm/telemetry", "/api/v1/vault/rollback", "/api/v1/memory/crystals", "/api/v1/memory/candidate-balls"}:
        # Allow authenticated GET on exploration map for all roles
        if path == "/api/v1/exploration/map" and request.method == "GET":
            get_authenticated_account(request)  # must be authenticated, any role
        elif path in {"/api/v1/memory/crystals", "/api/v1/memory/candidate-balls"} and request.method == "GET":
            require_roles(request, "leader", "manager", "boss")
        elif demo_mode and path in {
            "/api/v1/missions/execute-dag",
            "/api/v1/genesis/decompose",
            "/api/v1/genesis/autonomous-patrol",
        }:
            get_authenticated_account(request)
        elif demo_mode and path.startswith("/api/v1/swarm/nodes/") and path.endswith("/lifecycle"):
            require_roles(request, "leader", "manager", "boss")
        else:
            require_roles(request, "manager", "boss")
    elif path.startswith("/api/v1/lifecycle/") and path != "/api/v1/lifecycle/catalog":
        if demo_mode:
            require_roles(request, "leader", "manager", "boss")
        else:
            require_roles(request, "manager", "boss")
    elif path.startswith("/api/v1/ingest/") and request.method != "GET":
        require_roles(request, "manager", "boss")
    elif path.startswith("/api/v1/prokaryote/mcp/chemotaxis-probe-mcp/"):
        get_authenticated_account(request)
    elif path.startswith("/api/v1/prokaryote/") and request.method != "GET":
        require_roles(request, "leader", "manager", "boss")
    elif path.startswith("/api/v1/memory/") and request.method != "GET":
        require_roles(request, "leader", "manager", "boss")
    elif path in {"/api/v1/custody/grant", "/api/v1/custody/revoke", "/api/v1/custody/handover"} or (
        path.startswith("/api/v1/custody/requests/") and path.endswith("/decide")
    ):
        if path == "/api/v1/custody/handover" and request.method == "POST":
            account = get_authenticated_account(request)
            if (
                account is not None
                and account.role_view not in ("leader", "manager", "boss")
                and _is_self_leave_return_request(request, account)
            ):
                return
        require_roles(request, "leader", "manager", "boss")
