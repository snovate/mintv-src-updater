"""Bounded public-page discovery; discovered links never imply playable lessons."""
import hashlib
import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from collections import deque
from html.parser import HTMLParser

from classification import normalize
from media import candidates


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self.media, self.schemas = [], [], []
        self.title, self.heading = [], False
        self.schema = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and attrs.get("href"):
            self.links.append(attrs["href"])
        if tag in ("video", "source") and attrs.get("src"):
            self.media.append(attrs["src"])
        if tag == "title":
            self.heading = True
        if tag == "script" and attrs.get("type", "").lower() == "application/ld+json":
            self.schema = []

    def handle_data(self, data):
        if self.heading:
            self.title.append(data)
        if self.schema is not None:
            self.schema.append(data)

    def handle_endtag(self, tag):
        if tag == "title":
            self.heading = False
        if tag == "script" and self.schema is not None:
            try:
                self.schemas.append(json.loads("".join(self.schema)))
            except ValueError:
                pass
            self.schema = None


def collect(options, fetch):
    result, sources = [], []
    for source in options.get("sources", []):
        if not source.get("enabled", True):
            continue
        report = {"id": source["id"], "pages": 0, "attempted": 0,
                  "discovered": [], "courses": 0, "errors": []}
        sources.append(report)
        hosts = {urllib.parse.urlsplit(url).hostname for url in source.get("seeds", [])}
        hosts.update(urllib.parse.urlsplit(url).hostname for url in source.get("sitemaps", []))
        hosts.update(source.get("allowedHosts", []))
        queue = deque((url, 0) for url in source.get("seeds", []))
        queue.extend((url, 0) for url in source.get("sitemaps", []))
        seen, links = set(), set()
        budget = max(1, min(int(source.get("maxPages", 8)), 100))
        depth_limit = max(0, min(int(source.get("maxDepth", 1)), 3))
        pattern = re.compile(source.get("followPattern", r"$^"))
        while queue and report["attempted"] < budget:
            url, depth = queue.popleft()
            parsed = urllib.parse.urlsplit(url)
            if parsed.scheme not in ("https", "http") or parsed.hostname not in hosts or url in seen:
                continue
            seen.add(url)
            report["attempted"] += 1
            try:
                body, final, _ = fetch(url)
                if urllib.parse.urlsplit(final).hostname not in hosts:
                    raise ValueError("Redirect left configured education hosts")
                report["pages"] += 1
                # XML sitemaps are public discovery data, never media evidence.
                if body.lstrip().startswith((b"<?xml", b"<urlset", b"<sitemapindex")):
                    root = ET.fromstring(body)
                    if root.tag.rsplit("}", 1)[-1] not in ("urlset", "sitemapindex"):
                        raise ValueError("Unsupported discovery XML")
                    for loc in root.iter():
                        if loc.tag.rsplit("}", 1)[-1] != "loc" or not loc.text:
                            continue
                        absolute = urllib.parse.urljoin(final, loc.text.strip())
                        target = urllib.parse.urlsplit(absolute)
                        if (target.scheme not in ("https", "http")
                                or target.username or target.password):
                            continue
                        links.add(urllib.parse.urlunsplit(
                            (target.scheme, target.netloc, target.path, "", "")))
                        if (depth < depth_limit and target.hostname in hosts
                                and (root.tag.rsplit("}", 1)[-1] == "sitemapindex"
                                     or pattern.search(target.path))):
                            queue.append((absolute, depth + 1))
                        if len(links) >= 2000:
                            break
                    continue
                page = Page()
                page.feed(body.decode(source.get("encoding", "utf-8"), errors="replace"))
                for link in page.links:
                    absolute = urllib.parse.urldefrag(urllib.parse.urljoin(final, link))[0]
                    target = urllib.parse.urlsplit(absolute)
                    if target.scheme not in ("https", "http") or target.username or target.password:
                        continue
                    # Queries may contain transient tokens; discovery output only keeps paths.
                    links.add(urllib.parse.urlunsplit((target.scheme, target.netloc, target.path, "", "")))
                    if depth < depth_limit and target.hostname in hosts and pattern.search(target.path):
                        queue.append((absolute, depth + 1))
                metadata = source.get("course", {})
                # A site's identity is not evidence for assigning grades to all its pages.
                if source.get("mode") != "collect" or not all(
                        metadata.get(k) for k in ("grade", "subject", "edition", "term")):
                    continue
                title = " ".join(page.title).strip()
                if not title or not re.search(source.get("lessonTitlePattern", r"$^"), title):
                    continue
                media = [{"url": urllib.parse.urljoin(final, path)} for path in page.media]
                for schema in page.schemas:
                    media.extend(candidates(schema))
                media = list({item["url"]: item for item in media}.values())[:8]
                if not media:
                    continue
                ident = source["id"] + ":" + hashlib.sha256(final.encode()).hexdigest()[:24]
                result.append(normalize({**metadata, "id": ident, "title": title,
                    "province": metadata.get("province", "全国通用教材"),
                    "source": source.get("name", source["id"]), "sourceUrl": final,
                    "schoolYear": metadata.get("schoolYear", "未标注学年"),
                    "lessons": [{"id": ident, "title": title, "sourceUrl": final,
                                 "unit": metadata.get("unit", ""), "candidates": media}]}))
                report["courses"] += 1
            except Exception as error:
                # Never publish signed page URLs or arbitrary exception text.
                report["errors"].append({"host": parsed.hostname, "path": parsed.path,
                                         "type": type(error).__name__,
                                         "httpStatus": getattr(error, "code", None)})
        report["discovered"] = sorted(links)[:500]
        report["budgetExhausted"] = bool(queue)
    return result, {"sources": sources, "policy": "discovered links are unverified; no playback claim"}
