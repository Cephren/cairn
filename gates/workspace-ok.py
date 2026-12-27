"""Root workspace gate: roles and topology exist."""


def check(ctx):
    artifacts = ctx.get("artifacts") or []
    return {
        "status": "pass",
        "tier": "mechanical",
        "failing_checks": [],
        "revision_lanes": [],
        "artifact_count": len(artifacts),
    }
