# Zero to Hero

This guide takes you from "what is Cairn?" to using every v1 feature on purpose. Every command below runs from the repository root with Python 3.11+ and the standard library. There is no `pip install`.

Cairn's machine-validated files are JSON. The project file is `MANIFEST`. The workflow file is `topology.json`.

## Level 0: What Cairn Actually Does

### The problem

A useful agent run is rarely one prompt. Someone gathers notes, someone drafts, someone checks quotes, someone waits for a human, someone publishes. If that sequence lives only in prose, four failures show up again and again:

1. **Drift.** Turn 12 no longer follows the rule from turn 1. The model still sounds confident.
2. **Stale context.** A brief still cites notes that changed an hour ago.
3. **Clobbered files.** Two workers write the same path. The slower writer wins by accident.
4. **Silent skips.** A required check never ran, and the log still says the job finished.

Cairn treats those as structural problems. Roles, write scopes, artifact hashes, gates, claims, and workflow edges live in files and SQLite. A command fails when the work leaves those bounds.

### The five-piece model

| Piece | Everyday analogy | Where it lives |
| --- | --- | --- |
| **Roles** | Job badges. A researcher badge can write a brief. It cannot publish the issue. | `roles/<slug>/contract.json` and `ROLE.md` |
| **Typed artifacts** | Labeled boxes with a packing slip. The slip records who packed the box, which earlier boxes it used, and a fingerprint of the contents. | `artifacts/<id>.json` |
| **Deterministic gates** | A checklist at the door. The door stays shut until every required item is present, or a human signs a one-run exception. | `gates/<slug>.py`, `verdict.json`, `waivers.jsonl` |
| **Fenced ledger** | A coat-check ticket with a serial number. Only the current ticket holder can hang the coat. An expired ticket is refused. | `runs/<run-id>/ledger.db`, `state/quotas.json`, `events/<ulid>.json` |
| **Bounded workflow graph** | A trail map with one-way paths, a limited number of "go back and fix this" loops, and a locked gate before irreversible steps. | `topology.json` |

Keep spec and state apart. Contracts and topology are the spec. Ledgers, artifacts, quotas, and verdicts are state.

## Level 1: First Working Run in 60 Seconds

Clone the repo, confirm Python, and run the solo research example.

```bash
git clone https://github.com/Cephren/cairn.git
cd cairn
python3 -c "import sys; v=sys.version_info; print(f'{v.major}.{v.minor}.{v.micro}'); raise SystemExit(0 if v >= (3, 11) else 1)"
python3 -m cairn validate
python3 examples/solo-research/run.py
```

`validate` prints `PASS`. The example prints:

```text
PASS
solo-research example: PASS
```

That script is a complete Cairn run. It validates `examples/solo-research/`, opens ledger run `solo-1`, claims task `research` for role `researcher`, compiles a context slice, writes `artifacts/research-brief.json` through the claim staging directory, verifies the quote gate and artifact freshness together, mutates the source notes so staleness fires, and writes `examples/solo-research/graph.html`.

Inspect what each command produced:

```bash
python3 -m cairn --root examples/solo-research validate
python3 -m cairn --root examples/solo-research slice --role researcher --run solo-1 --task research
python3 -m cairn --root examples/solo-research verify --run solo-1 --role researcher --task research
python3 -m cairn --root examples/solo-research ledger check-staleness; echo "staleness exit=$?"
python3 -m cairn --root examples/solo-research graph --run solo-1 --out examples/solo-research/graph.html
python3 -m cairn --root examples/solo-research ledger healthcheck --run solo-1
```

What you should see:

- `validate` prints `PASS`.
- `slice` prints JSON with `"layers": ["L0", "L1", "L1.5", "L2"]`, `"token_budget": 8000`, and an `input_hashes` entry for `source-notes`. The slice files land in `examples/solo-research/runs/solo-1/slices/research/`.
- `verify` prints `"status": "fail"` because the example edited `source-notes` after the brief recorded the old hash. The verdict includes `"id": "staleness"` and `"id": "workspace_integrity"` for `artifacts/source-notes.json`. Exit code 1 is the success signal for this inspect step. Restore `source-notes` and re-run the example if you want `verify` to print `"status": "pass"`.
- `ledger check-staleness` prints a finding for `research-brief` with `"reason": "input_hash_mismatch"`. Exit code 1 is expected here too.
- `graph.html` is a self-contained HTML/SVG file. It includes `Run overlay: solo-1`, `stale artifacts detected`, and `done: research`.
- `healthcheck` prints `"ok": true`.

