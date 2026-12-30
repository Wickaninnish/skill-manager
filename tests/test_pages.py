"""Public Pages checks also run in GitHub Actions, without desktop dependencies."""

import json
import runpy
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree

from scripts import build_pages as site


class Document(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.tags = []
        self.data_blocks = []
        self.feed(path.read_text(encoding="utf8"))
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, data):
        if data.strip() and self.tags and self.tags[-1][1].get("type") == "application/ld+json":
            self.data_blocks.append(json.loads(data))

    def values(self, tag, attr):
        return [attrs[attr] for name, attrs in self.tags if name == tag and attr in attrs]


class TestPages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        with patch.object(site, "DEST", cls.root):
            site.build()
        cls.pages = {
            site.URL + prefix + route: Document(cls.root / prefix / route / "index.html")
            for prefix in ("", "en/")
            for route in ("", "guides/codex-skills/", "guides/skill-workflow/")
        }

    def test_canonical_translations_and_sitemap(self):
        sitemap = ElementTree.parse(self.root / "sitemap.xml")
        self.assertCountEqual([node.text for node in sitemap.iterfind(".//{*}loc")], self.pages)
        for url, doc in self.pages.items():
            with self.subTest(url=url):
                links = [a for tag, a in doc.tags if tag == "link"]
                self.assertEqual([a["href"] for a in links if a["rel"] == "canonical"], [url])
                localized = {a["hreflang"]: a["href"] for a in links if "hreflang" in a}
                suffix = url.removeprefix(site.URL).removeprefix("en/")
                self.assertEqual(localized["zh-Hans"], site.URL + suffix)
                self.assertEqual(localized["en"], site.URL + "en/" + suffix)
                self.assertEqual(localized["x-default"], localized["zh-Hans"])
                self.assertEqual(localized[doc.values("html", "lang")[0]], url)
                self.assertEqual(doc.data_blocks[0]["url"], url)
                self.assertEqual(sum(t == "h1" for t, _ in doc.tags), 1)

    def test_workflow_and_troubleshooting_are_reachable(self):
        for prefix in ("", "en/"):
            url = site.URL + prefix
            links = {urljoin(url, href) for href in self.pages[url].values("a", "href")}
            self.assertIn(url + "guides/codex-skills/", links)
            self.assertIn(url + "guides/skill-workflow/", links)
            article = self.pages[url + "guides/skill-workflow/"]
            images = {
                urljoin(url + "guides/skill-workflow/", src) for src in article.values("img", "src")
            }
            self.assertIn(site.URL + "assets/project.png", images)
            self.assertIn(site.URL + "assets/review.png", images)
            self.assertIn(site.URL + "assets/outcomes.png", images)
            self.assertEqual(
                article.values("h2", "id"), ["personal", "project", "improve", "sharing"]
            )
            self.assertEqual(
                [a["aria-controls"] for t, a in self.pages[url].tags if a.get("role") == "tab"],
                ["library", "health", "usage", "team"],
            )
            self.assertEqual(len(self.pages[url].data_blocks[0]["mainEntity"]["featureList"]), 4)

    def test_references_and_tab_targets(self):
        ids = {url: [a["id"] for _, a in doc.tags if "id" in a] for url, doc in self.pages.items()}
        for url, doc in self.pages.items():
            self.assertEqual(len(ids[url]), len(set(ids[url])), url)
            for tag, attrs in doc.tags:
                if "aria-controls" in attrs:
                    self.assertIn(attrs["aria-controls"], ids[url])
                if tag == "img":
                    self.assertIn("alt", attrs)
                for attr in ("src", "href"):
                    if attr not in attrs:
                        continue
                    target = urljoin(url, attrs[attr])
                    if target.startswith("https://github.com/"):
                        continue
                    self.assertTrue(target.startswith(site.URL), (url, target))
                    base, _, anchor = target.partition("#")
                    if base in self.pages:
                        if anchor:
                            self.assertIn(anchor, ids[base], target)
                    else:
                        path = urlsplit(base.removeprefix(site.URL)).path
                        self.assertTrue((self.root / path).is_file(), target)

    def test_download_matches_readme(self):
        app = runpy.run_path(str(site.ROOT / "src/skill_manager/__init__.py"))
        self.assertEqual(site.VERSION, app["__version__"])
        self.assertEqual(site.ARCHIVE, f"SkillManager-{site.VERSION}-windows-x64.zip")
        for doc in self.pages.values():
            metadata = doc.data_blocks[0]
            software = metadata.get("mainEntity") or metadata["about"]
            self.assertEqual(software["softwareVersion"], site.VERSION)
            self.assertEqual(software["downloadUrl"], site.DOWNLOAD)
            self.assertEqual(software["releaseNotes"], site.RELEASE)
        for lang, filename in (("", "README.md"), ("en/", "README.en.md")):
            urls = self.pages[site.URL + lang].values("a", "href")
            content = (site.ROOT / filename).read_text(encoding="utf8")
            for link in (site.DOWNLOAD, site.DOWNLOAD + ".sha256", site.RELEASE):
                self.assertIn(link, urls)
                self.assertIn(link, content)
