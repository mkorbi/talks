"""Check the skills in skills/ against the Agent Skills specification
(https://agentskills.io/specification): a folder per skill with a SKILL.md
whose YAML frontmatter has

  name         1-64 lowercase letters, digits and hyphens, no leading,
               trailing or double hyphen, equal to the folder name
  description  1-1024 characters, says what the skill does and when to use it
  license, compatibility (max 500), metadata (string map), allowed-tools: optional

and a body of instructions (the spec recommends under 500 lines).
The reference validator does the same: uvx skills-ref validate skills/<name>
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
KNOWN = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}


def check(skill: Path) -> list[str]:
    errors = []
    md = skill / "SKILL.md"
    if not md.is_file():
        return [f"{skill.name}: no SKILL.md"]
    text = md.read_text()
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    if not match:
        return [f"{skill.name}: SKILL.md does not start with YAML frontmatter"]
    meta, body = yaml.safe_load(match.group(1)) or {}, match.group(2)
    name, description = str(meta.get("name", "")), str(meta.get("description", ""))
    if not NAME.match(name) or len(name) > 64:
        errors.append(f"{skill.name}: name {name!r} is not 1-64 lowercase letters, digits and single hyphens")
    if name != skill.name:
        errors.append(f"{skill.name}: name {name!r} differs from the folder name")
    if not 1 <= len(description) <= 1024:
        errors.append(f"{skill.name}: description must have 1-1024 characters, has {len(description)}")
    if len(str(meta.get("compatibility", ""))) > 500:
        errors.append(f"{skill.name}: compatibility longer than 500 characters")
    if "metadata" in meta and not all(isinstance(v, str) for v in (meta["metadata"] or {}).values()):
        errors.append(f"{skill.name}: metadata values must be strings")
    if unknown := set(meta) - KNOWN:
        errors.append(f"{skill.name}: unknown frontmatter fields {sorted(unknown)}")
    if not body.strip():
        errors.append(f"{skill.name}: no instructions after the frontmatter")
    if body.count("\n") > 500:
        errors.append(f"{skill.name}: body has more than 500 lines (move detail to references/)")
    return errors


def main() -> None:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else "skills")
    failures = 0
    for skill in sorted(p for p in root.iterdir() if p.is_dir()):
        errors = check(skill)
        failures += len(errors)
        print("\n".join(f"ERR {e}" for e in errors) if errors else f" ok  {skill.name}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
