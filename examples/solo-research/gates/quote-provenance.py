"""Fail if the research brief quotes are missing or not marked."""


def check(ctx):
    artifacts = {a["id"]: a for a in ctx.get("artifacts") or []}
    brief = artifacts.get("research-brief")
    failing = []
    if brief is None:
        failing.append(
            {
                "id": "brief-present",
                "artifact_id": "research-brief",
                "detail": "research-brief artifact is missing",
            }
        )
    else:
        quotes = brief.get("quotes") or []
        if not quotes:
            failing.append(
                {
                    "id": "quotes-present",
                    "artifact_id": "research-brief",
                    "detail": "research-brief must include verbatim quotes",
                }
            )
    status = "fail" if failing else "pass"
    return {
        "status": status,
        "tier": "mechanical",
        "failing_checks": failing,
        "revision_lanes": ["researcher"] if failing else [],
    }
