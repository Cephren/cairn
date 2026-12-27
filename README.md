# Cairn

**Structural enforcement over prose obedience.**

Cairn is an open-source ontology, structure, and method system for durable solo and multi-agent work. Agents do not succeed by remembering a long prompt. They succeed because roles, artifacts, gates, a fenced ledger, and a bounded workflow graph make illegal moves fail in CI and at commit time.

Cairn v1 is Python 3.11+ **standard library only**: zero pip runtime dependencies, zero CDN assets.

## Why structure beats prose

A paragraph that says "only edit your files" is a suggestion. A post-run audit of `allowed_write_globs` is a rule. A paragraph that says "don't double-claim" is a hope. SQLite `WAL` + `BEGIN IMMEDIATE` + monotonic `claim_epoch` fencing is a rule.

Cairn compiles the smallest context a claim needs, then checks the work against machine-readable contracts.

## Ontology and five primitives

1. **Role** (`roles/<role-slug>/`) — stable kebab-case identity. `contract.json` declares `role`, `job`, `anti_jobs`, `inputs`, `outputs`, `allowed_write_globs`, `tools_allowed`, `token_budget`, and `wake_mode`. `ROLE.md` is bloat-linted. Numbered prefixes such as `01_` are rejected.
2. **Typed artifact + provenance** (`artifacts/`) — machine-validated headers (`id`, `kind`, `schema_version`, `run_id`, `produced_by`, `input_hashes`, `status`, optional `freshness: "pinned"`). Three kinds:
   - local artifacts with SHA-256 content hashes
   - `external_ref` snapshot receipts (`uri`, `observed_at`, `etag_or_sha256`, `ttl_seconds`)
   - `detached_media` receipts (`remote_uri`, `byte_size`, `sha256`), verified before local cleanup
3. **Deterministic gate** (`gates/<gate-slug>.py`) — emits `verdict.json` with `status: pass | fail | blocked | waived` and `tier: mechanical | rubric | human`. Scoped human waivers live in `waivers.jsonl`.
4. **SQLite-fenced ledger** (`runs/<run-id>/ledger.db`) plus cross-run quotas (`state/quotas.json`) — claim, park, resume, commit, staleness, healthcheck, and git-synced `events/<ulid>.json` export.
5. **Bounded Workflow Graph** (`topology.json`) — acyclic `forward` edges, bounded `revision` back-edges (`max_rounds`, `escalate_to`), `barrier` joins, `for_each` fan-out, and `ready_for_human` gates for irreversible actions.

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
python3 -m cairn ledger check-staleness
python3 -m cairn ledger quota --quota-id ID [--n N] [--consume] [--run RUN]
python3 -m cairn ledger export-events --run RUN
python3 -m cairn ledger import-events --run RUN
python3 -m cairn ledger healthcheck --run RUN
```

### Ledger fencing

Workers stage outputs in `runs/<run-id>/.tmp/<claim_epoch>/`. Commit uses atomic `os.replace()` only when SQLite still shows that `claim_epoch` as the owner. A late writer whose TTL expired loses the claim and cannot overwrite the new owner.

Parked / `waiting_external` tasks freeze TTL and retry counts until `resume`.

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
