SKILL_CONTRACT = {
    "inputs": {
        "pending_tickets": {"type": "integer", "unit": "count", "semantic": "pending_tickets"},
        "skills": {"aliases": []},
    },
    "outputs": {
        "allow_fission": {"type": "boolean", "semantic": "fission_gate"},
        "deprecation_candidates": {"aliases": []},
    },
}


def execute_skill(payload, context=None):
    pending = int(payload.get("pending_tickets", 0))
    skills = payload.get("skills") or []
    deprecated = []
    for sk in skills:
        if int(sk.get("idle_days", 0)) >= 30 and int(sk.get("recent_calls", 0)) == 0:
            deprecated.append(str(sk.get("ball_id", "")))
    return {
        "allow_fission": pending > 0,
        "deprecation_candidates": [d for d in deprecated if d],
    }
