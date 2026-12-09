SKILL_CONTRACT = {
    "inputs": {
        "attestations": {"aliases": []},
        "required_sources": {"type": "integer", "unit": "count", "semantic": "sources"},
        "required_readers": {"type": "integer", "unit": "count", "semantic": "readers"},
    },
    "outputs": {
        "corroborated": {"type": "boolean", "semantic": "corroboration"},
        "distinct_sources": {"type": "integer", "unit": "count"},
        "distinct_readers": {"type": "integer", "unit": "count"},
    },
}


def execute_skill(payload, context=None):
    atts = payload.get("attestations") or []
    req_src = int(payload.get("required_sources", 1))
    req_rdr = int(payload.get("required_readers", 1))
    sources = set()
    readers = set()
    for att in atts:
        if not att.get("verified", True):
            continue
        lin = str(att.get("lineage_id") or att.get("source_id") or "").strip()
        rdr = str(att.get("actor_id") or "").strip()
        if lin:
            sources.add(lin)
        if rdr:
            readers.add(rdr)
    ok = len(sources) >= req_src and len(readers) >= req_rdr
    return {
        "corroborated": ok,
        "distinct_sources": len(sources),
        "distinct_readers": len(readers),
    }
