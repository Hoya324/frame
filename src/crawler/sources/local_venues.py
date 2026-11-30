"""Small independent / rental galleries — one config-driven extractor.

Neighbourhood galleries, rental (대관) spaces and tiny photo spaces announce
shows that never reach an aggregator: the venue's own site is the only
structured listing. There are hundreds of them, each with different markup, so
writing a module per site doesn't scale. Instead each venue is a
:class:`LocalVenue` entry in ``local_venues_registry.VENUES`` and this module
crawls them all the same way:

1. GET each ``index_urls`` page and collect links whose absolute URL matches
   ``link_pattern`` (document order, capped at ``max_items``).
2. GET each detail page and read it with site-agnostic heuristics:
   * title  — ``title_css`` → ``og:title`` → ``<h1>`` → ``<title>``, with the
     site-name suffix stripped;
   * dates  — the first parseable range in ``date_css`` (or the whole page
     text). Korean (``2026년 11월 4일``), ISO (``2026-11-04``) and slashed dates
     are rewritten to the dotted form ``extract_date_range`` understands;
   * poster — ``og:image`` → first content image;
   * prose  — ``body_css`` paragraphs → meta description.
   A page with no title or no date range is skipped: without dates a row can't
   be placed on the timeline, and such pages are usually notices, not shows.
3. Gate: ``photo_only`` venues (dedicated photo spaces) are always in scope;
   others go through the photo/film keyword gate, falling back to the looser
   practice-vocabulary gate that suits short artist notes.

Failure isolation: one venue being down or redesigned must not cost the other
venues their crawl, so per-venue errors are logged and skipped. The extractor
raises only when *every* venue failed — that is a network/runner problem, not a
single site's markup drift, and should be visible.

Adding a venue: append a ``LocalVenue`` to the registry and check it with
``crawler probe-venue <key>``. No new module, enum value or test fixture is
needed.
"""

from __future__ import annotations

import logging
import re
import time
import urllib.parse
from collections.abc import Iterable
from dataclasses import dataclass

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
from crawler.sources._media import media_category, photo_practice_category
from crawler.sources.base import register_source

log = logging.getLogger(__name__)

_USER_AGENT = (
    "Mozilla/5.0 (compatible; PhotoExhibitionCrawler/0.1; +https://frame-photo.cloud)"
)


@dataclass(frozen=True)
class LocalVenue:
    """One small venue's crawl recipe. Only the first five fields are required."""

    key: str  # stable slug, unique in the registry
    name: str  # venue name as shown to users
    region: str  # 시도 short name: 서울, 부산, 대구, 제주, …
    address: str  # street address (geocoded)
    index_urls: tuple[str, ...]  # pages that list current/upcoming shows
    link_pattern: str = ""  # regex an absolute detail URL must match
    photo_only: bool = False  # dedicated photo space → skip the keyword gate
    title_css: str = ""  # optional precise selectors; heuristics otherwise
    date_css: str = ""
    body_css: str = ""
    title_strip: tuple[str, ...] = ()  # extra site-name suffixes/prefixes to drop
    encoding: str = ""  # force a charset (e.g. "euc-kr") when headers lie
    max_items: int = 6
    open_hours: str = ""
    # Query params that identify a post; every other param is dropped so
    # session ids / paging state don't break dedupe across runs.
    keep_params: tuple[str, ...] = ()
    # Board-style detail pages list *other* posts (with their dates) under the
    # post itself, so the whole-page fallback can pick up a neighbour's period.
    # With strict_date the range must come from ``date_css`` or the title.
    strict_date: bool = False


# ── date text normalisation ─────────────────────────────────────────────────

