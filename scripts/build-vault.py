#!/usr/bin/env python3
"""build-vault.py — (re)generate the Obsidian vault in Agent-Team-Vault/.

The division directories (engineering/, marketing/, ...) stay the source of
truth. This script copies every agent into the vault, adds Obsidian
properties (division, tags, and teams for an agent that is in a team) and
writes the navigation notes:

  Agent-Team-Vault/
    Home.md                  start page, links to every division and team
    Divisies/<Label>.md      one index note per division (table of agents)
    Teams/Teams.md           overview of the work teams
    Teams/<Naam>.md          one note per team: goal, agents, tools, first step
    Agents/<division>/...    the agent notes (generated copies)
    Strategie/...            copy of strategy/*.md
    Voorbeelden/...          copy of examples/*.md
    .obsidian/graph.json     graph colours per division (from divisions.json)

Teams are a second grouping, across divisions, for day-to-day work. They are
hand-edited in scripts/vault-teams.json: a "bron" sentence (where the grouping
and the tool list come from, shown on the overview and under every tool
table) and a "teams" list. Per team: id, naam, motto, doel, werkgebied,
agents ("pad" = path of the agent file from the repo root, "rol" = what the
agent does in this team; most important first), gereedschap (naam, repo,
wat), skills (naam, wat) and eerste_stap. An agent may be in several teams.
The build stops with an error if a team names a file that does not exist or
is not an agent.

Never edit the generated notes by hand: edit the source file and rerun.
Hand-written files (.obsidian/app.json, anything outside the folders above)
are left alone.

Usage:
  python3 scripts/build-vault.py          # regenerate the vault
  python3 scripts/build-vault.py --check  # exit 1 if the vault is out of date

CI (.github/workflows/check-vault.yml) runs --check and
scripts/test-build-vault.py on every pull request, so a PR that changes a
source file without rebuilding the vault fails.

Standard library only.
"""

import filecmp
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VAULT = ROOT / "Agent-Team-Vault"
# Everything this script owns inside the vault. Anything else is hand-written.
GENERATED = ["Home.md", "Divisies", "Teams", "Agents", "Strategie",
             "Voorbeelden", ".obsidian/graph.json"]
EXTRA = {"Strategie": "strategy", "Voorbeelden": "examples"}
TEAMS_JSON = ROOT / "scripts" / "vault-teams.json"
TEAM_FIELDS = ("id", "naam", "motto", "doel", "werkgebied", "agents",
               "gereedschap", "skills", "eerste_stap")
# Lists inside a team, with the fields every entry needs.
TEAM_LISTS = {"agents": ("pad", "rol"), "gereedschap": ("naam", "repo", "wat"),
              "skills": ("naam", "wat")}


def split_frontmatter(text):
    """Return (frontmatter_lines, body) or (None, text) if there is none."""
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return None, text
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return lines[1:i], "\n".join(lines[i + 1:])
    return None, text


def read_fields(fm_lines):
    """Top-level scalar fields, including folded (>) and literal (|) blocks."""
    fields, key = {}, None
    for line in fm_lines:
        m = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if m:
            key, value = m.group(1), m.group(2).strip()
            if value[:1] in (">", "|"):
                value = ""
            elif len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            fields[key] = value
        elif key and line[:1] in (" ", "\t") and line.strip():
            fields[key] = (fields[key] + " " + line.strip()).strip()
        else:
            key = None
    return fields


def cell(text):
    """Make text safe for one markdown table cell."""
    return re.sub(r"\s+", " ", text).replace("|", "\\|").strip()


def unlink_outside(src, folder):
    """Text of src with links that leave `folder` turned into plain text.

    Obsidian cannot follow a link to a file outside the vault, so
    `[text](../integrations/x.md)` becomes plain text naming the repo path.
    """
    def repl(m):
        target = (src.parent / m.group(2).split("#")[0]).resolve()
        if folder in target.parents or not target.is_relative_to(ROOT):
            return m.group(0)
        path = target.relative_to(ROOT).as_posix()
        if m.group(1).strip("`") == path:
            return f"`{path}` (in de repo)"
        return f"{m.group(1)} (`{path}` in de repo)"
    return re.sub(r"\[([^\]]+)\]\((\.\.?/[^)\s]+)\)", repl, src.read_text("utf-8"))


