"""Require both edited articles before publish."""


def check(ctx):
    artifacts = {a["id"]: a for a in ctx.get("artifacts") or []}
    failing = []
    for artifact_id in ("edited-a", "edited-b"):
        if artifact_id not in artifacts:
            failing.append(
                {
                    "id": f"{artifact_id}-present",
                    "artifact_id": artifact_id,
                    "detail": f"{artifact_id} missing",
                }
            )
    # Cover alt-text check can be waived for a single run.
    cover = artifacts.get("cover-receipt")
    if cover is not None and not cover.get("alt_text"):
        failing.append(
            {
                "id": "cover-alt-text",
                "artifact_id": "cover-receipt",
                "detail": "cover receipt is missing alt_text",
            }
        )
    status = "fail" if failing else "pass"
    return {
        "status": status,
        "tier": "mechanical",
        "failing_checks": failing,
        "revision_lanes": ["editor"] if failing else [],
    }