Read the artifacts and the compiled slice:

```bash
python3 -c "import json; print(json.load(open('examples/solo-research/artifacts/research-brief.json'))['quotes'][0]['text'])"
python3 -c "from pathlib import Path; print(Path('examples/solo-research/runs/solo-1/slices/research/L0.md').read_text())"
python3 -c "from pathlib import Path; print(Path('examples/solo-research/runs/solo-1/verdict.json').read_text())"
python3 -c "from pathlib import Path; html=Path('examples/solo-research/graph.html').read_text(); assert 'stale artifacts detected' in html; assert '<script src=' not in html.lower(); print('graph overlay ok')"
```

The brief quotes `Cairns mark the last reliable water.` L0 is the short routing index for this workspace. After the example mutates `source-notes`, `verdict.json` is from the example's own pre-mutation verify and still shows `pass`; a fresh `verify` fails until the brief is rebuilt or the notes are restored. The graph has no CDN script tags.

The example rewrites `examples/solo-research/artifacts/source-notes.json`. Restore the tracked file when you want a clean tree:

```bash
git checkout -- examples/solo-research/artifacts/source-notes.json
```

## Level 2: Build Your First Project from Scratch

You will create `/tmp/hello-cairn`, validate it, fail a missing-artifact gate on purpose, write a legal brief, then fail a write-scope audit on purpose.

Cairn loads schemas from the installed `cairn` package, so this workspace can live outside the repo. Keep running `python3 -m cairn` from the repository root.

### Create the workspace

```bash
HELLO=/tmp/hello-cairn
rm -rf "$HELLO"
mkdir -p "$HELLO/roles/researcher" "$HELLO/gates" "$HELLO/artifacts" "$HELLO/state" "$HELLO/events"

cat > "$HELLO/MANIFEST" <<'EOF'
{
  "name": "hello-cairn",
  "schema_version": "1",
  "description": "Tiny first Cairn workspace.",
  "topology": "topology.json"
}
EOF

cat > "$HELLO/topology.json" <<'EOF'
{
  "schema_version": "1",
  "nodes": [
    { "id": "research", "kind": "role", "role": "researcher" },
    { "id": "accept", "kind": "ready_for_human", "role": "researcher", "irreversible": true }
  ],
  "edges": [
    { "from": "research", "to": "accept", "kind": "forward" },
    { "from": "accept", "to": "research", "kind": "revision", "max_rounds": 2, "escalate_to": "human" }
  ]
}
EOF

cat > "$HELLO/roles/researcher/contract.json" <<'EOF'
{
  "role": "researcher",
  "job": "Write a brief from the notes.",
  "anti_jobs": ["Do not invent quotations.", "Do not edit the notes."],
  "inputs": ["notes"],
  "outputs": ["brief"],
  "allowed_write_globs": ["artifacts/brief.json"],
  "tools_allowed": ["read", "write"],
  "token_budget": 8000,
  "wake_mode": "claim"
}
EOF

cat > "$HELLO/roles/researcher/ROLE.md" <<'EOF'
# researcher

Write `artifacts/brief.json` from `notes`. Stay inside `allowed_write_globs`.
EOF

cat > "$HELLO/gates/brief-present.py" <<'EOF'
def check(ctx):
    artifacts = {a["id"]: a for a in ctx.get("artifacts") or []}
    failing = []
    if "brief" not in artifacts:
        failing.append({"id": "brief-present", "artifact_id": "brief", "detail": "brief artifact is missing"})
    return {
        "status": "fail" if failing else "pass",
        "tier": "mechanical",
        "failing_checks": failing,
        "revision_lanes": ["researcher"] if failing else [],
    }
EOF

cat > "$HELLO/decisions.jsonl" <<'EOF'
{"id":"verbatim-only","text":"Quotes must appear verbatim in the notes.","created_at":"2026-12-27T00:00:00Z"}
EOF

python3 - <<'PY'
import sys
sys.path.insert(0, ".")
from cairn.artifacts import write_artifact
from cairn.project import Project
project = Project("/tmp/hello-cairn")
write_artifact(project, {
    "id": "notes",
    "kind": "note",
    "schema_version": "1",
    "run_id": "seed",
    "produced_by": "researcher",
    "input_hashes": {},
    "status": "ready",
    "body": "The cairn marks the pass.",
})
print("seeded notes")
PY

python3 -m cairn --root "$HELLO" validate
```

