"""KP Gallery (Korea Photographers' Gallery, kpgallery.co.kr) — WordPress extractor.

A dedicated photography gallery in 용산구 후암동, Seoul, run by the Korea
Photographers' Gallery. Every show is photography, so there is no media gate —
``category`` is seeded unconditionally.

URL pattern (verified 2026-11-30):
  Home:   GET https://kpgallery.co.kr/               (current + featured shows)
  List:   GET https://kpgallery.co.kr/exhibitions/   (current tab, server-rendered)
  Detail: GET https://kpgallery.co.kr/exhibition/<slug>/

The list page's upcoming/past tabs are filled by an admin-ajax call, but the
server-rendered current tab plus the home page's featured links cover what is
on now and next, so two plain GETs are enough. Links are collected from both
pages and deduped by slug (the list appends ``?back=ago``; the home page omits
the trailing slash).

Detail page (WordPress "muzze" theme):
  <div class="single_exhibition">
    <div class="title_top">
      <h1 class="second_font">PHYSICAL LANDSCAPE</h1>
      <div class="value_mid">
        <span class="exhibition-date">2026. 11. 18</span> -
        <span class="exhibition-date">2026. 12. 10</span></div></div>
    <div class="exhibition_content"><div class="wrap_content">
      <div class="feature_img"><img src="…poster…"></div>
      …Elementor prose…</div></div></div>

Fallbacks: title ← og:title (minus the " | KP Gallery" suffix), poster ←
og:image, description ← meta description.

Venue constants: KP Gallery / 서울 / 서울특별시 용산구 소월로2나길 12.
"""

from __future__ import annotations

import time
import urllib.parse
from collections.abc import Iterable

import httpx
from selectolax.parser import HTMLParser
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from crawler.models import RawExhibition, SourceName
from crawler.normalize.text import clean_whitespace
from crawler.sources._detail import (
    MIN_DESCRIPTION_LEN,
    extract_date_range,
    meta_description,
    paragraphs_text,
)
from crawler.sources.base import register_source

_BASE = "https://kpgallery.co.kr"
_INDEX_URLS = (f"{_BASE}/", f"{_BASE}/exhibitions/")
_USER_AGENT = (
    "Mozilla/5.0 (compatible; PhotoExhibitionCrawler/0.1; +https://frame-photo.cloud)"
)
_TITLE_SUFFIX = " | KP Gallery"

_VENUE_NAME = "KP Gallery"
_VENUE_REGION = "서울"
_VENUE_ADDRESS = "서울특별시 용산구 소월로2나길 12"


def _canonical_url(href: str) -> str | None:
    """Reduce an exhibition href to ``https://kpgallery.co.kr/exhibition/<slug>/``.

    Returns None for anything that isn't a single-exhibition permalink (the
    bare ``/exhibition/`` archive link, other hosts, …).
    """
    parts = urllib.parse.urlsplit(urllib.parse.urljoin(_BASE + "/", href))
    if parts.netloc.removeprefix("www.") != "kpgallery.co.kr":
        return None
    segments = [s for s in parts.path.split("/") if s]
    if len(segments) != 2 or segments[0] != "exhibition":
        return None
    return f"{_BASE}/exhibition/{segments[1].lower()}/"


def _parse_index(html: str) -> list[str]:
    urls: list[str] = []
    for a in HTMLParser(html).css('a[href*="/exhibition/"]'):
        url = _canonical_url(a.attributes.get("href") or "")
        if url and url not in urls:
            urls.append(url)
    return urls


def _meta(doc: HTMLParser, prop: str) -> str | None:
    node = doc.css_first(f'meta[property="{prop}"]')
    content = (node.attributes.get("content") or "").strip() if node else ""
    return content or None


def _parse_detail(html: str) -> dict | None:
    doc = HTMLParser(html)

    h1 = doc.css_first(".single_exhibition h1")
    title = clean_whitespace(h1.text()) if h1 is not None else ""
    if not title:
        title = (_meta(doc, "og:title") or "").removesuffix(_TITLE_SUFFIX).strip()
    if not title:
        return None

    dates = [clean_whitespace(n.text()) for n in doc.css(".exhibition-date")]
    date_range = extract_date_range(" ~ ".join(d for d in dates if d))
    if date_range is None:
        return None

    poster = None
    img = doc.css_first(".feature_img img")
    if img is not None:
        poster = (img.attributes.get("src") or "").strip() or None
    poster = poster or _meta(doc, "og:image")

    description = ""
    body = doc.css_first(".exhibition_content")
    if body is not None:
        for junk in body.css("script, style, .feature_img"):
            junk.decompose()
        description = paragraphs_text(body)
    if len(description) < MIN_DESCRIPTION_LEN:
        description = meta_description(doc) or description

    payload: dict = {
        "title": title,
        "category": "사진",
        "date_range": date_range,
        "venue_name": _VENUE_NAME,
        "venue_region": _VENUE_REGION,
        "venue_address": _VENUE_ADDRESS,
        "poster_image_url": poster,
        "artists": [],
    }
    if len(description) >= MIN_DESCRIPTION_LEN:
        payload["description"] = description
    return payload


class KpGalleryExtractor:
    name = SourceName.KP_GALLERY
    country = "KR"

    def __init__(self, delay_s: float = 1.0, timeout_s: float = 30.0) -> None:
        self.delay_s = delay_s
        self._client = httpx.Client(
            timeout=timeout_s,
            headers={
                "User-Agent": _USER_AGENT,
                "Accept-Language": "ko,en-US;q=0.8,en;q=0.7",
            },
            follow_redirects=True,
        )

    @retry(
        retry=retry_if_exception_type(httpx.TransportError),
        wait=wait_exponential(multiplier=1, min=1, max=16),
        stop=stop_after_attempt(3),
        reraise=True,
    )
    def _get(self, url: str) -> str:
        r = self._client.get(url)
        r.raise_for_status()
        return r.text

    def crawl(self) -> Iterable[RawExhibition]:
        urls: list[str] = []
        for index_url in _INDEX_URLS:
            for url in _parse_index(self._get(index_url)):
                if url not in urls:
                    urls.append(url)
        for url in urls:
            try:
                payload = _parse_detail(self._get(url))
            except Exception:  # noqa: BLE001 — one bad page must not abort the crawl
                payload = None
            if self.delay_s > 0:
                time.sleep(self.delay_s)
            if payload is None:
                continue
            yield RawExhibition(source=SourceName.KP_GALLERY, source_url=url, raw=payload)


register_source(SourceName.KP_GALLERY, KpGalleryExtractor)
