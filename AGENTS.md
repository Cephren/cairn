# cairn — L0 routing index

Structural enforcement over prose obedience. Load only the slice for your claim.

## Roles
- `implementer`: Implement Cairn runtime, CLI, examples, and tests from the spec.
- `reviewer`: Review irreversible merges and human-gated verdicts.
- `specifier`: Write Cairn contracts, topology, and schemas that machines can enforce.

## Topology
- `specify` (role)
- `implement` (role)
- `review` (ready_for_human)
- specify -> implement [forward]
- implement -> review [forward]
- review -> implement [revision] max_rounds=2 escalate_to=human

## Commands
- `python3 -m cairn validate`
- `python3 -m cairn slice --role <slug> --task <id> --run <run-id>`
- `python3 -m cairn verify --run <run-id>`
- `python3 -m cairn graph --run <run-id>`

Do not freelance outside `allowed_write_globs`. Gates decide pass/fail.
