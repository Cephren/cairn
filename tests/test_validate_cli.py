"""Root validation, CLI smoke, and example runners."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

from cairn.project import Project
from cairn.validate import validate_project
from tests.helpers import REPO, copy_example, temp_dir


class ValidateCliTests(unittest.TestCase):
    def test_root_project_validates(self):
        project = Project(REPO)
        errors = validate_project(project, write_agents=True)
        self.assertEqual(errors, [])
        agents = (REPO / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("L0 routing index", agents)

    def test_cli_validate(self):
        proc = subprocess.run(
            [sys.executable, "-m", "cairn", "validate"],
            cwd=str(REPO),
            text=True,
            capture_output=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("PASS", proc.stdout)

    def test_solo_research_example(self):
        proc = subprocess.run(
            [sys.executable, str(REPO / "examples" / "solo-research" / "run.py")],
            cwd=str(REPO),
            text=True,
            capture_output=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("PASS", proc.stdout)

    def test_multi_agent_publishing_example(self):
        proc = subprocess.run(
            [sys.executable, str(REPO / "examples" / "multi-agent-publishing" / "run.py")],
            cwd=str(REPO),
            text=True,
            capture_output=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("PASS", proc.stdout)

    def test_numbered_role_prefix_rejected(self):
        with temp_dir() as tmp:
            root = copy_example("solo-research", Path(tmp))
            numbered = root / "roles" / "01_researcher"
            (root / "roles" / "researcher").rename(numbered)
            project = Project(root)
            errors = validate_project(project, write_agents=False)
            self.assertTrue(any("numbered prefix" in e or "kebab-case" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