`validate` prints `PASS` and writes `$HELLO/AGENTS.md`, the L0 routing index.

Role slugs must be kebab-case. `anti_jobs` needs at least one hard exclusion. `ROLE.md` is capped at 80 lines and 800 estimated tokens. A revision edge must declare `max_rounds` and `escalate_to`. Forward edges must stay acyclic.

### Fail a missing artifact on purpose

```bash
HELLO=/tmp/hello-cairn
python3 -m cairn --root "$HELLO" ledger init --run hello-1
python3 -m cairn --root "$HELLO" ledger enqueue --run hello-1 --task research --role researcher --node research
python3 -m cairn --root "$HELLO" verify --run hello-1 --role researcher --task research; echo "missing-brief exit=$?"
```

`verify` prints `"status": "fail"` and `"detail": "brief artifact is missing"`. The shell line ends with `missing-brief exit=1`. The gate did its job: the run cannot pretend the brief exists.

Slice the claim anyway. L2 includes the notes and the prior gate failure, which is what a retry needs:

```bash
HELLO=/tmp/hello-cairn
python3 -m cairn --root "$HELLO" slice --role researcher --run hello-1 --task research
python3 -c "from pathlib import Path; text=Path('/tmp/hello-cairn/runs/hello-1/slices/research/L2.md').read_text(); assert 'The cairn marks the pass.' in text; assert 'brief artifact is missing' in text; print('L2 shows notes and the missing-brief failure')"
```

### Write the brief through a claim

Workers write into `runs/<run-id>/.tmp/<claim_epoch>/`. Commit checks `allowed_write_globs` and the claim-time workspace snapshot first, then copies those files into the workspace only if that epoch still owns the claim.

```bash
HELLO=/tmp/hello-cairn
CLAIM=$(python3 -m cairn --root "$HELLO" ledger claim --run hello-1 --worker me --role researcher)
echo "$CLAIM"
EPOCH=$(python3 -c "import json,sys; print(json.loads(sys.argv[1])['claim_epoch'])" "$CLAIM")
export HELLO EPOCH
python3 - <<'PY'
import os, sys
from pathlib import Path
sys.path.insert(0, ".")
from cairn.artifacts import content_digest, load_artifact
from cairn.iojson import dump_json
from cairn.project import Project
hello = os.environ["HELLO"]
epoch = os.environ["EPOCH"]
project = Project(hello)
notes = load_artifact(project, "notes")
brief = {
    "id": "brief",
    "kind": "brief",
    "schema_version": "1",
    "run_id": "hello-1",
    "produced_by": "researcher",
    "input_hashes": {"notes": notes["content_sha256"]},
    "status": "ready",
    "body": "The cairn marks the pass.",
}
brief["content_sha256"] = content_digest(brief)
stage = Path(hello) / "runs" / "hello-1" / ".tmp" / epoch / "artifacts"
stage.mkdir(parents=True, exist_ok=True)
dump_json(stage / "brief.json", brief)
print(f"staged brief at epoch {epoch}")
PY
python3 -m cairn --root "$HELLO" ledger commit --run hello-1 --task research --worker me --epoch "$EPOCH"
python3 -m cairn --root "$HELLO" verify --run hello-1 --role researcher --task research
```

Commit JSON includes `"committed_paths": ["artifacts/brief.json"]`. Verify prints `"status": "pass"`.

### Fail a write outside `allowed_write_globs`

The researcher contract allows only `artifacts/brief.json`. Stage a file under `secrets/` and commit it:

```bash
HELLO=/tmp/hello-cairn
python3 -m cairn --root "$HELLO" ledger enqueue --run hello-1 --task leak --role researcher --node research
CLAIM=$(python3 -m cairn --root "$HELLO" ledger claim --run hello-1 --worker me --task leak)
EPOCH=$(python3 -c "import json,sys; print(json.loads(sys.argv[1])['claim_epoch'])" "$CLAIM")
mkdir -p "$HELLO/runs/hello-1/.tmp/$EPOCH/secrets"
echo "nope" > "$HELLO/runs/hello-1/.tmp/$EPOCH/secrets/leak.txt"
python3 -m cairn --root "$HELLO" ledger commit --run hello-1 --task leak --worker me --epoch "$EPOCH"; echo "leak exit=$?"
test ! -e "$HELLO/secrets/leak.txt" && echo "leak was not copied into the workspace"
```

