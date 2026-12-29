"""Public Pages checks also run in GitHub Actions, without desktop dependencies."""

import json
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
            site.URL + folder: Document(cls.root / folder / "index.html")
            for folder in ("", "en/", "guides/codex-skills/", "en/guides/codex-skills/")
        }

    def test_canonical_translations_and_sitemap(self):
        sitemap = ElementTree.parse(self.root / "sitemap.xml")
        self.assertCountEqual([node.text for node in sitemap.iterfind(".//{*}loc")], self.pages)
        for url, doc in self.pages.items():
            with self.subTest(url=url):
                links = [a for tag, a in doc.tags if tag == "link"]
                self.assertEqual([a["href"] for a in links if a["rel"] == "canonical"], [url])
                localized = {a["hreflang"]: a["href"] for a in links if "hreflang" in a}
                suffix = "guides/codex-skills/" if "guides/" in url else ""
                self.assertEqual(localized["zh-Hans"], site.URL + suffix)
                self.assertEqual(localized["en"], site.URL + "en/" + suffix)
                self.assertEqual(localized["x-default"], localized["zh-Hans"])
                self.assertEqual(localized[doc.values("html", "lang")[0]], url)
                self.assertEqual(doc.data_blocks[0]["url"], url)
                self.assertEqual(sum(t == "h1" for t, _ in doc.tags), 1)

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
        for lang, filename in (("", "README.md"), ("en/", "README.en.md")):
            urls = self.pages[site.URL + lang].values("a", "href")
            content = (site.ROOT / filename).read_text(encoding="utf8")
            for link in (site.DOWNLOAD, site.DOWNLOAD + ".sha256", site.RELEASE):
                self.assertIn(link, urls)
                self.assertIn(link, content)
