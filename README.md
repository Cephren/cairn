# Cairn

**Structural enforcement over prose obedience.**

Cairn is an open-source ontology, structure, and method system for durable solo and multi-agent work. Agents do not succeed by remembering a long prompt. They succeed because roles, artifacts, gates, a fenced ledger, and a bounded workflow graph make illegal moves fail in CI and at commit time.

Cairn v1 is Python 3.11+ **standard library only**: zero pip runtime dependencies, zero CDN assets.

## Zero to Hero

Cairn is a local rulebook and referee for multi-step agent work. You write down who may do each job, which files that job may write, which checks must pass, and which step comes next. Cairn then compiles a small context packet for the current claim and fails the run when a worker writes the wrong file, skips a check, or tries to finish a step twice.

Long prose instructions drift because each new turn re-reads a suggestion. Two agents can follow the same paragraph and still overwrite each other's files. A skipped check can look like success. Cairn keeps those boundaries in `MANIFEST`, `roles/`, `artifacts/`, `gates/`, `topology.json`, and a SQLite ledger, so CI and `python3 -m cairn verify` can enforce them.

The full hands-on path lives in [`docs/ZERO_TO_HERO.md`](docs/ZERO_TO_HERO.md):

| Level | You will be able to | Start here |
| --- | --- | --- |
| 0 | Explain the problem and the five-piece model in plain English | [Level 0](docs/ZERO_TO_HERO.md#level-0-what-cairn-actually-does) |
| 1 | Run the solo example and read what `validate`, `slice`, `verify`, and `graph --run` produced | [Level 1](docs/ZERO_TO_HERO.md#level-1-first-working-run-in-60-seconds) |
| 2 | Build a tiny workspace from scratch and watch a rule violation fail | [Level 2](docs/ZERO_TO_HERO.md#level-2-build-your-first-project-from-scratch) |
| 3 | Compile an L0 / L1 / L1.5 / L2 slice and keep context windows small | [Level 3](docs/ZERO_TO_HERO.md#level-3-smart-context-slicing) |
| 4 | Run the multi-agent publishing pipeline without clobbered claims | [Level 4](docs/ZERO_TO_HERO.md#level-4-multi-agent-pipelines-and-concurrency-safety) |
| 5 | Use revision bounds, human barriers, receipts, waivers, parked waits, and offline graphs | [Level 5](docs/ZERO_TO_HERO.md#level-5-maximum-potential) |

### 60-second Quickstart

No `pip install`. Run from the repository root so `python3 -m cairn` can import the local package.

```bash
git clone https://github.com/Cephren/cairn.git
cd cairn
python3 -c "import sys; v=sys.version_info; print(f'{v.major}.{v.minor}.{v.micro}'); raise SystemExit(0 if v >= (3, 11) else 1)"
python3 -m cairn validate
python3 examples/solo-research/run.py
```

`validate` prints `PASS`. The solo example prints `PASS` and `solo-research example: PASS`. Then open [`docs/ZERO_TO_HERO.md`](docs/ZERO_TO_HERO.md) and inspect the files that run wrote.

## Why structure beats prose

A paragraph that says "only edit your files" is a suggestion. Commit-time `allowed_write_globs` checks, workspace snapshots, and a post-run audit are rules. A paragraph that says "don't double-claim" is a hope. SQLite `WAL` + `BEGIN IMMEDIATE` + monotonic `claim_epoch` fencing is a rule.

Cairn compiles the smallest context a claim needs, then checks the work against machine-readable contracts.

## Ontology and five primitives

1. **Role** (`roles/<role-slug>/`) — stable kebab-case identity. `contract.json` declares `role`, `job`, `anti_jobs`, `inputs`, `outputs`, `allowed_write_globs`, `tools_allowed`, `token_budget`, and `wake_mode`. `ROLE.md` is bloat-linted. Numbered prefixes such as `01_` are rejected.
2. **Typed artifact + provenance** (`artifacts/`) — machine-validated headers (`id`, `kind`, `schema_version`, `run_id`, `produced_by`, `input_hashes`, `status`, optional `freshness: "pinned"`). Three kinds:
   - local artifacts with SHA-256 content hashes
   - `external_ref` snapshot receipts (`uri`, `observed_at`, `etag_or_sha256`, `ttl_seconds`)
   - `detached_media` receipts (`remote_uri`, `byte_size`, `sha256`), verified before local cleanup
3. **Deterministic gate** (`gates/<gate-slug>.py`) — emits `verdict.json` with `status: pass | fail | blocked | waived` and `tier: mechanical | rubric | human`. Scoped human waivers live in `waivers.jsonl`.
4. **SQLite-fenced ledger** (`runs/<run-id>/ledger.db`) plus cross-run quotas (`state/quotas.json`) — claim, park, resume, commit, staleness, healthcheck, and git-synced `events/<ulid>.json` export.
5. **Bounded Workflow Graph** (`topology.json`) — acyclic `forward` edges, bounded `revision` back-edges (`max_rounds`, `escalate_to`), `barrier` joins, `for_each` fan-out, and `ready_for_human` gates for irreversible actions. A claim is refused until every earlier forward predecessor is complete.

Spec and state stay separate. Contracts and topology are the spec. Ledgers, artifacts, quotas, and verdicts are state.

## Manifest format

Python's standard library has no YAML parser. Cairn v1 therefore uses **strict JSON** for every machine-validated manifest:

- `MANIFEST`
- `roles/<slug>/contract.json`
- `topology.json`
- `schemas/*.schema.json`
- artifact headers, verdicts, waivers, decisions, quotas

This keeps the zero-pip claim genuine. A YAML file named `contract.yaml` is rejected with a clear error.

## Quickstart

```bash
python3 -m cairn validate
python3 -m unittest discover -s tests
python3 examples/solo-research/run.py
python3 examples/multi-agent-publishing/run.py
```

No `pip install`. Run from the repository root so `python3 -m cairn` can import the local package.

## CLI reference

```text
python3 -m cairn [--root DIR] validate
python3 -m cairn [--root DIR] slice --role SLUG --run RUN --task TASK
python3 -m cairn [--root DIR] verify --run RUN [--gate SLUG] [--role SLUG] [--task TASK]
python3 -m cairn [--root DIR] graph [--run RUN] [--out FILE]

python3 -m cairn ledger init --run RUN
python3 -m cairn ledger enqueue --run RUN --task ID --role SLUG [--node NODE]
python3 -m cairn ledger claim --run RUN --worker WORKER [--role SLUG] [--task ID] [--ttl SEC]
python3 -m cairn ledger park --run RUN --task ID --worker WORKER --epoch N --reason TEXT [--waiting-external]
python3 -m cairn ledger resume --run RUN --task ID
python3 -m cairn ledger commit --run RUN --task ID --worker WORKER --epoch N
python3 -m cairn ledger approve --run RUN --task ID --approved-by NAME [--reason TEXT]
python3 -m cairn ledger check-staleness
python3 -m cairn ledger quota --quota-id ID [--n N] [--consume] [--run RUN]
python3 -m cairn ledger export-events --run RUN
python3 -m cairn ledger import-events --run RUN
python3 -m cairn ledger healthcheck --run RUN
```

### Ledger fencing

Workers stage outputs in `runs/<run-id>/.tmp/<claim_epoch>/`. Commit checks `allowed_write_globs` and the claim-time workspace snapshot **before** moving any file. It then uses atomic `os.replace()` only when SQLite still shows that `claim_epoch` as the owner. A late writer whose TTL expired loses the claim and cannot overwrite the new owner. If a commit fails partway, Cairn rolls moved files back to the staging directory.

A claim snapshots the project folder. Commit and `verify` fail when a file changed outside an approved claim commit. Direct writes into the workspace bypassing `runs/<run-id>/.tmp/<claim_epoch>/` are rejected.

Parked / `waiting_external` tasks freeze TTL and retry counts until `resume`.

`ready_for_human` steps cannot be completed by `verify` or by `commit --next-state done`. After gates pass, the task stays `ready_for_human` until `ledger approve --approved-by NAME` records a named human approval.

Barrier overrides are HMAC-SHA256 signatures over the canonical override fields. Set `CAIRN_OVERRIDE_HMAC_KEY`, or `CAIRN_OVERRIDE_KEY_FILE` pointing at a key outside the worker-accessible tree. Unsigned overrides, SHA-256 content hashes, and signatures made without that key are rejected.

Cross-run quota consume takes an exclusive lock on `state/quotas.json.lock` so two runs cannot both spend the last unit.

`verify` is a single go/no-go verdict: gates, waivers, write-scope audit, workspace integrity, and artifact staleness. A stale input fails `verify` even when the gate scripts alone would pass. `ledger check-staleness` remains available as a dedicated listing.

### Context slices

`slice` compiles:

- **L0** — auto-generated `AGENTS.md` routing index, capped under 500 tokens
- **L1** — `contract.json` + `ROLE.md`
- **L1.5** — `decisions.jsonl`, capped at 500 tokens
- **L2** — exact input artifacts matching `input_hashes`, media manifests for binary/detached files, and prior gate failures on retries

Token budgets use a conservative estimator: `max(chars/3.2, words*1.35)` plus a 15% safety margin. An optional tokenizer hook can replace the estimator. Validation and CI fail if a slice exceeds `token_budget`.

### Graphs

`graph` writes a self-contained HTML/SVG file. `--run <run-id>` overlays live state (`parked`, `waived`, `stale`, `revision_needed`, `done`). The file contains no external script or stylesheet URLs.

## Examples

- `examples/solo-research/` — sequential pipeline, compiled slices, verbatim quote checks, and staleness detection
- `examples/multi-agent-publishing/` — parallel roles, bounded revision, barrier + `human_override`, parked external wait, waiver, detached media receipt, cross-run quota, offline `--run` graph

## When NOT to use Cairn

Cairn is built for durable, auditable, human-in-the-loop solo and multi-agent workflows. Use something else when you need:

- low-latency RPC or request/response services
- ephemeral chat turns with no provenance requirement
- high-frequency streaming pipelines
- a hosted orchestrator with vendor lock-in
- workloads that cannot tolerate a human gate on irreversible actions

## License

MIT License. Copyright (c) 2026 Christopher Simard.
