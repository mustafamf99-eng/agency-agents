#!/usr/bin/env python3
"""build-vault.py — (re)generate the Obsidian vault in Agent-Team-Vault/.

The division directories (engineering/, marketing/, ...) stay the source of
truth. This script copies every agent into the vault, adds two Obsidian
properties (division, tags) and writes the navigation notes:

  Agent-Team-Vault/
    Home.md                  start page, links to every division
    Divisies/<Label>.md      one index note per division (table of agents)
    Agents/<division>/...    the agent notes (generated copies)
    Strategie/...            copy of strategy/*.md
    Voorbeelden/...          copy of examples/*.md
    .obsidian/graph.json     graph colours per division (from divisions.json)

Never edit the generated notes by hand: edit the source file and rerun.
Hand-written files (.obsidian/app.json, anything outside the folders above)
are left alone.

Usage:
  python3 scripts/build-vault.py          # regenerate the vault
  python3 scripts/build-vault.py --check  # exit 1 if the vault is out of date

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
GENERATED = ["Home.md", "Divisies", "Agents", "Strategie", "Voorbeelden",
             ".obsidian/graph.json"]
EXTRA = {"Strategie": "strategy", "Voorbeelden": "examples"}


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


def build(out):
    divisions = json.loads((ROOT / "divisions.json").read_text("utf-8"))["divisions"]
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
            dest.write_text("\n".join(["---", *fm, *extra, "---"]) + "\n" + body, "utf-8")
            target = (Path("Agents") / rel).with_suffix("").as_posix()
            name = fields.get("name") or src.stem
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
            f"{total} agents in {len(divisions)} divisies. Kies een divisie, "
            "of zoek een agent met `Ctrl/Cmd + O`.", "",
            "## Divisies", "", "| Divisie | Agents |", "|---|---|", *home_rows,
            *extra_sections, "",
            "## Over deze vault", "",
            "De notities in `Agents/`, `Divisies/`, `Strategie/` en `Voorbeelden/` "
            "zijn gegenereerde kopieën van de bronbestanden in de repo. Pas de bron "
            "aan en draai daarna `python3 scripts/build-vault.py`; wijzigingen in "
            "deze mappen worden bij de volgende run overschreven. Eigen notities "
            "kun je veilig in een andere map zetten.", ""]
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