Commit prints `error: commit rejected: paths outside allowed_write_globs for researcher: secrets/leak.txt`. The line ends with `leak exit=1`. The forbidden file never lands in the workspace.

Writing `artifacts/brief.json` straight into the project folder, skipping the staging directory, also fails: commit and `verify` compare the claim snapshot and reject changes that did not come from an approved step.

### Other validation failures worth seeing once

```bash
HELLO=/tmp/hello-cairn
mv "$HELLO/roles/researcher" "$HELLO/roles/01_researcher"
python3 -m cairn --root "$HELLO" validate; echo "numbered exit=$?"
mv "$HELLO/roles/01_researcher" "$HELLO/roles/researcher"

mv "$HELLO/roles/researcher/contract.json" "$HELLO/roles/researcher/contract.yaml"
python3 -m cairn --root "$HELLO" validate; echo "yaml exit=$?"
mv "$HELLO/roles/researcher/contract.yaml" "$HELLO/roles/researcher/contract.json"

python3 -m cairn --root "$HELLO" validate
```

Numbered slugs print `FAIL` and `role slug '01_researcher' uses a numbered prefix`. YAML prints `YAML contracts are not supported; use contract.json`. After you restore `contract.json`, `validate` prints `PASS` again.

## Level 3: Smart Context Slicing

A claim should see the routing index, its own contract, the active decisions, and the exact inputs for this task. `slice` compiles that packet and refuses to emit it when the estimate exceeds `token_budget`.

Re-run the solo example if you restored files after Level 1, then compile the slice:

```bash
python3 examples/solo-research/run.py
python3 -m cairn --root examples/solo-research slice --role researcher --run solo-1 --task research
ls examples/solo-research/runs/solo-1/slices/research
```

You get `L0.md`, `L1.md`, `L1.5.md`, `L2.md`, `bundle.md`, and `bundle.json`.

| Layer | Contents | Cap |
| --- | --- | --- |
| **L0** | Auto-generated routing index: roles, topology, CLI commands | 500 tokens (`AGENTS.md`) |
| **L1** | `contract.json` plus `ROLE.md` for the claimed role | Role.md: 80 lines / 800 tokens |
| **L1.5** | Active decisions from `decisions.jsonl` | 500 tokens |
| **L2** | Input artifacts listed on the contract (and any extra `payload.inputs`), media manifests for `external_ref` / `detached_media` / binary files, plus prior gate failures when a verdict file exists or the task is retrying | Role `token_budget` for the whole bundle |

Token estimates use `max(chars/3.2, words*1.35)` plus a 15% safety margin. That estimate is intentionally high so a slice that fits is unlikely to overflow a real tokenizer.

Read each layer:

```bash
python3 -c "from pathlib import Path; p=Path('examples/solo-research/runs/solo-1/slices/research');
print('--- L0 ---'); print(p.joinpath('L0.md').read_text());
print('--- L1.5 ---'); print(p.joinpath('L1.5.md').read_text());
print('--- bundle.json ---'); print(p.joinpath('bundle.json').read_text())"
```

L1.5 includes `quote-verbatim`: briefs may quote sources only with verbatim spans.

### Feed a slice into any runner

`bundle.md` is the prompt packet. Point your LLM CLI, notebook, or agent host at that file. Cairn does not call a model. It only compiles and checks.

```bash
python3 -c "from pathlib import Path; text=Path('examples/solo-research/runs/solo-1/slices/research/bundle.md').read_text(); print(text[:400]); print('...'); print(f'bundle chars={len(text)}')"
```

A typical host loop is:

1. `ledger claim` (refused until earlier topology steps are done)
2. `slice --role ... --run ... --task ...`
3. Send `runs/<run-id>/slices/<task-id>/bundle.md` to the model
4. Write outputs under `runs/<run-id>/.tmp/<claim_epoch>/`
5. `ledger commit` with the same `--epoch`
6. `verify --run ... --role ... --task ...`
7. For a `ready_for_human` step, `ledger approve --approved-by NAME` after a human reviews it

### `freshness: "pinned"` stops silent drift

`python3 -m cairn ledger check-staleness` marks an artifact stale when an input hash no longer matches, an input is missing, or an `external_ref` TTL has elapsed. `verify` includes those same findings in its verdict, so a stale brief cannot pass the action check alone. Setting `"freshness": "pinned"` on an artifact opts that artifact out of hash and TTL invalidation. A pinned input also does not cascade into dependents.

The solo example leaves `research-brief` unpinned, so editing `source-notes` makes the brief stale. Pin the brief when the recorded snapshot is the one you intend to keep:

