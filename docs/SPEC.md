# Cairn v1 specification

## Representation

All machine-validated documents are JSON. See README for the stdlib rationale.

## Role identity

Role directories use stable kebab-case slugs matching `^[a-z][a-z0-9]*(-[a-z0-9]+)*$`. Numbered prefixes are invalid.

## Task states

`queued`, `claimed`, `parked`, `waiting_external`, `verifying`, `revision_needed`, `ready_for_human`, `done`, `escalated`.

## Fencing

1. Claim runs in `BEGIN IMMEDIATE`, increments `claim_epoch`, records `claimed_by` and TTL, and snapshots the project folder.
2. Claim is refused when any earlier forward predecessor is incomplete. `for_each` nodes complete when their predecessors complete. Barrier nodes complete when `wait_for` is done or a valid HMAC override is present.
3. Worker writes only under `.tmp/<claim_epoch>/`.
4. Commit re-checks epoch, owner, state, and TTL inside `BEGIN IMMEDIATE`. It rejects paths outside the role `allowed_write_globs` and any workspace change that is not an approved write, **before** moving files. Successful moves use `os.replace()`. A failed commit rolls moved files back.
5. Expired claims return to `queued` (or `escalated` after `max_retries`) and a new claim receives a higher epoch.
6. `ready_for_human` nodes cannot enter `done` through `commit` or `verify`. Completion requires `ledger approve` with a non-empty `approved_by` name.

## Staleness

An artifact is stale when an input hash no longer matches, an input is missing, or an `external_ref` TTL has elapsed. `freshness: "pinned"` opts the artifact out of hash and TTL invalidation. A pinned input also does not cascade into dependents.

`verify` includes staleness findings in the same verdict as gates and write-scope checks. A stale artifact fails the run even if every gate script returns pass.

## Workspace integrity

`ledger init` and each claim snapshot project files outside runtime directories (`runs/`, `events/`, `state/`, generated `AGENTS.md` / `graph.html` / `waivers.jsonl`). `commit` and `verify` fail when a snapshotted path changed and that path is not recorded in the run's approved writes.

## Quotas

`consume_quota` holds an exclusive lock for the load / prune / check / append / save cycle so concurrent runs cannot both spend the last unit.

## Waivers

A waiver matches exactly `(run_id, artifact_id, check_id)`. Matching failures become `waived`. Unmatched failures still fail.

## Graph rules

- Forward edges must be acyclic.
- Revision edges may cycle and must declare `max_rounds` and `escalate_to`.
- Barriers join `wait_for` nodes and may be bypassed by an HMAC-signed `human_override`.
- `for_each` expands one parent into N child deliverables.
- Irreversible actions use `ready_for_human`.
- Forward predecessors must be complete before a later node can be claimed.

## Override signature

Override signatures are HMAC-SHA256 of the canonical override fields (`barrier_id`, `approved_by`, `reason`, `created_at`, `run_id`). The key comes from `CAIRN_OVERRIDE_HMAC_KEY` or from `CAIRN_OVERRIDE_KEY_FILE`. Workers must not be able to read that key. Unsigned records, mismatched HMACs, and legacy SHA-256 content hashes are rejected. If no key is configured, signing fails and verification returns false.
