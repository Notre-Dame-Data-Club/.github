#!/usr/bin/env python3
"""Rebuild the Projects section of profile/README.md from the organization's repositories.

Each run picks FEATURED projects at random (preferring ones not shown last time,
always including pinned ones) and renders them as cards between
<!-- PROJECTS:START --> and <!-- PROJECTS:END -->.

Inputs, highest priority first:
  1. projects.json at the repository root ("projects" per repo, "badges" registry)
  2. Repository topics (semester, partner-*, tool names, hide-from-profile)
  3. Repository fields on GitHub (description, language, website)

See scripts/README.md for every option. Uses only the Python standard library.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import urllib.parse
import urllib.request
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "profile" / "README.md"
CONFIG = ROOT / "projects.json"

START = "<!-- PROJECTS:START -->"
END = "<!-- PROJECTS:END -->"
SHOWN_RE = re.compile(r"<!-- shown: (.*?) -->")

# Look and feel
NAVY, GOLD = "082836", "BA8A00"
FEATURED = 3          # projects shown per run
COLUMNS = 3           # cards per row
MAX_DESC = 200        # longer descriptions are cut at a word boundary
BADGE_STYLE = "flat-square"     # meta, stack and extra badges
BUTTON_STYLE = "for-the-badge"  # repository / website / custom link buttons

# Repository rules
EXCLUDE = {".github"}
HIDE_TOPIC = "hide-from-profile"
PARTNER_PREFIX = "partner-"
TERM_ORDER = {"winter": 0, "spring": 1, "summer": 2, "fall": 3}
SEMESTER_RE = re.compile(r"^(winter|spring|summer|fall)[- ](\d{4})$")

# Built-in badge registry. Add more here or under "badges" in projects.json.
# Anything not listed still renders: the name becomes the label and its
# Simple Icons logo is guessed (https://simpleicons.org).
BUILTIN_BADGES = {
    "Python": {"color": "3776AB", "logo": "python"},
    "R": {"color": "276DC3", "logo": "r"},
    "SQL": {"color": "4479A1", "logo": ""},
    "SQLite": {"color": "003B57", "logo": "sqlite"},
    "PostgreSQL": {"color": "4169E1", "logo": "postgresql"},
    "pandas": {"color": "150458", "logo": "pandas"},
    "NumPy": {"color": "013243", "logo": "numpy"},
    "Polars": {"color": "CD792C", "logo": "polars"},
    "scikit-learn": {"color": "F7931E", "logo": "scikitlearn"},
    "PyTorch": {"color": "EE4C2C", "logo": "pytorch"},
    "TensorFlow": {"color": "FF6F00", "logo": "tensorflow"},
    "Transformers": {"color": "FFD21E", "logo": "huggingface", "logoColor": "black"},
    "Hugging Face": {"color": "FFD21E", "logo": "huggingface", "logoColor": "black"},
    "Ollama": {"color": "000000", "logo": "ollama"},
    "Gemini": {"color": "8E75B2", "logo": "googlegemini"},
    "OpenAI": {"color": "412991", "logo": "openai"},
    "LangChain": {"color": "1C3C3C", "logo": "langchain"},
    "FastAPI": {"color": "009688", "logo": "fastapi"},
    "Flask": {"color": "000000", "logo": "flask"},
    "Streamlit": {"color": "FF4B4B", "logo": "streamlit"},
    "Next.js": {"color": "000000", "logo": "nextdotjs"},
    "React": {"color": "20232A", "logo": "react", "logoColor": "61DAFB"},
    "TypeScript": {"color": "3178C6", "logo": "typescript"},
    "JavaScript": {"color": "F7DF1E", "logo": "javascript", "logoColor": "black"},
    "Jupyter": {"color": "F37626", "logo": "jupyter", "aliases": ["Jupyter Notebook"]},
    "Google Colab": {"color": "F9AB00", "logo": "googlecolab", "logoColor": "black", "aliases": ["Colab"]},
    "Tableau": {"color": "E97627", "logo": "tableau"},
    "Power BI": {"color": "F2C811", "logo": "powerbi", "logoColor": "black"},
    "Excel": {"color": "217346", "logo": "microsoftexcel", "aliases": ["Microsoft Excel"]},
    "Docker": {"color": "2496ED", "logo": "docker"},
    "AWS": {"color": "232F3E", "logo": "amazonwebservices"},
    "Kaggle": {"color": "20BEFF", "logo": "kaggle"},
    "Palantir": {"color": "101113", "logo": "palantir"},
}


# ---------------------------------------------------------------- helpers

def norm(name: str) -> str:
    """Matching key: 'Next.js', 'nextjs' and 'NEXT-JS' all become 'nextjs'."""
    return re.sub(r"[^a-z0-9+#]", "", name.lower())


def icon_slug(name: str) -> str:
    """Best-guess Simple Icons slug for a name; shields.io ignores unknown logos."""
    s = name.lower().replace("+", "plus").replace(".", "dot").replace("#", "sharp").replace("&", "and")
    return re.sub(r"[^a-z0-9]", "", s)


def shield_text(text: str) -> str:
    return urllib.parse.quote(str(text).replace("-", "--").replace("_", "__"), safe="")


def shields_url(label, message=None, color=NAVY, *, style=BADGE_STYLE,
                label_color=None, logo=None, logo_color="white") -> str:
    path = f"{shield_text(label)}-{shield_text(message)}-{color}" if message else f"{shield_text(label)}-{color}"
    params = {"style": style}
    if logo:
        params.update(logo=logo, logoColor=logo_color)
    if label_color:
        params["labelColor"] = label_color
    return f"https://img.shields.io/badge/{path}?{urllib.parse.urlencode(params)}"


def build_registry(user_badges: dict) -> dict:
    registry = {}
    for source in (BUILTIN_BADGES, user_badges):
        for label, spec in source.items():
            spec = {"label": label, **spec}
            for alias in [label, *spec.get("aliases", [])]:
                registry[norm(alias)] = spec
    return registry


def resolve_badge(spec, registry: dict, *, style=BADGE_STYLE, color=NAVY) -> dict:
    """Turn a badge spec (string or object) into {"src", "alt", "url"}."""
    if isinstance(spec, str):
        spec = {"name": spec}
    if spec.get("src"):  # any image URL: dynamic shields, Kaggle, Hugging Face...
        return {"src": spec["src"], "alt": spec.get("alt") or spec.get("label") or "badge", "url": spec.get("url")}

    name = spec.get("name") or spec.get("label")
    if not name:
        raise ValueError(f"Badge needs a name, label or src: {spec}")
    base = registry.get(norm(name), {})
    merged = {**base, **{k: v for k, v in spec.items() if k != "name"}}
    label = merged.get("label") or name
    logo = (merged.get("logo") or None) if "logo" in merged else icon_slug(label)
    message = merged.get("message")
    return {
        "src": shields_url(label, message, merged.get("color", color),
                           style=merged.get("style", style), label_color=merged.get("labelColor"),
                           logo=logo, logo_color=merged.get("logoColor", "white")),
        "alt": f"{label} {message}" if message else label,
        "url": merged.get("url"),
    }


def img(badge: dict) -> str:
    tag = f'<img alt="{escape(badge["alt"])}" src="{escape(badge["src"])}">'
    return f'<a href="{escape(badge["url"])}">{tag}</a>' if badge.get("url") else tag


def parse_semester(text: str | None) -> tuple[int, int] | None:
    m = SEMESTER_RE.match((text or "").strip().lower())
    return (int(m.group(2)), TERM_ORDER[m.group(1)]) if m else None


def semester_label(key) -> str | None:
    if not key:
        return None
    term = next(t for t, order in TERM_ORDER.items() if order == key[1])
    return f"{term.title()} {key[0]}"


def shorten(text: str, limit: int = MAX_DESC) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",.;:") + "…"


# ---------------------------------------------------------------- data

def fetch_repos(org: str, token: str | None) -> list[dict]:
    repos, page = [], 1
    while True:
        req = urllib.request.Request(
            f"https://api.github.com/orgs/{org}/repos?type=public&per_page=100&page={page}",
            headers={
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


def load_config() -> tuple[dict, dict]:
    if not CONFIG.exists():
        return {}, {}
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    projects = cfg.get("projects", {})
    badges = cfg.get("badges", {})
    strip = lambda d: {k: v for k, v in d.items() if not k.startswith("_")}
    return strip(projects), strip(badges)


def build_project(repo: dict, o: dict, registry: dict) -> dict | None:
    name = repo["name"]
    topics = [t.lower() for t in repo.get("topics") or []]
    if (name in EXCLUDE or HIDE_TOPIC in topics or repo.get("private")
            or repo.get("archived") or o.get("hide")):
        return None

    semester = parse_semester(o.get("semester")) or next(
        (s for s in map(parse_semester, topics) if s), None)

    partner = o.get("partner")
    if partner is None:
        tag = next((t for t in topics if t.startswith(PARTNER_PREFIX)), None)
        partner = tag[len(PARTNER_PREFIX):].replace("-", " ").title() if tag else None

    stack = o.get("stack")
    if stack is None:
        stack = [registry[norm(t)]["label"] for t in topics if norm(t) in registry]
        if not stack and repo.get("language"):
            stack = [repo["language"]]

    links = list(o.get("links", []))
    if repo.get("homepage") and not any(l.get("url") == repo["homepage"] for l in links):
        links.insert(0, {"label": "Website", "url": repo["homepage"], "logo": "googlechrome"})

    image = o.get("image")
    if image == "opengraph":
        owner_repo = urllib.parse.urlparse(repo["html_url"]).path.strip("/")
        image = f"https://opengraph.githubassets.com/1/{owner_repo}"

    return {
        "repo": name,
        "url": repo["html_url"],
        "title": o.get("title") or name,
        "description": o.get("description") or repo.get("description") or "No description yet.",
        "partner": partner,
        "partner_logo": o.get("partner_logo"),
        "semester": semester,
        "stack": stack,
        "badges": o.get("badges", []),
        "links": links,
        "image": image,
        "pin": bool(o.get("pin")),
        "pushed_at": repo.get("pushed_at") or "",
    }


def display_order(projects: list[dict]) -> list[dict]:
    out = sorted(projects, key=lambda p: p["pushed_at"], reverse=True)
    return sorted(out, key=lambda p: p["semester"] or (0, 0), reverse=True)


def pick(projects: list[dict], count: int, previous: set[str], rng: random.Random) -> list[dict]:
    pinned = [p for p in projects if p["pin"]][:count]
    rest = [p for p in projects if not p["pin"]]
    need = count - len(pinned)
    fresh = [p for p in rest if p["repo"] not in previous]
    stale = [p for p in rest if p["repo"] in previous]
    chosen = rng.sample(fresh, min(need, len(fresh)))
    chosen += rng.sample(stale, min(need - len(chosen), len(stale)))
    return display_order(pinned + chosen)


# ---------------------------------------------------------------- rendering

def render_card(p: dict, org: str, registry: dict) -> str:
    sem = semester_label(p["semester"])
    label = p["partner"] or ("Club Project" if sem else None)
    meta = []
    if label:
        meta.append(img({"alt": f"{label}, {sem}" if sem else label,
                         "src": shields_url(label, sem, NAVY if sem else GOLD,
                                            label_color=GOLD if sem else None,
                                            logo=p["partner_logo"]),
                         "url": None}))
    meta.append(img({"alt": "Last commit", "url": None,
                     "src": f"https://img.shields.io/github/last-commit/{org}/{p['repo']}"
                            f"?style={BADGE_STYLE}&label=updated&color={NAVY}&labelColor={GOLD}"}))

    tags = [img(resolve_badge(s, registry)) for s in p["stack"]]
    tags += [img(resolve_badge(b, registry)) for b in p["badges"]]

    buttons = [img(resolve_badge({"label": "Repository", "logo": "github", "url": p["url"]},
                                 registry, style=BUTTON_STYLE, color=NAVY))]
    buttons += [img(resolve_badge(l, registry, style=BUTTON_STYLE, color=GOLD)) for l in p["links"]]

    parts = [f'<td width="{100 // COLUMNS}%" valign="top">']
    if p["image"]:
        parts.append(f'<a href="{escape(p["url"])}"><img src="{escape(p["image"])}" '
                     f'alt="{escape(p["title"])}" width="100%"></a>')
    parts += [
        f'<h3 align="center"><a href="{escape(p["url"])}">{escape(p["title"])}</a></h3>',
        f'<p align="center">{" ".join(meta)}</p>',
        f'<p>{escape(shorten(p["description"]))}</p>',
    ]
    if tags:
        parts.append(f'<p align="center">{" ".join(tags)}</p>')
    parts.append(f'<p align="center">{" ".join(buttons)}</p>')
    parts.append("</td>")
    return "\n".join(parts)


def render(chosen: list[dict], everything: list[dict], org: str, registry: dict) -> str:
    if not chosen:
        return "<p align=\"center\"><i>Projects coming soon.</i></p>"
    rows = []
    for i in range(0, len(chosen), COLUMNS):
        cells = "\n".join(render_card(p, org, registry) for p in chosen[i:i + COLUMNS])
        rows.append(f"<tr>\n{cells}\n</tr>")
    out = ["<table>", *rows, "</table>"]

    browse = f'<a href="https://github.com/orgs/{org}/repositories">Browse all repositories →</a>'
    if len(everything) > len(chosen):
        index = " · ".join(f'<a href="{escape(p["url"])}">{escape(p["title"])}</a>'
                           for p in display_order(everything))
        out.append(f'<p align="center"><sub><b>All projects:</b> {index}</sub></p>')
        out.append(f'<p align="center"><sub>Showing {len(chosen)} of {len(everything)} projects, '
                   f'picked at random every day · {browse}</sub></p>')
    else:
        out.append(f'<p align="center"><sub>{browse}</sub></p>')
    out.append(f"<!-- shown: {','.join(p['repo'] for p in chosen)} -->")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--org", default=os.environ.get("GITHUB_REPOSITORY_OWNER", "Notre-Dame-Data-Club"))
    ap.add_argument("--count", type=int, default=FEATURED, help="projects to feature")
    ap.add_argument("--seed", type=int, help="fix the random pick (testing)")
    ap.add_argument("--repos-json", help="read repositories from a saved API response (testing)")
    args = ap.parse_args()

    repos = (json.loads(Path(args.repos_json).read_text()) if args.repos_json
             else fetch_repos(args.org, os.environ.get("GITHUB_TOKEN")))
    overrides, user_badges = load_config()
    registry = build_registry(user_badges)
    projects = [p for p in (build_project(r, overrides.get(r["name"], {}), registry) for r in repos) if p]

    text = README.read_text(encoding="utf-8")
    if START not in text or END not in text:
        print(f"Markers {START} / {END} not found in {README}", file=sys.stderr)
        return 1
    before, rest = text.split(START, 1)
    current, after = rest.split(END, 1)
    m = SHOWN_RE.search(current)
    previous = set(m.group(1).split(",")) if m else set()

    chosen = pick(projects, args.count, previous, random.Random(args.seed))
    new = f"{before}{START}\n{render(chosen, projects, args.org, registry)}\n{END}{after}"

    if new != text:
        README.write_text(new, encoding="utf-8")
        print(f"Featured: {', '.join(p['repo'] for p in chosen)} ({len(projects)} total)")
    else:
        print("Projects section already up to date.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