```bash
python3 examples/solo-research/run.py
python3 - <<'PY'
import sys
sys.path.insert(0, ".")
from cairn.artifacts import load_artifact, write_artifact, check_staleness
from cairn.project import Project
project = Project("examples/solo-research")
brief = load_artifact(project, "research-brief")
brief["freshness"] = "pinned"
write_artifact(project, brief)
findings = check_staleness(project)
print(findings)
assert findings == []
print("pinned brief ignored the edited source-notes")
PY
git checkout -- examples/solo-research/artifacts/source-notes.json
```

Use pinning for a signed snapshot you mean to freeze. Leave the default freshness in place when downstream work must follow live inputs.

## Level 4: Multi-Agent Pipelines and Concurrency Safety

`examples/multi-agent-publishing/run.py` is the full concurrent path: editor plan, `for_each` fan-out, two writers, bounded revision, barrier plus signed override, detached media, waiver, parked CMS wait, quota consume, event export, and an offline graph.

```bash
python3 examples/multi-agent-publishing/run.py
python3 -m cairn --root examples/multi-agent-publishing validate
python3 -m cairn --root examples/multi-agent-publishing verify --run pub-1
python3 -m cairn --root examples/multi-agent-publishing ledger healthcheck --run pub-1
python3 -m cairn --root examples/multi-agent-publishing ledger quota --quota-id daily-publishes
python3 -m cairn --root examples/multi-agent-publishing graph --run pub-1 --out examples/multi-agent-publishing/graph.html
```

The example prints `PASS` and `multi-agent-publishing example: PASS`. Afterward:

- `verify` prints `"status": "waived"` because `cover-alt-text` failed and a matching waiver is present. Exit code 0.
- `healthcheck` prints `"ok": true` and `"task_count": 8`.
- `quota` prints `"id": "daily-publishes"`, `"used": 1`, `"remaining": 1`, `"limit": 2`.
- `graph.html` includes `waived checks present` and lists the done nodes.

### How the roles stay in their lanes

Read the contracts:

```bash
python3 -c "from pathlib import Path
for role in ('writer','editor','publisher'):
    print('==', role, '==')
    print(Path(f'examples/multi-agent-publishing/roles/{role}/contract.json').read_text())"
python3 -c "from pathlib import Path; print(Path('examples/multi-agent-publishing/topology.json').read_text())"
```

Writers draft. Editors plan and accept. The publisher publishes after the join barrier and the human gate. `anti_jobs` records the hard exclusions.

`topology.json` declares:

- `fanout` as `for_each` with `"template": "article"` and `"items_from": "issue-plan"`
- parallel `write-a` / `write-b` and `edit-a` / `edit-b`
- `join` as a `barrier` with `"wait_for": ["edit-a", "edit-b"]`
- `publish` as `ready_for_human` with `"irreversible": true`
- revision edges from each edit node back to its writer, `max_rounds: 2`, `escalate_to: human`

`for_each` expansion is a topology helper. The example expands `issue-plan` items `article-a` and `article-b` into child ids `article:article-a` and `article:article-b`, then enqueues the concrete `write-a` and `write-b` tasks.

### SQLite WAL, `claim_epoch`, and staging directories

Each run owns `runs/<run-id>/ledger.db`. Cairn opens it with `PRAGMA journal_mode=WAL` and takes claims inside `BEGIN IMMEDIATE`. A successful claim increments monotonic `claim_epoch` and creates `runs/<run-id>/.tmp/<claim_epoch>/`.

Two writers can claim `write-a` and `write-b` at the same time because those are different task ids. Two workers cannot own the same task at the same epoch. If a claim TTL expires, the task returns to `queued` (or `escalated` after `max_retries`) and the next claim receives a higher epoch. A late commit with the old epoch raises a fence error and leaves the new owner's files alone.

The concurrency tests in `tests/test_ledger_concurrency.py` hammer this with threads, processes, and an expired TTL.

### Audit trail: `events/<ulid>.json`

The publishing example exports the ledger event log after the run:

```bash
ls examples/multi-agent-publishing/events | wc -l
python3 -c "import json,glob; path=sorted(glob.glob('examples/multi-agent-publishing/events/*.json'))[0]; event=json.load(open(path)); print(path); print(event['kind'], event['run_id'], event['ulid']); assert len(event['ulid'])==26"
python3 -m cairn --root examples/multi-agent-publishing ledger export-events --run pub-1
python3 -m cairn --root examples/multi-agent-publishing ledger import-events --run pub-1
```