def teams_error(errors):
    """Stop, naming everything that is wrong in vault-teams.json."""
    name = TEAMS_JSON.relative_to(ROOT).as_posix()
    sys.exit("\n".join(f"ERROR {name}: {e}" for e in errors))


def load_teams():
    """Return (bron, teams) from vault-teams.json, or stop if it is incomplete.

    Whether every "pad" really is an agent is checked in build(), which is
    where the agent files are read.
    """
    try:
        data = json.loads(TEAMS_JSON.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        teams_error([f"cannot read the file ({exc})"])
    errors, taken = [], {"teams"}  # Teams/Teams.md is the overview note
    lists = {"teams", *TEAM_LISTS}  # fields that hold a list; the rest is text

    def complete(where, item, fields):
        """True if item has every field, as filled-in text or a filled list."""
        missing, wrong = [], []
        for f in fields:
            value = item.get(f) if isinstance(item, dict) else None
            if not value:
                missing.append(f)
            elif not isinstance(value, list if f in lists else str):
                wrong.append(f)
        if missing:
            errors.append(f"{where} has no {', '.join(missing)}")
        errors.extend(f"{where}: {f} must be "
                      + ("a list" if f in lists else "text in quotes")
                      for f in wrong)
        return not (missing or wrong)

    if complete("the file", data, ("bron", "teams")):
        for n, team in enumerate(data["teams"], 1):
            if not complete(f"team {n}", team, TEAM_FIELDS):
                continue
            where = f'team "{team["naam"]}"'
            if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", team["id"]):
                errors.append(f'{where}: id "{team["id"]}" is not a slug '
                              "(lower case letters, digits and -)")
            if re.search(r'[\\/:*?"<>|#^\[\]]', team["naam"]):
                errors.append(f"{where}: naam has a character that a note "
                              "name cannot have")
            names = {team["id"], team["naam"].lower()}
            if names & taken:
                errors.append(f"{where}: its id or naam is already in use")
            taken |= names
            for key, needed in TEAM_LISTS.items():
                for i, item in enumerate(team[key], 1):
                    complete(f"{where}, {key} {i}", item, needed)
            pads = [a["pad"] for a in team["agents"]
                    if isinstance(a, dict) and isinstance(a.get("pad"), str)]
            for pad in sorted({p for p in pads if pads.count(p) > 1}):
                errors.append(f"{where}: {pad} is listed more than once")
    if errors:
        teams_error(errors)
    return data["bron"], data["teams"]


def build(out):
    divisions = json.loads((ROOT / "divisions.json").read_text("utf-8"))["divisions"]
    bron, teams = load_teams()
    member = {}  # agent path -> names of the teams it is in
    for team in teams:
        for agent in team["agents"]:
            member.setdefault(agent["pad"], []).append(team["naam"])
    agents = {}  # agent path -> (name, wikilink target, division label)
    total = 0
    home_rows = []

    for slug, meta in divisions.items():
        label = meta["label"]
        rows = []
        for src in sorted((ROOT / slug).rglob("*.md")):
            rel = src.relative_to(ROOT)
            text = src.read_text("utf-8")
            fm, body = split_frontmatter(text)
            dest = out / "Agents" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            if fm is None:  # plain document (e.g. a README): copy as-is
                dest.write_text(text, "utf-8")
                continue
            fields = read_fields(fm)
            extra = [f'division: "{label}"']
            if "tags" not in fields:
                extra.append(f"tags: [agent, {slug}]")
            # As with tags, a teams field in the source file itself is kept.
            if rel.as_posix() in member and "teams" not in fields:
                extra.append("teams: [" + ", ".join(
                    f'"{naam}"' for naam in member[rel.as_posix()]) + "]")
            dest.write_text("\n".join(["---", *fm, *extra, "---"]) + "\n" + body, "utf-8")
            target = (Path("Agents") / rel).with_suffix("").as_posix()
            name = fields.get("name") or src.stem
            agents[rel.as_posix()] = (name, target, label)
            sub = rel.parent.relative_to(slug).as_posix()
            rows.append((sub if sub != "." else "", name, target,
                         fields.get("emoji", ""),
                         fields.get("vibe") or fields.get("description", "")))

        rows.sort(key=lambda r: (r[0], r[1].lower()))
        note = ["---", f'division: "{label}"', "tags: [divisie]", "---", "",
                f"# {label}", "",
                f"{len(rows)} agents · terug naar [[Home]]", ""]
        current = None
        for sub, name, target, emoji, vibe in rows:
            if sub != current:
                current = sub
                if sub:
                    note += ["", f"## {sub}", ""]
                note += ["| | Agent | Waarvoor |", "|---|---|---|"]
            note.append(f"| {emoji} | [[{target}\\|{cell(name)}]] | {cell(vibe)} |")
        (out / "Divisies").mkdir(parents=True, exist_ok=True)
        (out / "Divisies" / f"{label}.md").write_text("\n".join(note) + "\n", "utf-8")
        home_rows.append(f"| [[Divisies/{label}\\|{label}]] | {len(rows)} |")
        total += len(rows)

    unknown = [f'team "{team["naam"]}": {agent["pad"]} '
               + ("is not an agent (a file with frontmatter in a division "
                  "folder, path written from the repo root)"
                  if (ROOT / agent["pad"]).is_file() else "does not exist")
               for team in teams for agent in team["agents"]
               if agent["pad"] not in agents]
    if unknown:
        teams_error(unknown)

    team_rows, team_home_rows = [], []
    (out / "Teams").mkdir(parents=True, exist_ok=True)
    for team in teams:
        naam, count = team["naam"], len(team["agents"])
        note = ["---", f'team: "{naam}"', "tags: [team]", "---", "",
                f"# {naam}", "", f"*{team['motto']}*", "",
                f"{count} agents · werkgebied: {team['werkgebied']} · "
                "terug naar [[Teams/Teams|alle teams]]", "",
                "## Doel", "", team["doel"], "",
                "## Agents", "", "| Agent | Divisie | Rol |", "|---|---|---|"]
        for agent in team["agents"]:
            name, target, label = agents[agent["pad"]]
            note.append(f"| [[{target}\\|{cell(name)}]] "
                        f"| [[Divisies/{label}\\|{label}]] | {cell(agent['rol'])} |")
        note += ["", "## Gereedschap uit de lijst", "",
                 "| Naam | Repo | Wat |", "|---|---|---|"]
        note += [f"| {cell(t['naam'])} | `{cell(t['repo'])}` | {cell(t['wat'])} |"
                 for t in team["gereedschap"]]
        note += ["", bron, "", "## Skills in Claude", "",
                 "Skills en plugins voor Claude die hetzelfde soort werk doen. "
                 "Het zijn mogelijkheden: deze lijst zegt niet welke je hebt.", "",
                 "| Skill | Wat |", "|---|---|"]
        note += [f"| `{cell(s['naam'])}` | {cell(s['wat'])} |"
                 for s in team["skills"]]
        note += ["", "## Zo begin je", "", team["eerste_stap"]]
        (out / "Teams" / f"{naam}.md").write_text("\n".join(note) + "\n", "utf-8")
        link = f"[[Teams/{naam}\\|{naam}]]"
        team_rows.append(f"| {link} | {cell(team['motto'])} "
                         f"| {cell(team['werkgebied'])} | {count} |")
        team_home_rows.append(f"| {link} | {cell(team['motto'])} | {count} |")

    overview = ["# Teams", "",
                f"{len(teams)} teams · terug naar [[Home]]", "",
                "Een team is een groep agents voor één soort werk, uit "
                "verschillende divisies. Kies het team dat bij je klus past. In "
                "de teamnotitie staat wie wat doet, welk gereedschap erbij hoort "
                "en hoe je begint.", "",
                "| Team | Motto | Werkgebied | Agents |", "|---|---|---|---|",
                *team_rows, "",
                f"In de teams zitten {len(member)} van de {total} agents. Een "
                "agent kan in meer dan één team zitten. De andere agents vind je "
                "via de divisies op [[Home]].", "",
                "## Bron", "", bron, ""]
    (out / "Teams" / "Teams.md").write_text("\n".join(overview), "utf-8")

    extra_sections = []
    for folder, source in EXTRA.items():
        links = []
        for src in sorted((ROOT / source).rglob("*.md")):
            rel = src.relative_to(ROOT / source)
            dest = out / folder / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(unlink_outside(src, ROOT / source), "utf-8")
            links.append(f"- [[{(Path(folder) / rel).with_suffix('').as_posix()}"
                         f"|{rel.with_suffix('').as_posix()}]]")
        extra_sections += ["", f"## {folder}", "", *links]

    home = ["# Agent Team Vault", "",
            f"{total} agents in {len(divisions)} divisies. Voor het dagelijkse "
            f"werk zijn er {len(teams)} teams. Kies een divisie of een team, of "
            "zoek een agent met `Ctrl/Cmd + O`.",
            "",
            "## Divisies", "", "| Divisie | Agents |", "|---|---|", *home_rows, "",
            "## Teams", "",
            "Een team is een groep agents voor één soort werk. Alles op een rij: "
            "[[Teams/Teams|overzicht van de teams]].", "",
            "| Team | Motto | Agents |", "|---|---|---|", *team_home_rows,
            *extra_sections, "",
            "## Over deze vault", "",
            "De notities in `Agents/`, `Divisies/`, `Strategie/` en `Voorbeelden/` "
            "zijn gegenereerde kopieën van de bronbestanden in de repo. De "
            "notities in `Teams/` komen uit `scripts/vault-teams.json`. Pas de "
            "bron aan en draai daarna `python3 scripts/build-vault.py`; "
            "wijzigingen in deze mappen worden bij de volgende run overschreven. "
            "Eigen notities kun je veilig in een andere map zetten.", ""]
    (out / "Home.md").write_text("\n".join(home), "utf-8")

    graph = {"colorGroups": [
        {"query": f'path:"Agents/{slug}/"',
         "color": {"a": 1, "rgb": int(meta["color"].lstrip("#"), 16)}}
        for slug, meta in divisions.items()]}
    (out / ".obsidian").mkdir(exist_ok=True)
    (out / ".obsidian" / "graph.json").write_text(
        json.dumps(graph, indent=2) + "\n", "utf-8")
    return total


def same(a, b):
    """True if files/trees a and b are identical."""
    if a.is_file() and b.is_file():
        return filecmp.cmp(a, b, shallow=False)
    if not (a.is_dir() and b.is_dir()):
        return False
    cmp = filecmp.dircmp(a, b)
    if cmp.left_only or cmp.right_only or cmp.funny_files:
        return False
    return all(same(a / n, b / n) for n in cmp.common)


def main():
    check = "--check" in sys.argv[1:]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        total = build(tmp)
        stale = [g for g in GENERATED if not same(tmp / g, VAULT / g)]
        if check:
            if stale:
                print("Vault is out of date: " + ", ".join(stale))
                print("Run: python3 scripts/build-vault.py")
                return 1
            print(f"Vault is up to date ({total} agents).")
            return 0
        VAULT.mkdir(exist_ok=True)
        for g in GENERATED:
            dest = VAULT / g
            if dest.is_dir():
                shutil.rmtree(dest)
            elif dest.exists():
                dest.unlink()
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(tmp / g), str(dest))
    print(f"Built {VAULT.relative_to(ROOT)}: {total} agents.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
