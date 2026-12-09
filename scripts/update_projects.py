#!/usr/bin/env python3
"""Rebuild the Projects section of profile/README.md from the organization's repositories.

Every public repository in the organization becomes a project card, except this
.github repo and any repository tagged with the topic `hide-from-profile`.

Where card details come from, highest priority first:
  1. projects.json at the repository root (optional, per repo name)
  2. Repository topics:
       spring-2026 / fall-2026 / summer-2026 / winter-2026  -> semester badge
       partner-aunalytics                                   -> partner badge ("Aunalytics")
       python, pytorch, fastapi, ...                        -> stack badges (see BADGES)
  3. Repository fields on GitHub (description, primary language)

Only the text between <!-- PROJECTS:START --> and <!-- PROJECTS:END --> is replaced.
Uses only the Python standard library.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "profile" / "README.md"
OVERRIDES = ROOT / "projects.json"

START = "<!-- PROJECTS:START -->"
END = "<!-- PROJECTS:END -->"

NAVY, GOLD = "082836", "BA8A00"
COLUMNS = 3
EXCLUDE = {".github"}
HIDE_TOPIC = "hide-from-profile"
PARTNER_PREFIX = "partner-"
TERM_ORDER = {"winter": 0, "spring": 1, "summer": 2, "fall": 3}
SEMESTER_RE = re.compile(r"^(winter|spring|summer|fall)-(\d{4})$")

# Stack badges: key (lowercase topic or name) -> (label, color, simple-icons logo, logo color)
BADGES = {
    "python": ("Python", "3776AB", "python", "white"),
    "r": ("R", "276DC3", "r", "white"),
    "sql": ("SQL", "4479A1", "", "white"),
    "sqlite": ("SQLite", "003B57", "sqlite", "white"),
    "pandas": ("pandas", "150458", "pandas", "white"),
    "numpy": ("NumPy", "013243", "numpy", "white"),
    "scikit-learn": ("scikit-learn", "F7931E", "scikitlearn", "white"),
    "pytorch": ("PyTorch", "EE4C2C", "pytorch", "white"),
    "tensorflow": ("TensorFlow", "FF6F00", "tensorflow", "white"),
    "transformers": ("Transformers", "FFD21E", "huggingface", "black"),
    "huggingface": ("Hugging Face", "FFD21E", "huggingface", "black"),
    "ollama": ("Ollama", "000000", "ollama", "white"),
    "fastapi": ("FastAPI", "009688", "fastapi", "white"),
    "flask": ("Flask", "000000", "flask", "white"),
    "nextjs": ("Next.js", "000000", "nextdotjs", "white"),
    "next.js": ("Next.js", "000000", "nextdotjs", "white"),
    "react": ("React", "20232A", "react", "61DAFB"),
    "typescript": ("TypeScript", "3178C6", "typescript", "white"),
    "javascript": ("JavaScript", "F7DF1E", "javascript", "black"),
    "jupyter": ("Jupyter", "F37626", "jupyter", "white"),
    "jupyter notebook": ("Jupyter", "F37626", "jupyter", "white"),
    "tableau": ("Tableau", "E97627", "tableau", "white"),
    "powerbi": ("Power BI", "F2C811", "powerbi", "black"),
    "docker": ("Docker", "2496ED", "docker", "white"),
    "streamlit": ("Streamlit", "FF4B4B", "streamlit", "white"),
}


def shield(text: str) -> str:
    """Escape text for a shields.io static badge path segment."""
    return urllib.parse.quote(text.replace("-", "--").replace("_", "__"), safe="")


def fetch_repos(org: str, token: str | None) -> list[dict]:
    repos, page = [], 1
    while True:
        url = f"https://api.github.com/orgs/{org}/repos?type=public&per_page=100&page={page}"
        req = urllib.request.Request(url, headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "profile-projects-updater",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        })
        with urllib.request.urlopen(req, timeout=30) as resp:
            batch = json.load(resp)
        if not batch:
            return repos
        repos.extend(batch)
        page += 1


def parse_semester(topics: list[str]) -> tuple[int, int] | None:
    for t in topics:
        m = SEMESTER_RE.match(t)
        if m:
            return int(m.group(2)), TERM_ORDER[m.group(1)]
    return None


def semester_label(key: tuple[int, int] | None) -> str | None:
    if not key:
        return None
    term = next(name for name, order in TERM_ORDER.items() if order == key[1])
    return f"{term.title()} {key[0]}"


def parse_semester_text(text: str) -> tuple[int, int] | None:
    return parse_semester([text.strip().lower().replace(" ", "-")])


def build_project(repo: dict, overrides: dict) -> dict | None:
    name = repo["name"]
    topics = [t.lower() for t in repo.get("topics") or []]
    if name in EXCLUDE or HIDE_TOPIC in topics or repo.get("private") or repo.get("archived"):
        return None
    o = overrides.get(name, {})
    if o.get("hide"):
        return None

    semester = parse_semester_text(o["semester"]) if o.get("semester") else parse_semester(topics)
    partner = o.get("partner")
    if partner is None:
        tag = next((t for t in topics if t.startswith(PARTNER_PREFIX)), None)
        partner = tag[len(PARTNER_PREFIX):].replace("-", " ").title() if tag else None

    stack = o.get("stack")
    if stack is None:
        stack = [t for t in topics if t in BADGES]
        if not stack and repo.get("language"):
            stack = [repo["language"]]

    return {
        "repo": name,
        "url": repo["html_url"],
        "title": o.get("title") or name,
        "description": o.get("description") or repo.get("description") or "No description yet.",
        "link": o.get("link"),  # optional extra link: {"text": ..., "url": ...}
        "partner": partner,
        "semester": semester,
        "stack": stack,
        "pushed_at": repo.get("pushed_at") or "",
    }


def stack_badge(name: str) -> str:
    label, color, logo, logo_color = BADGES.get(name.lower(), (name, NAVY, "", "white"))
    params = f"style=flat&logo={logo}&logoColor={logo_color}" if logo else "style=flat"
    return (f'<img alt="{escape(label)}" '
            f'src="https://img.shields.io/badge/{shield(label)}-{color}?{params}">')


def render_card(p: dict, org: str) -> str:
    badges = []
    sem = semester_label(p["semester"])
    label = p["partner"] or ("Club Project" if sem else None)
    if label and sem:
        badges.append(f'<img alt="{escape(label)}, {sem}" src="https://img.shields.io/badge/'
                      f'{shield(label)}-{shield(sem)}-{NAVY}?style=flat&labelColor={GOLD}">')
    elif label:
        badges.append(f'<img alt="{escape(label)}" src="https://img.shields.io/badge/'
                      f'{shield(label)}-{GOLD}?style=flat">')
    badges.append(f'<img alt="Last commit" src="https://img.shields.io/github/last-commit/'
                  f'{org}/{p["repo"]}?style=flat&label=updated&color={NAVY}&labelColor={GOLD}">')

    desc = escape(p["description"])
    if p["link"]:
        desc += f' <a href="{escape(p["link"]["url"])}">{escape(p["link"]["text"])}</a>'

    lines = [
        f'<td width="{100 // COLUMNS}%" valign="top">',
        f'<h3 align="center"><a href="{p["url"]}">{escape(p["title"])}</a></h3>',
        f'<p align="center">{" ".join(badges)}</p>',
        f"<p>{desc}</p>",
    ]
    if p["stack"]:
        lines.append('<p align="center">\n' + "\n".join(stack_badge(s) for s in p["stack"]) + "\n</p>")
    lines.append("</td>")
    return "\n".join(lines)


def render(projects: list[dict], org: str) -> str:
    if not projects:
        return "<p>No projects yet.</p>"
    rows = []
    for i in range(0, len(projects), COLUMNS):
        cells = "\n".join(render_card(p, org) for p in projects[i:i + COLUMNS])
        rows.append(f"<tr>\n{cells}\n</tr>")
    return "<table>\n" + "\n".join(rows) + "\n</table>"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--org", default=os.environ.get("GITHUB_REPOSITORY_OWNER", "Notre-Dame-Data-Club"))
    ap.add_argument("--repos-json", help="read repositories from a saved API response instead of GitHub (testing)")
    args = ap.parse_args()

    if args.repos_json:
        repos = json.loads(Path(args.repos_json).read_text())
    else:
        repos = fetch_repos(args.org, os.environ.get("GITHUB_TOKEN"))

    overrides = json.loads(OVERRIDES.read_text()) if OVERRIDES.exists() else {}
    overrides = {k: v for k, v in overrides.items() if not k.startswith("_")}
    projects = [p for p in (build_project(r, overrides) for r in repos) if p]
    # Newest semester first; projects without a semester go last; ties broken by latest push.
    projects.sort(key=lambda p: p["pushed_at"], reverse=True)
    projects.sort(key=lambda p: p["semester"] or (0, 0), reverse=True)

    text = README.read_text(encoding="utf-8")
    if START not in text or END not in text:
        print(f"Markers {START} / {END} not found in {README}", file=sys.stderr)
        return 1
    before, rest = text.split(START, 1)
    _, after = rest.split(END, 1)
    new = f"{before}{START}\n{render(projects, args.org)}\n{END}{after}"

    if new != text:
        README.write_text(new, encoding="utf-8")
        print(f"Updated {README.relative_to(ROOT)} with {len(projects)} project(s).")
    else:
        print("Projects section already up to date.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