Each file is named with a 26-character ULID. Export is immutable: a second export writes nothing new. Import skips ULIDs already in the ledger. These files are meant to be committed so another machine can rebuild the event history.

### Rate limits: `state/quotas.json`

Quotas are cross-run. The publishing workspace starts with `daily-publishes` at limit 2 per day. The example consumes one unit. Check without consuming:

```bash
python3 -m cairn --root examples/multi-agent-publishing ledger quota --quota-id daily-publishes
python3 -c "from pathlib import Path; print(Path('examples/multi-agent-publishing/state/quotas.json').read_text())"
```

`--consume` records `{at, n, run_id}` on the quota under an exclusive lock, so two concurrent runs cannot both spend the last unit. When `used + n` would exceed `limit`, the command exits 1. Windows are `hour`, `day`, or `week`, or an explicit `window_seconds`.

Restore tracked example state after this level if you want a clean tree:

```bash
git checkout -- examples/multi-agent-publishing/state/quotas.json examples/multi-agent-publishing/artifacts/.gitkeep
```

## Level 5: Maximum Potential

These are the production controls. The publishing example already exercises most of them; the commands below show the files and the CLI.

### Bounded revision loops and ordered `revision_lanes`

A `revision` edge is the only legal cycle. It must set `max_rounds` and `escalate_to`. When `verify --task` fails, Cairn records the gate's `revision_lanes`, increments `revision_round`, and re-queues the task. After `max_rounds`, the task becomes `escalated`.

Gates return lanes in order. The first lane is the active fixer. `revision_queue` stores that order so two roles do not "fix" the same failure at once.

See the publishing topology and the first failed edit verdict:

```bash
python3 examples/multi-agent-publishing/run.py
python3 -c "from pathlib import Path; print(Path('examples/multi-agent-publishing/runs/pub-1/verdict-edit-a.json').read_text())"
python3 -c "import json; from pathlib import Path; topo=json.loads(Path('examples/multi-agent-publishing/topology.json').read_text());
print([e for e in topo['edges'] if e['kind']=='revision'])"
```

`verdict-edit-a.json` is the first editor pass, before `edited-a` existed. The revision edges both carry `"max_rounds": 2` and `"escalate_to": "human"`.

### `barrier` plus `human_override`

A barrier clears only when every `wait_for` node is done, or when an HMAC-signed override is present. Signatures are HMAC-SHA256 of `barrier_id`, `approved_by`, `reason`, `created_at`, and `run_id`. The key comes from `CAIRN_OVERRIDE_HMAC_KEY` or from `CAIRN_OVERRIDE_KEY_FILE` outside the worker tree. A worker who can read the override fields still cannot mint a valid signature. Unsigned records and legacy SHA-256 content hashes are rejected.

The publishing example sets a demo key only when the environment has none. Production runs must export a real secret first.

```bash
export CAIRN_OVERRIDE_HMAC_KEY="${CAIRN_OVERRIDE_HMAC_KEY:-cairn-example-demo-key-not-for-production}"
python3 -c "from pathlib import Path; print(Path('examples/multi-agent-publishing/runs/pub-1/human_override.json').read_text())"
python3 - <<'PY'
import json, sys
sys.path.insert(0, ".")
from cairn.topology import barrier_ready, load_topology, sign_override, verify_override_signature
from cairn.project import Project
project = Project("examples/multi-agent-publishing")
topology = load_topology(project)
override = json.load(open("examples/multi-agent-publishing/runs/pub-1/human_override.json"))
assert verify_override_signature(override)
assert barrier_ready(topology, "join", set(), overrides=[override])
assert not barrier_ready(topology, "join", set())
print("HMAC override opens join; unsigned empty join stays closed")
print("signature", sign_override(override))
PY
```

Use a barrier before publish, spend, legal review, or any other irreversible join. Use `ready_for_human` on the irreversible node itself. The publishing `publish` task commits with `--next-state ready_for_human`. `verify` cannot mark that step `done`. Record the human decision with:

```bash
python3 -m cairn --root examples/multi-agent-publishing ledger approve --run pub-1 --task publish --approved-by "publisher-human" --reason "issue 12 reviewed"
```

### External and detached receipts

Use `external_ref` when the source of truth lives elsewhere: a Drive file, an API snapshot, a ticket. Required fields: `uri`, `observed_at`, `etag_or_sha256`, `ttl_seconds`. After the TTL, `check-staleness` reports `external_ref_ttl` unless the receipt is pinned.

