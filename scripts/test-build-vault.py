#!/usr/bin/env python3
"""Behavior checks for scripts/build-vault.py.

Covers the checks that keep the Obsidian vault honest:
  - vault-teams.json validation (missing fields, wrong types, bad ids,
    note-unsafe names, duplicate teams, an agent listed twice in one team)
  - a team that names a file that is not an agent stops the build
  - --check fails on a stale vault and passes on a fresh one
  - frontmatter parsing, including folded blocks

Usage: python3 scripts/test-build-vault.py
Standard library only.
"""

import contextlib
import importlib.util
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build-vault.py"

spec = importlib.util.spec_from_file_location("build_vault", SCRIPT)
bv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bv)

REAL_TEAMS = json.loads((ROOT / "scripts" / "vault-teams.json").read_text("utf-8"))


def valid_team(**changes):
    """One complete team that passes every check, with fields overridden."""
    team = {
        "id": "test-team",
        "naam": "Testteam",
        "motto": "test het werk",
        "doel": "Een team voor de tests.",
        "werkgebied": "tests",
        "agents": [{"pad": REAL_TEAMS["teams"][0]["agents"][0]["pad"],
                    "rol": "doet mee"}],
        "gereedschap": [{"naam": "tool", "repo": "owner/repo", "wat": "iets"}],
        "skills": [{"naam": "skill", "wat": "iets"}],
        "eerste_stap": "Begin hier.",
    }
    team.update(changes)
    return team


class TeamsFileCase(unittest.TestCase):
    """Runs build-vault functions against a temporary vault-teams.json."""

    def setUp(self):
        # Inside the repo, because error messages name the file relative to
        # the repo root. The dot keeps it out of every division folder.
        self.tmp = Path(tempfile.mkdtemp(prefix=".test-build-vault-", dir=ROOT))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.original = bv.TEAMS_JSON
        bv.TEAMS_JSON = self.tmp / "vault-teams.json"
        self.addCleanup(setattr, bv, "TEAMS_JSON", self.original)

    def write(self, data):
        text = data if isinstance(data, str) else json.dumps(data)
        bv.TEAMS_JSON.write_text(text, "utf-8")

    def load_error(self, data):
        """Load the file and return the error text it stops with."""
        self.write(data)
        with self.assertRaises(SystemExit) as ctx:
            bv.load_teams()
        return str(ctx.exception.code)


class LoadTeamsTest(TeamsFileCase):
    def test_real_file_loads(self):
        bv.TEAMS_JSON = self.original
        bron, teams = bv.load_teams()
        self.assertTrue(bron)
        self.assertEqual(len(teams), len(REAL_TEAMS["teams"]))

    def test_valid_team_loads(self):
        self.write({"bron": "bron", "teams": [valid_team()]})
        bron, teams = bv.load_teams()
        self.assertEqual(bron, "bron")
        self.assertEqual(teams[0]["naam"], "Testteam")

    def test_unreadable_json(self):
        self.assertIn("cannot read the file", self.load_error("{not json"))

    def test_missing_top_level_fields(self):
        self.assertIn("the file has no bron, teams", self.load_error({}))

    def test_missing_team_field(self):
        team = valid_team()
        del team["doel"]
        self.assertIn("team 1 has no doel",
                      self.load_error({"bron": "b", "teams": [team]}))

    def test_wrong_types(self):
        error = self.load_error({"bron": "b", "teams": [
            valid_team(motto=["niet", "tekst"], agents="geen lijst")]})
        self.assertIn("motto must be text in quotes", error)
        self.assertIn("agents must be a list", error)

    def test_id_must_be_slug(self):
        self.assertIn('id "Test Team" is not a slug', self.load_error(
            {"bron": "b", "teams": [valid_team(id="Test Team")]}))

    def test_naam_must_be_note_safe(self):
        self.assertIn("naam has a character that a note name cannot have",
                      self.load_error({"bron": "b",
                                       "teams": [valid_team(naam="A/B")]}))

    def test_naam_teams_is_reserved(self):
        # Teams/Teams.md is the overview note.
        self.assertIn("already in use", self.load_error(
            {"bron": "b", "teams": [valid_team(id="x", naam="Teams")]}))

    def test_duplicate_team(self):
        error = self.load_error({"bron": "b", "teams": [
            valid_team(), valid_team(id="other", naam="testteam")]})
        self.assertIn('team "testteam": its id or naam is already in use', error)

    def test_incomplete_list_entry(self):
        error = self.load_error({"bron": "b", "teams": [
            valid_team(gereedschap=[{"naam": "tool", "wat": "iets"}])]})
        self.assertIn('team "Testteam", gereedschap 1 has no repo', error)

    def test_agent_listed_twice(self):
        agent = valid_team()["agents"][0]
        error = self.load_error({"bron": "b", "teams": [
            valid_team(agents=[agent, dict(agent, rol="nog eens")])]})
        self.assertIn(f"{agent['pad']} is listed more than once", error)

    def test_all_errors_reported_at_once(self):
        team = valid_team(id="Bad Id", naam="A:B")
        error = self.load_error({"bron": "b", "teams": [team]})
        self.assertEqual(error.count("ERROR "), 2)


