# Cairn v1 specification

## Representation

All machine-validated documents are JSON. See README for the stdlib rationale.

## Role identity

Role directories use stable kebab-case slugs matching `^[a-z][a-z0-9]*(-[a-z0-9]+)*$`. Numbered prefixes are invalid.

## Task states

`queued`, `claimed`, `parked`, `waiting_external`, `verifying`, `revision_needed`, `ready_for_human`, `done`, `escalated`.

## Fencing

1. Claim runs in `BEGIN IMMEDIATE`, increments `claim_epoch`, records `claimed_by` and TTL.
2. Worker writes only under `.tmp/<claim_epoch>/`.
3. Commit re-checks epoch, owner, state, and TTL inside `BEGIN IMMEDIATE`, then `os.replace()`.
4. Expired claims return to `queued` (or `escalated` after `max_retries`) and a new claim receives a higher epoch.

## Staleness

An artifact is stale when an input hash no longer matches, an input is missing, or an `external_ref` TTL has elapsed. `freshness: "pinned"` opts the artifact out of hash and TTL invalidation. A pinned input also does not cascade into dependents.

## Waivers

A waiver matches exactly `(run_id, artifact_id, check_id)`. Matching failures become `waived`. Unmatched failures still fail.

## Graph rules

- Forward edges must be acyclic.
- Revision edges may cycle and must declare `max_rounds` and `escalate_to`.
- Barriers join `wait_for` nodes and may be bypassed by a signed `human_override`.
- `for_each` expands one parent into N child deliverables.
- Irreversible actions use `ready_for_human`.

## Override signature

v1 signatures are SHA-256 of the canonical override fields (`barrier_id`, `approved_by`, `reason`, `created_at`, `run_id`). They are tamper-evident content hashes, not PKI.
