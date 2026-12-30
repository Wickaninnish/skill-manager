"""Render the bilingual project site into build/pages/skill-manager with Python 3.11+."""

from __future__ import annotations

import json
import shutil
import tomllib
from pathlib import Path
from string import Template

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "site"
DEST = ROOT / "build/pages/skill-manager"
URL = "https://wickaninnish.github.io/skill-manager/"
REPO = "https://github.com/Wickaninnish/skill-manager"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))["tool"]["poetry"][
    "version"
]
ARCHIVE = f"SkillManager-{VERSION}-windows-x64.zip"
RELEASE = f"{REPO}/releases/tag/v{VERSION}"
DOWNLOAD = f"{REPO}/releases/download/v{VERSION}/{ARCHIVE}"
ASSETS = (
    "site.css",
    "site.js",
    "connections.svg",
    "brands/LICENSE.txt",
    "brands/github.svg",
    "brands/codex-color.svg",
    "brands/claudecode-color.svg",
    "brands/opencode.svg",
    "brands/qoder-color.svg",
)
IMAGES = (
    "logo",
    "library",
    "health",
    "project",
    "performance",
    "team-review",
    "review",
    "outcomes",
)
ROUTES = {
    "home": "",
    "codex": "guides/codex-skills/",
    "workflow": "guides/skill-workflow/",
}
LANGS = {"zh": ("zh-Hans", "zh_CN", ""), "en": ("en", "en_US", "en/")}


def render(template: str, **values: str) -> str:
    return Template((SOURCE / template).read_text(encoding="utf8")).substitute(values)


def save(relative: str, body: str) -> None:
    target = DEST / relative
    target.parent.mkdir(exist_ok=True, parents=True)
    target.write_text(body.rstrip() + "\n", encoding="utf8", newline="\n")


def page(name: str, lang: str) -> str:
    code, locale, prefix = LANGS[lang]
    other = "zh" if lang == "en" else "en"
    route = ROUTES[name]
    location = prefix + route
    root = "../" * location.count("/") or "./"
    home = root + prefix
    canonical = URL + location
    labels = json.loads((SOURCE / f"{lang}.json").read_text(encoding="utf8"))
    title, description = labels.pop(name)
    image = {"home": "library", "codex": "health", "workflow": "review"}[name]
    social_image = f"{URL}assets/{image}.png"
    software = {
        "@type": "SoftwareApplication",
        "@id": URL + "#software",
        "name": "Skill Manager",
        "url": URL,
        "operatingSystem": "Windows x64",
        "applicationCategory": "DeveloperApplication",
        "softwareVersion": VERSION,
        "inLanguage": "zh-Hans",
        "downloadUrl": DOWNLOAD,
        "releaseNotes": RELEASE,
        "sameAs": REPO,
        "screenshot": [
            f"{URL}assets/{shot}.png" for shot in ("library", "project", "review", "team-review")
        ],
        "featureList": labels["features"],
    }
    data = {
        "@context": "https://schema.org",
        "@type": "WebPage" if name == "home" else "TechArticle",
        "name": title,
        "headline": title,
        "description": description,
        "url": canonical,
        "image": social_image,
        "inLanguage": code,
        "mainEntity" if name == "home" else "about": software,
    }
    fields = {
        **labels,
        "root": root,
        "home_path": home,
        "guide_path": home + ROUTES["codex"],
        "workflow_path": home + ROUTES["workflow"],
        "other_path": root + LANGS[other][2] + route,
        "other_lang": LANGS[other][0],
        "lang": code,
        "locale": locale,
        "zh_url": URL + route,
        "en_url": URL + "en/" + route,
        "canonical": canonical,
        "title": title,
        "description": description,
        "social_image": social_image,
        "og_type": "website" if name == "home" else "article",
        "metadata": json.dumps(data, ensure_ascii=False, separators=(",", ":")),
        "repo": REPO,
        "version": VERSION,
        "archive": ARCHIVE,
        "release": RELEASE,
        "download": DOWNLOAD,
        "manual": REPO + "/blob/main/" + ("README.en.md" if lang == "en" else "docs/desktop.md"),
    }
    template = "home.html" if name == "home" else f"{name}.{lang}.html"
    body = render(template, **fields)
    save(location + "index.html", render("layout.html", body=body, **fields))
    return canonical


def build() -> None:
    for name in ASSETS:
        target = DEST / "assets" / name
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(SOURCE / "assets" / name, target)
    for name in IMAGES:
        file = f"{name}.png"
        shutil.copyfile(ROOT / "docs/images" / file, DEST / "assets" / file)
    urls = [page(route, lang) for route in ROUTES for lang in LANGS]
    sitemap = "\n".join(f"  <url><loc>{url}</loc></url>" for url in urls)
    save(
        "sitemap.xml",
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + sitemap + "\n</urlset>",
    )
    save("404.html", render("404.html", url=URL))
    save("llms.txt", render("llms.txt", url=URL, repo=REPO, release=RELEASE))


if __name__ == "__main__":
    build()
    print(f"Built {len(LANGS) * len(ROUTES)} pages in {DEST.relative_to(ROOT)}")