_KO_FULL_DATE_RE = re.compile(r"(\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일")
_KO_SHORT_DATE_RE = re.compile(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일")
_ISO_DATE_RE = re.compile(r"(\d{4})\s*[-/]\s*(\d{1,2})\s*[-/]\s*(\d{1,2})")
_WEEKDAY_RE = re.compile(
    r"[（(\[]\s*(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?\s*[）)\]]"
    r"|[（(\[]\s*[월화수목금토일]\s*(?:요일)?\s*[）)\]]",
    re.IGNORECASE,
)
_RANGE_WORD_RE = re.compile(r"\s*(?:부터|―|→)\s*")
# "2026 11/25 – 11/30": a bare year followed by slashed month/day pairs.
_YEAR_SLASH_RE = re.compile(
    r"(\d{4})\s+(\d{1,2})/(\d{1,2})\s*([~∼〜～\-–—])\s*(?:(\d{1,2})/)?(\d{1,2})(?!\d)"
)
_CANONICAL_RE = re.compile(r"(\d{4})\.(\d{2})\.(\d{2})~(\d{4})\.(\d{2})\.(\d{2})")


def _year_slash(m: re.Match) -> str:
    year, sm, sd, sep, em, ed = m.groups()
    end = f"{em}.{ed}" if em else ed
    return f"{year}.{sm}.{sd} {sep} {end}"


def find_date_range(text: str) -> str | None:
    """Find the first exhibition date range in free text, in any common form.

    Handles ``2026.11.04 ~ 11.12``, ``2026-11-04 ~ 2026-11-12``,
    ``2026/11/4 - 2026/11/12`` and ``2026년 11월 4일(수) ~ 11월 12일``. Returns
    the canonical ``YYYY.MM.DD~YYYY.MM.DD`` string, or None.
    """
    t = _WEEKDAY_RE.sub(" ", text)
    t = _KO_FULL_DATE_RE.sub(r"\1.\2.\3", t)
    t = _KO_SHORT_DATE_RE.sub(r"\1.\2", t)
    t = _ISO_DATE_RE.sub(r"\1.\2.\3", t)
    t = _YEAR_SLASH_RE.sub(_year_slash, t)
    t = _RANGE_WORD_RE.sub(" ~ ", t)
    found = extract_date_range(t)
    if found is None:
        return None
    # A show running over New Year is usually written "2026.12.30 - 01.11":
    # the year-less end inherits the start year and lands *before* the start.
    # Roll it into the next year; a range still inverted after that is a typo
    # on the page, and a wrong period is worse than no row.
    sy, sm, sd, ey, em, ed = (int(g) for g in _CANONICAL_RE.fullmatch(found).groups())
    if (ey, em, ed) < (sy, sm, sd):
        # Only an earlier *month* is a rollover; "11.11 - 11.6" is a typo, and
        # a rollover longer than about half a year is more likely one too.
        months = (12 - sm) + em
        if ey != sy or em >= sm or months > 6:
            return None
        return f"{sy:04d}.{sm:02d}.{sd:02d}~{sy + 1:04d}.{em:02d}.{ed:02d}"
    return found


# ── page parsing ────────────────────────────────────────────────────────────

_TITLE_SEPARATORS = (" | ", " > ", " – ", " — ", " - ", " : ", " :: ", " « ", " » ")
_BODY_FALLBACKS = (
    "article",
    "main",
    ".entry-content",
    ".post-content",
    ".view-content",
    ".board_view",
    "#bo_v_con",
    ".content",
    "#content",
)


def canonical_url(base_url: str, href: str, keep_params: tuple[str, ...] = ()) -> str:
    """Absolute, fragment-free URL; query reduced to ``keep_params`` if given."""
    parts = urllib.parse.urlsplit(urllib.parse.urljoin(base_url, href.strip()))
    query = parts.query
    if keep_params:
        pairs = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
            if k in keep_params
        ]
        query = urllib.parse.urlencode(pairs)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


