"""Zero-dependency Cairn CLI."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from cairn.artifacts import check_staleness
from cairn.errors import CairnError
from cairn.events import export_events, import_events
from cairn.graph import write_graph
from cairn.ledger import (
    approve_human,
    claim,
    commit,
    enqueue,
    healthcheck,
    init_ledger,
    park,
    resume,
)
from cairn.project import Project
from cairn.quotas import check_quota, consume_quota
from cairn.slice import compile_slice
from cairn.validate import validate_project
from cairn.verify import verify_run


def _project(args: argparse.Namespace) -> Project:
    return Project(Path(args.root).resolve())


def cmd_validate(args: argparse.Namespace) -> int:
    project = _project(args)
    errors = validate_project(project)
    if errors:
        print("FAIL")
        for err in errors:
            print(f"- {err}")
        return 1
    print("PASS")
    return 0


def cmd_slice(args: argparse.Namespace) -> int:
    project = _project(args)
    bundle = compile_slice(project, role=args.role, run_id=args.run, task_id=args.task)
    print(json.dumps(bundle, indent=2, sort_keys=True))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    project = _project(args)
    verdict = verify_run(
        project,
        args.run,
        gate=args.gate,
        role=args.role,
        task_id=args.task,
    )
    print(json.dumps(verdict, indent=2, sort_keys=True))
    return 0 if verdict["status"] in {"pass", "waived"} else 1


def cmd_graph(args: argparse.Namespace) -> int:
    project = _project(args)
    out = Path(args.out) if args.out else project.root / "graph.html"
    path = write_graph(project, out, run_id=args.run)
    print(str(path))
    return 0


def cmd_ledger(args: argparse.Namespace) -> int:
    project = _project(args)
    action = args.ledger_action
    if action == "init":
        path = init_ledger(project, args.run)
        print(str(path))
        return 0
    if action == "enqueue":
        payload = json.loads(args.payload) if args.payload else {}
        task = enqueue(
            project,
            args.run,
            task_id=args.task,
            role=args.role,
            node_id=args.node or args.task,
            payload=payload,
            ttl_seconds=args.ttl,
        )
        print(json.dumps(task, indent=2, sort_keys=True, default=str))
        return 0
    if action == "claim":
        task = claim(
            project,
            args.run,
            worker_id=args.worker,
            role=args.role,
            task_id=args.task,
            ttl_seconds=args.ttl,
        )
        if task is None:
            print("null")
            return 2
        print(json.dumps(task, indent=2, sort_keys=True, default=str))
        return 0
    if action == "park":
        task = park(
            project,
            args.run,
            task_id=args.task,
            worker_id=args.worker,
            claim_epoch=args.epoch,
            reason=args.reason,
            resume_after=args.resume_after,
            waiting_external=args.waiting_external,
        )
        print(json.dumps(task, indent=2, sort_keys=True, default=str))
        return 0
    if action == "resume":
        task = resume(project, args.run, task_id=args.task)
        print(json.dumps(task, indent=2, sort_keys=True, default=str))
        return 0
    if action == "commit":
        task = commit(
            project,
            args.run,
            task_id=args.task,
            worker_id=args.worker,
            claim_epoch=args.epoch,
            next_state=args.next_state,
        )
        print(json.dumps(task, indent=2, sort_keys=True, default=str))
        return 0
    if action == "approve":
        task = approve_human(
            project,
            args.run,
            task_id=args.task,
            approved_by=args.approved_by,
            reason=args.reason or "",
        )
        print(json.dumps(task, indent=2, sort_keys=True, default=str))
        return 0
    if action == "check-staleness":
        findings = check_staleness(project)
        print(json.dumps(findings, indent=2, sort_keys=True))
        return 1 if findings else 0
    if action == "quota":
        if args.consume:
            result = consume_quota(project, args.quota_id, n=args.n, run_id=args.run or "")
        else:
            result = check_quota(project, args.quota_id, n=args.n)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result.get("allowed", True) else 1
    if action == "export-events":
        written = export_events(project, args.run)
        print(json.dumps([str(p) for p in written], indent=2))
        return 0
    if action == "import-events":
        n = import_events(project, args.run)
        print(json.dumps({"imported": n}))
        return 0
    if action == "healthcheck":
        report = healthcheck(project, args.run)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["ok"] else 1
    raise CairnError(f"unknown ledger action {action}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cairn", description="Cairn structural enforcement CLI")
    parser.add_argument("--root", default=".", help="Cairn project root")
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate", help="Validate schemas, topology, roles, and token caps")
    p_val.set_defaults(func=cmd_validate)

    p_slice = sub.add_parser("slice", help="Compile L0+L1+L1.5+L2 context for a claim")
    p_slice.add_argument("--role", required=True)
    p_slice.add_argument("--run", required=True)
    p_slice.add_argument("--task", required=True)
    p_slice.set_defaults(func=cmd_slice)

    p_ver = sub.add_parser("verify", help="Run gates, waivers, and write-scope audit")
    p_ver.add_argument("--run", required=True)
    p_ver.add_argument("--gate")
    p_ver.add_argument("--role")
    p_ver.add_argument("--task")
    p_ver.set_defaults(func=cmd_verify)

    p_graph = sub.add_parser("graph", help="Write an offline HTML/SVG workflow graph")
    p_graph.add_argument("--run")
    p_graph.add_argument("--out")
    p_graph.set_defaults(func=cmd_graph)

    p_led = sub.add_parser("ledger", help="SQLite-fenced ledger operations")
    led_sub = p_led.add_subparsers(dest="ledger_action", required=True)

    p_init = led_sub.add_parser("init")
    p_init.add_argument("--run", required=True)
    p_init.set_defaults(func=cmd_ledger)

    p_enq = led_sub.add_parser("enqueue")
    p_enq.add_argument("--run", required=True)
    p_enq.add_argument("--task", required=True)
    p_enq.add_argument("--role", required=True)
    p_enq.add_argument("--node")
    p_enq.add_argument("--payload")
    p_enq.add_argument("--ttl", type=int, default=300)
    p_enq.set_defaults(func=cmd_ledger)

    p_claim = led_sub.add_parser("claim")
    p_claim.add_argument("--run", required=True)
    p_claim.add_argument("--worker", required=True)
    p_claim.add_argument("--role")
    p_claim.add_argument("--task")
    p_claim.add_argument("--ttl", type=int)
    p_claim.set_defaults(func=cmd_ledger)

    p_park = led_sub.add_parser("park")
    p_park.add_argument("--run", required=True)
    p_park.add_argument("--task", required=True)
    p_park.add_argument("--worker", required=True)
    p_park.add_argument("--epoch", type=int, required=True)
    p_park.add_argument("--reason", required=True)
    p_park.add_argument("--resume-after", dest="resume_after", type=float)
    p_park.add_argument("--waiting-external", dest="waiting_external", action="store_true")
    p_park.set_defaults(func=cmd_ledger)

    p_resume = led_sub.add_parser("resume")
    p_resume.add_argument("--run", required=True)
    p_resume.add_argument("--task", required=True)
    p_resume.set_defaults(func=cmd_ledger)

    p_commit = led_sub.add_parser("commit")
    p_commit.add_argument("--run", required=True)
    p_commit.add_argument("--task", required=True)
    p_commit.add_argument("--worker", required=True)
    p_commit.add_argument("--epoch", type=int, required=True)
    p_commit.add_argument("--next-state", dest="next_state", default="verifying")
    p_commit.set_defaults(func=cmd_ledger)

    p_approve = led_sub.add_parser("approve")
    p_approve.add_argument("--run", required=True)
    p_approve.add_argument("--task", required=True)
    p_approve.add_argument("--approved-by", dest="approved_by", required=True)
    p_approve.add_argument("--reason", default="")
    p_approve.set_defaults(func=cmd_ledger)

    p_stale = led_sub.add_parser("check-staleness")
    p_stale.add_argument("--run", required=False, default="")
    p_stale.set_defaults(func=cmd_ledger)

    p_quota = led_sub.add_parser("quota")
    p_quota.add_argument("--quota-id", dest="quota_id", required=True)
    p_quota.add_argument("--n", type=int, default=1)
    p_quota.add_argument("--consume", action="store_true")
    p_quota.add_argument("--run", default="")
    p_quota.set_defaults(func=cmd_ledger)

    p_exp = led_sub.add_parser("export-events")
    p_exp.add_argument("--run", required=True)
    p_exp.set_defaults(func=cmd_ledger)

    p_imp = led_sub.add_parser("import-events")
    p_imp.add_argument("--run", required=True)
    p_imp.set_defaults(func=cmd_ledger)

    p_health = led_sub.add_parser("healthcheck")
    p_health.add_argument("--run", required=True)
    p_health.set_defaults(func=cmd_ledger)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except CairnError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
