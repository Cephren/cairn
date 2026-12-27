"""Hash staleness, pinned freshness, external_ref, and detached_media receipts."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cairn.artifacts import (
    check_detached_media_before_cleanup,
    check_staleness,
    content_digest,
    write_artifact,
)
from cairn.hashing import sha256_file
from tests.helpers import make_project, temp_dir


class ArtifactStalenessTests(unittest.TestCase):
    def test_hash_mismatch_marks_downstream_stale(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            notes_hash = content_digest(
                {
                    "id": "notes",
                    "kind": "note",
                    "body": "The cairn marks the pass.",
                }
            )
            brief = {
                "id": "brief",
                "kind": "brief",
                "schema_version": "1",
                "run_id": "r1",
                "produced_by": "researcher",
                "input_hashes": {"notes": notes_hash},
                "status": "ready",
                "body": "Brief citing the cairn.",
            }
            write_artifact(project, brief)
            self.assertEqual(check_staleness(project), [])

            write_artifact(
                project,
                {
                    "id": "notes",
                    "kind": "note",
                    "schema_version": "1",
                    "run_id": "seed",
                    "produced_by": "researcher",
                    "input_hashes": {},
                    "status": "ready",
                    "body": "The cairn marks the pass. Water is closed.",
                },
            )
            findings = check_staleness(project)
            self.assertTrue(any(f["artifact_id"] == "brief" and f["reason"] == "input_hash_mismatch" for f in findings))

    def test_freshness_pinned_opts_out_of_cascade(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            notes_hash = content_digest({"kind": "note", "body": "The cairn marks the pass."})
            write_artifact(
                project,
                {
                    "id": "brief",
                    "kind": "brief",
                    "schema_version": "1",
                    "run_id": "r1",
                    "produced_by": "researcher",
                    "input_hashes": {"notes": notes_hash},
                    "status": "ready",
                    "freshness": "pinned",
                    "body": "Pinned brief.",
                },
            )
            write_artifact(
                project,
                {
                    "id": "notes",
                    "kind": "note",
                    "schema_version": "1",
                    "run_id": "seed",
                    "produced_by": "researcher",
                    "input_hashes": {},
                    "status": "ready",
                    "body": "Edited notes.",
                },
            )
            findings = check_staleness(project)
            self.assertFalse(any(f["artifact_id"] == "brief" for f in findings))

    def test_external_ref_ttl(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            observed = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
            write_artifact(
                project,
                {
                    "id": "api-snap",
                    "kind": "external_ref",
                    "schema_version": "1",
                    "run_id": "r1",
                    "produced_by": "researcher",
                    "input_hashes": {},
                    "status": "ready",
                    "uri": "cairn://live/api",
                    "observed_at": observed.isoformat().replace("+00:00", "Z"),
                    "etag_or_sha256": "abc123",
                    "ttl_seconds": 60,
                },
            )
            fresh = check_staleness(project, now=observed + timedelta(seconds=30))
            self.assertFalse(any(f["artifact_id"] == "api-snap" for f in fresh))
            stale = check_staleness(project, now=observed + timedelta(seconds=61))
            self.assertTrue(any(f["reason"] == "external_ref_ttl" for f in stale))

    def test_detached_media_receipt_survives_local_cleanup(self):
        with temp_dir() as tmp:
            project = make_project(Path(tmp))
            media = project.root / "cover.bin"
            media.write_bytes(b"media-bytes")
            receipt = {
                "id": "cover",
                "kind": "detached_media",
                "schema_version": "1",
                "run_id": "r1",
                "produced_by": "researcher",
                "input_hashes": {},
                "status": "ready",
                "remote_uri": "cairn://media/cover.bin",
                "byte_size": media.stat().st_size,
                "sha256": sha256_file(media),
                "local_path": "cover.bin",
            }
            write_artifact(project, receipt)
            check_detached_media_before_cleanup(project, receipt)
            media.unlink()
            loaded = check_staleness(project)
            self.assertEqual(loaded, [])
            from cairn.artifacts import load_artifact

            kept = load_artifact(project, "cover")
            self.assertEqual(kept["sha256"], receipt["sha256"])
            self.assertFalse(media.exists())


if __name__ == "__main__":
    unittest.main()