def parse_index(html: str, base_url: str, venue: LocalVenue) -> list[str]:
    """Detail URLs linked from an index page, in document order, deduped."""
    pattern = re.compile(venue.link_pattern) if venue.link_pattern else None
    host = urllib.parse.urlsplit(base_url).netloc.removeprefix("www.")
    index_canonical = canonical_url(base_url, base_url, venue.keep_params)
    urls: list[str] = []
    for a in HTMLParser(html).css("a[href]"):
        href = a.attributes.get("href") or ""
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        url = canonical_url(base_url, href, venue.keep_params)
        if urllib.parse.urlsplit(url).netloc.removeprefix("www.") != host:
            continue
        if pattern is None or not pattern.search(url):
            continue
        if url == index_canonical or url in urls:
            continue
        urls.append(url)
    return urls


_TITLE_DATE_TAIL_RE = re.compile(
    r"[\s|_\-–—:(\[]*\d{4}\s*[./]\s*\d{1,2}\s*[./]\s*\d{1,2}\.?"
    r"\s*[~∼〜～\-–—]\s*[\d./\s]*\d[\s.)\]]*(?:_\s*\S{1,6})?\s*$"
)


def _clean_title(title: str, venue: LocalVenue) -> str:
    title = clean_whitespace(title)
    # Strip repeatedly: "제목 > 현재 전시 | 사이트" needs two passes.
    for _ in range(3):
        before = title
        for junk in (*venue.title_strip, venue.name):
            if not junk:
                continue
            for sep in _TITLE_SEPARATORS:
                title = title.removesuffix(f"{sep}{junk}").removeprefix(f"{junk}{sep}")
        if title == before:
            break
    # Board software often appends the period to the post title
    # ("김병진 | 2026.11.13 - 12.24"); the dates are read separately.
    # Weekday parens ("2026.11.13(수) - 11.19(화)") are dropped only when a
    # date tail is then actually found, so "(월)" elsewhere in a title survives.
    bare = _WEEKDAY_RE.sub("", title)
    without_tail = _TITLE_DATE_TAIL_RE.sub("", bare)
    if without_tail != bare:
        title = without_tail
    return title.strip(" |-–—:>_")


def _first_text(doc: HTMLParser, selector: str) -> str:
    node = doc.css_first(selector) if selector else None
    return clean_whitespace(node.text()) if node is not None else ""


def _meta_content(doc: HTMLParser, selector: str) -> str:
    node = doc.css_first(selector)
    return clean_whitespace(node.attributes.get("content") or "") if node else ""


def parse_detail(html: str, url: str, venue: LocalVenue) -> dict | None:
    """Read one detail page into a raw payload; None when it isn't a show."""
    doc = HTMLParser(html)
    for junk in doc.css("script, style, noscript"):
        junk.decompose()

    title = (
        _first_text(doc, venue.title_css)
        or _meta_content(doc, 'meta[property="og:title"]')
        or _first_text(doc, "h1")
        or _first_text(doc, "title")
    )
    raw_title = title  # the period is often only in the title's date tail
    title = _clean_title(title, venue)
    if not title:
        return None

    date_text = _first_text(doc, venue.date_css) if venue.date_css else ""
    date_range = find_date_range(date_text) if date_text else None
    if date_range is None:
        date_range = find_date_range(raw_title)
    if date_range is None and not venue.strict_date and doc.body is not None:
        date_range = find_date_range(doc.body.text(separator=" "))
    if date_range is None:
        return None

    body = doc.css_first(venue.body_css) if venue.body_css else None
    if body is None:
        for selector in _BODY_FALLBACKS:
            candidate = doc.css_first(selector)
            if candidate is not None and len(candidate.text(strip=True)) >= MIN_DESCRIPTION_LEN:
                body = candidate
                break
    description = paragraphs_text(body) if body is not None else ""
    if len(description) < MIN_DESCRIPTION_LEN:
        description = meta_description(doc) or description

    poster = _meta_content(doc, 'meta[property="og:image"]') or None
    if poster is None and body is not None:
        img = body.css_first("img[src]")
        if img is not None:
            poster = img.attributes.get("src")
    if poster:
        poster = urllib.parse.urljoin(url, poster)
        if not poster.startswith("http"):
            poster = None

    if venue.photo_only:
        category: str | None = "사진"
    else:
        category = media_category(title, description) or photo_practice_category(description)
    if category is None:
        return None

    payload: dict = {
        "title": title,
        "category": category,
        "date_range": date_range,
        "venue_name": venue.name,
        "venue_region": venue.region,
        "venue_address": venue.address,
        "poster_image_url": poster,
        "artists": [],
    }
    if len(description) >= MIN_DESCRIPTION_LEN:
        payload["description"] = description
    if venue.open_hours:
        payload["open_hours"] = venue.open_hours
    return payload