class BuildTest(TeamsFileCase):
    def build_error(self, pad):
        self.write({"bron": "b", "teams": [
            valid_team(agents=[{"pad": pad, "rol": "doet mee"}])]})
        out = self.tmp / "out"
        with self.assertRaises(SystemExit) as ctx:
            bv.build(out)
        return str(ctx.exception.code)

    def test_missing_agent_file(self):
        self.assertIn("engineering/does-not-exist.md does not exist",
                      self.build_error("engineering/does-not-exist.md"))

    def test_file_that_is_not_an_agent(self):
        self.assertIn("README.md is not an agent", self.build_error("README.md"))

    def test_team_note_lists_agents(self):
        self.write({"bron": "Bronzin.", "teams": [valid_team()]})
        out = self.tmp / "out"
        total = bv.build(out)
        self.assertGreater(total, 0)
        note = (out / "Teams" / "Testteam.md").read_text("utf-8")
        self.assertIn("# Testteam", note)
        self.assertIn("doet mee", note)
        self.assertIn("Bronzin.", note)
        home = (out / "Home.md").read_text("utf-8")
        self.assertIn("[[Teams/Testteam\\|Testteam]]", home)


class CheckTest(unittest.TestCase):
    """--check compares a fresh build with a copy of the vault."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.vault = self.tmp / "vault"
        shutil.copytree(bv.VAULT, self.vault)
        self.original = bv.VAULT
        bv.VAULT = self.vault
        self.addCleanup(setattr, bv, "VAULT", self.original)

    def run_check(self):
        argv, sys.argv = sys.argv, ["build-vault.py", "--check"]
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                code = bv.main()
        finally:
            sys.argv = argv
        return code, out.getvalue()

    def test_fresh_vault_passes(self):
        code, out = self.run_check()
        self.assertEqual(code, 0, out)
        self.assertIn("Vault is up to date", out)

    def test_edited_note_fails(self):
        home = self.vault / "Home.md"
        home.write_text(home.read_text("utf-8") + "\nhandwerk\n", "utf-8")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("Vault is out of date: Home.md", out)

    def test_extra_file_in_generated_folder_fails(self):
        (self.vault / "Teams" / "Eigen notitie.md").write_text("x", "utf-8")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("Teams", out)

    def test_hand_written_file_outside_generated_folders_passes(self):
        (self.vault / "Eigen").mkdir()
        (self.vault / "Eigen" / "notitie.md").write_text("x", "utf-8")
        code, _ = self.run_check()
        self.assertEqual(code, 0)


class FrontmatterTest(unittest.TestCase):
    def test_no_frontmatter(self):
        self.assertEqual(bv.split_frontmatter("# Titel\n"), (None, "# Titel\n"))

    def test_unclosed_frontmatter(self):
        self.assertIsNone(bv.split_frontmatter("---\nname: x\n")[0])

    def test_fields(self):
        fm, body = bv.split_frontmatter(
            '---\nname: "Agent"\ndescription: >\n  twee\n  regels\n'
            "emoji: 🧪\n---\nbody")
        fields = bv.read_fields(fm)
        self.assertEqual(fields["name"], "Agent")
        self.assertEqual(fields["description"], "twee regels")
        self.assertEqual(fields["emoji"], "🧪")
        self.assertEqual(body, "body")

    def test_cell_escapes_pipes_and_newlines(self):
        self.assertEqual(bv.cell(" a |\n b "), "a \\| b")


if __name__ == "__main__":
    unittest.main(verbosity=2)