Use `detached_media` for large binaries. Required fields: `remote_uri`, `byte_size`, `sha256`. Verify the local bytes, then delete them. The receipt stays.

```bash
python3 -c "from pathlib import Path; print(Path('examples/multi-agent-publishing/artifacts/cover-receipt.json').read_text())"
python3 - <<'PY'
import sys
from datetime import datetime, timedelta, timezone
sys.path.insert(0, ".")
from cairn.artifacts import check_staleness, write_artifact, load_artifact
from cairn.project import Project
project = Project("examples/multi-agent-publishing")
cover = load_artifact(project, "cover-receipt")
assert cover["kind"] == "detached_media"
assert cover["sha256"]
print("cover receipt kept", cover["remote_uri"], "bytes", cover["byte_size"])

observed = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
write_artifact(project, {
    "id": "cms-status",
    "kind": "external_ref",
    "schema_version": "1",
    "run_id": "pub-1",
    "produced_by": "publisher",
    "input_hashes": {},
    "status": "ready",
    "uri": "cairn://cms/issue-12",
    "observed_at": observed.isoformat().replace("+00:00", "Z"),
    "etag_or_sha256": "etag-issue-12",
    "ttl_seconds": 60,
})
fresh = check_staleness(project, now=observed + timedelta(seconds=30))
stale = check_staleness(project, now=observed + timedelta(seconds=61))
assert not any(f["artifact_id"] == "cms-status" for f in fresh)
assert any(f["artifact_id"] == "cms-status" and f["reason"] == "external_ref_ttl" for f in stale)
print("external_ref fresh at 30s, stale at 61s")
PY
```

The example deletes `media/cover.bin` after `check_detached_media_before_cleanup`. The receipt remains in `artifacts/cover-receipt.json`.

### Scoped waivers in `waivers.jsonl`

A waiver matches exactly one `(run_id, artifact_id, check_id)`. Matching failures become `waived`. Other checks still fail. A different `run_id` does not inherit the exception.

```bash
python3 -c "from pathlib import Path; print(Path('examples/multi-agent-publishing/waivers.jsonl').read_text())"
python3 -m cairn --root examples/multi-agent-publishing verify --run pub-1
python3 -m cairn --root examples/multi-agent-publishing verify --run other-run; echo "other-run exit=$?"
```

`pub-1` verifies as `waived`. `other-run` still fails `cover-alt-text` because the waiver is bound to `pub-1`. The second verify line ends with `other-run exit=1`.

### `parked` and `waiting_external`

Park a claimed task when work is blocked on a human or a third party. `--waiting-external` sets state `waiting_external`. Plain park sets `parked`. Both freeze remaining TTL and `retry_count` until `resume`. Wall-clock time during the wait does not burn the claim.

```bash
HELLO=/tmp/hello-cairn
python3 -m cairn --root "$HELLO" ledger enqueue --run hello-1 --task wait --role researcher --node research
CLAIM=$(python3 -m cairn --root "$HELLO" ledger claim --run hello-1 --worker me --task wait)
EPOCH=$(python3 -c "import json,sys; print(json.loads(sys.argv[1])['claim_epoch'])" "$CLAIM")
python3 -m cairn --root "$HELLO" ledger park --run hello-1 --task wait --worker me --epoch "$EPOCH" --reason "waiting on review" --waiting-external
python3 -m cairn --root "$HELLO" ledger healthcheck --run hello-1
python3 -m cairn --root "$HELLO" ledger resume --run hello-1 --task wait
```

Park prints `"state": "waiting_external"` and a `frozen_ttl_remaining` value. Healthcheck lists the parked task. Resume returns the task to `"state": "queued"` with `retry_count` unchanged.

The publishing example parks `publish` with reason `waiting on external CMS`, then resumes and claims again.

### Offline observability: `graph --run`

```bash
python3 -m cairn --root examples/multi-agent-publishing graph --run pub-1 --out examples/multi-agent-publishing/graph.html
python3 -m cairn graph --run does-not-exist --out /tmp/cairn-root-graph.html
python3 -c "from pathlib import Path
html=Path('examples/multi-agent-publishing/graph.html').read_text()
assert 'Offline render' in html
assert 'cdn.' not in html.lower()
assert '<script src=' not in html.lower()
assert 'waived checks present' in html
print('publishing graph is offline and waived')
root=Path('/tmp/cairn-root-graph.html').read_text()
assert '<svg' in root
print('root graph wrote svg')"
```