# ── extractor ───────────────────────────────────────────────────────────────


class LocalVenuesExtractor:
    name = SourceName.LOCAL_VENUES
    country = "KR"

    def __init__(
        self,
        venues: Iterable[LocalVenue] | None = None,
        delay_s: float = 0.7,
        timeout_s: float = 20.0,
    ) -> None:
        if venues is None:
            from crawler.sources.local_venues_registry import VENUES

            venues = VENUES
        self.venues = tuple(venues)
        self.delay_s = delay_s
        self._client = httpx.Client(
            timeout=timeout_s,
            headers={
                "User-Agent": _USER_AGENT,
                "Accept-Language": "ko,en-US;q=0.8,en;q=0.7",
            },
            follow_redirects=True,
        )
        # venue key → error label, for the last crawl (read by `probe-venue`).
        self.venue_errors: dict[str, str] = {}

    @retry(
        retry=retry_if_exception_type(httpx.TransportError),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        stop=stop_after_attempt(2),
        reraise=True,
    )
    def _get(self, url: str, encoding: str = "") -> str:
        r = self._client.get(url)
        r.raise_for_status()
        if encoding:
            return r.content.decode(encoding, errors="replace")
        return r.text

    def crawl_venue(self, venue: LocalVenue) -> Iterable[RawExhibition]:
        urls: list[str] = []
        for index_url in venue.index_urls:
            html = self._get(index_url, venue.encoding)
            for url in parse_index(html, index_url, venue):
                if url not in urls:
                    urls.append(url)
        attempted = urls[: venue.max_items]
        failures: list[Exception] = []
        for url in attempted:
            try:
                payload = parse_detail(self._get(url, venue.encoding), url, venue)
            except Exception as exc:  # noqa: BLE001 — skip one bad page
                log.debug("local venue %s: %s failed: %s", venue.key, url, exc)
                failures.append(exc)
                payload = None
            if self.delay_s > 0:
                time.sleep(self.delay_s)
            if payload is not None:
                yield RawExhibition(
                    source=SourceName.LOCAL_VENUES, source_url=url, raw=payload
                )
        # One bad page is skipped, but *every* page failing means the venue is
        # down or blocking us — that must surface as a venue error rather than
        # look like "no photo shows this month".
        if attempted and len(failures) == len(attempted):
            raise RuntimeError(
                f"all {len(attempted)} detail pages failed "
                f"(first: {type(failures[0]).__name__}: {str(failures[0])[:100]})"
            )

    def crawl(self) -> Iterable[RawExhibition]:
        self.venue_errors = {}
        for venue in self.venues:
            try:
                yield from self.crawl_venue(venue)
            except Exception as exc:  # noqa: BLE001 — isolate venues from each other
                label = f"{type(exc).__name__}: {str(exc)[:120]}"
                self.venue_errors[venue.key] = label
                log.warning("local venue %s failed: %s", venue.key, label)
        if self.venues and len(self.venue_errors) == len(self.venues):
            raise RuntimeError(
                f"all {len(self.venues)} local venues failed "
                f"(first: {next(iter(self.venue_errors.items()))})"
            )


register_source(SourceName.LOCAL_VENUES, LocalVenuesExtractor)