Open the HTML file in a browser. `--run` colors nodes from ledger state and adds flags for `stale`, `waived`, `parked`, `revision_needed`, and `done`. The root workspace graph uses `topology.json` at the repo root: `specify` → `implement` → `review`.

Restore example files after Level 5 experiments:

```bash
git checkout -- examples/solo-research/artifacts/source-notes.json examples/multi-agent-publishing/state/quotas.json examples/multi-agent-publishing/artifacts/.gitkeep
python3 examples/multi-agent-publishing/run.py
git checkout -- examples/multi-agent-publishing/state/quotas.json examples/multi-agent-publishing/artifacts/.gitkeep
```

The last example run recreates ignored runtime files and rewrites quotas; the checkout puts the tracked quota file back.

## Cheat Sheet / Next Steps

| Need | Use |
| --- | --- |
| Check a workspace before a run | `python3 -m cairn validate` |
| Give one role only the context for this claim | `python3 -m cairn slice --role SLUG --run RUN --task TASK` then read `runs/<run-id>/slices/<task-id>/bundle.md` |
| Prove gates, quotes, and write scopes | `python3 -m cairn verify --run RUN --role SLUG --task TASK` |
| See live state without a server | `python3 -m cairn graph --run RUN` |
| Start a run | `python3 -m cairn ledger init --run RUN` |
| Hand work to a role | `python3 -m cairn ledger enqueue --run RUN --task ID --role SLUG --node NODE` |
| Take exclusive ownership | `python3 -m cairn ledger claim --run RUN --worker WORKER --task ID` |
| Finish only if the epoch still owns the claim | Write under `runs/<run-id>/.tmp/<claim_epoch>/`, then `ledger commit --epoch N` |
| Complete a human-review step | `ledger approve --run RUN --task ID --approved-by NAME` |
| Wait on a human or CMS without burning TTL | `ledger park ... --waiting-external`, later `ledger resume --run RUN --task ID` |
| Cap publishes or spend across runs | `state/quotas.json` and `ledger quota --quota-id ID --consume` (exclusive lock) |
| Keep an audit trail in git | `ledger export-events --run RUN` → `events/<ulid>.json` |
| Detect a brief built on edited inputs | Record `input_hashes`, then `ledger check-staleness` |
| Freeze a snapshot on purpose | Artifact field `"freshness": "pinned"` |
| Point at Drive, APIs, or other remote truth | Artifact `kind: "external_ref"` with `ttl_seconds` |
| Drop large local binaries after upload | Artifact `kind: "detached_media"` and verify `sha256` / `byte_size` first |
| Allow one failed check for one run | `waivers.jsonl` row with `run_id`, `artifact_id`, `check_id`, `approved_by`, `reason`, `created_at` |
| Stop infinite edit ping-pong | `topology.json` revision edge with `max_rounds` and `escalate_to`; gate field `revision_lanes` |
| Wait for every parallel branch | Node `kind: "barrier"` with `wait_for` |
| Let a human open a stuck join | HMAC-signed `human_override` with `barrier_id`, `approved_by`, `reason`, `created_at`, `run_id`, `signature`; key in `CAIRN_OVERRIDE_HMAC_KEY` or `CAIRN_OVERRIDE_KEY_FILE` |
| Fan one plan into N deliverables | Node `kind: "for_each"` with `template` and `items_from` |
| Hold an irreversible action | Node `kind: "ready_for_human"` and `"irreversible": true`; finish with `ledger approve --approved-by NAME` |
| Limit what a role may write | `allowed_write_globs` in `roles/<slug>/contract.json`; commit checks this before moving files |
| Stop a later step from starting early | Claim checks that every forward predecessor is complete |
| Keep role identity stable | Kebab-case directory names; skip `01_` prefixes |
| Stay on the stdlib path | JSON manifests; `contract.json`; Python 3.11+ |

Next files to read:

- [`docs/SPEC.md`](SPEC.md) for the v1 invariants
- [`examples/solo-research/run.py`](../examples/solo-research/run.py) for the smallest complete CLI loop
- [`examples/multi-agent-publishing/run.py`](../examples/multi-agent-publishing/run.py) for the production-shaped loop
- `python3 -m unittest discover -s tests` when you change contracts, gates, or the runtime

When a rule feels annoying, leave it in the contract or the gate. That is the point of Cairn: the check lives in structure, so the next run still has to pass it.
