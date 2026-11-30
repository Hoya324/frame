"""갤러리 이트리움 (Gallery ETRIUM, etrium.art) — JSON-API extractor with photo gate.

A rental/curated gallery on the 6–7th floors of a building in 연남동, Seoul. It
is the kind of small neighbourhood space whose shows (a YouTuber-photographer's
first solo show, a one-week group show) never reach an aggregator — the
gallery's own site is the only structured listing.

Endpoints (verified 2026-11-30; Spring `Page` JSON):
  GET https://etrium.art/api/exhibition/upcoming?page=0&size=<n>
  GET https://etrium.art/api/exhibition/past?page=0&size=<n>
  GET https://etrium.art/exhibition/current          (HTML — no JSON endpoint)

  Item: {"id": 39, "title": "최마태 《WHILE IT LASTS : 언젠가 사라질 것들》",
         "content": "…artist note, plain text with \\r\\n…",
         "startDate": "2026-11-04T00:00:00", "endDate": "2026-11-12T00:00:00",
         "referURL": "/content-disposition/inline/exhibition/mobile/…jpg",
         "sixYn": true, "sevenYn": true, …}

Human-facing detail pages are ``/exhibition/<upcoming|past>/<id>``; the id is
stable across the move from upcoming to past.

The show that is on *right now* is in neither list — it is rendered only on
``/exhibition/current`` (one ``.tab-content`` per floor when two shows run in
parallel):
  <div class="tab-content">
    <div class="callout-txt">《존재의 결》展</div>
    <p class="intro-info-date">2026. 11. 18 (WED) - 2026. 12. 06 (SUN)</p>
    …<p>prose</p>…
There is no per-show URL while a show is current, so those rows point at
``/exhibition/current``; the natural key (venue + title + start date) is
unchanged when the show later appears in the past list under its own URL.

Media gate: ETRIUM shows painting, illustration and craft as well as
photography, so every show goes through the keyword gate. Small-gallery artist
notes rarely say "사진전" outright, so when the standard gate finds nothing the
looser :func:`crawler.sources._media.photo_practice_category` is tried — it
needs two distinct photographic-practice terms (카메라, 셔터, 필름, …) in the
note.

Venue constants: 갤러리 이트리움 / 서울 / 서울특별시 마포구 동교로 233.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterable

import httpx
from selectolax.parser import HTMLParser
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from crawler.models import RawExhibition, SourceName
from crawler.normalize.text import clean_whitespace
from crawler.sources._detail import MIN_DESCRIPTION_LEN, extract_date_range, paragraphs_text
from crawler.sources._media import media_category, photo_practice_category
from crawler.sources.base import register_source

_BASE = "https://etrium.art"
_API_URL = _BASE + "/api/exhibition/{kind}"
_DETAIL_URL = _BASE + "/exhibition/{kind}/{id}"
_CURRENT_URL = _BASE + "/exhibition/current"
_USER_AGENT = (
    "Mozilla/5.0 (compatible; PhotoExhibitionCrawler/0.1; +https://frame-photo.cloud)"
)

_VENUE_NAME = "갤러리 이트리움"
_VENUE_REGION = "서울"
_VENUE_ADDRESS = "서울특별시 마포구 동교로 233"
_OPEN_HOURS = "화–일 10:00–19:00 (월요일 휴관)"

# "최마태 《WHILE IT LASTS》" → the solo artist's name precedes the bracketed title.
_ARTIST_PREFIX_RE = re.compile(r"^\s*([^《》\[\]()]{2,20}?)\s*《")
_ENGLISH_WEEKDAY_RE = re.compile(r"\(\s*(?:MON|TUE|WED|THU|FRI|SAT|SUN)\s*\)", re.IGNORECASE)


def _gate(title: str, description: str | None) -> str | None:
    return media_category(title, description) or photo_practice_category(description)


def _artists(title: str) -> list[str]:
    m = _ARTIST_PREFIX_RE.match(title)
    if not m:
        return []
    name = m.group(1).strip()
    # "2026 신진작가 《…》" style prefixes are a series label, not a person.
    return [] if any(ch.isdigit() for ch in name) else [name]


def _payload(
    title: str, date_range: str, description: str | None, poster: str | None
) -> dict | None:
    category = _gate(title, description)
    if category is None:
        return None
    payload: dict = {
        "title": title,
        "category": category,
        "date_range": date_range,
        "venue_name": _VENUE_NAME,
        "venue_region": _VENUE_REGION,
        "venue_address": _VENUE_ADDRESS,
        "open_hours": _OPEN_HOURS,
        "poster_image_url": poster,
        "artists": _artists(title),
        "fee_text": "무료",
    }
    if description and len(description) >= MIN_DESCRIPTION_LEN:
        payload["description"] = description
    return payload


def _absolute(path: str | None) -> str | None:
    if not path:
        return None
    return path if path.startswith("http") else _BASE + path


def _parse_api_item(item: dict) -> dict | None:
    """Map one API item onto a raw payload; None when out of scope/incomplete."""
    title = clean_whitespace(" ".join(filter(None, [item.get("title"), item.get("title2")])))
    start = str(item.get("startDate") or "")[:10]
    end = str(item.get("endDate") or "")[:10]
    if not title or not start or not end:
        return None
    paragraphs = [clean_whitespace(p) for p in str(item.get("content") or "").splitlines()]
    description = "\n\n".join(p for p in paragraphs if p) or None
    return _payload(title, f"{start}~{end}", description, _absolute(item.get("referURL")))


def _parse_current(html: str) -> list[dict]:
    """Parse the shows on /exhibition/current (one per floor tab)."""
    doc = HTMLParser(html)
    out: list[dict] = []
    seen: set[str] = set()
    for tab in doc.css(".exhibition-detail .tab-content"):
        date_node = tab.css_first(".intro-info-date")
        if date_node is None:
            continue
        date_range = extract_date_range(_ENGLISH_WEEKDAY_RE.sub(" ", date_node.text()))
        titles = [clean_whitespace(n.text()) for n in tab.css(".intro-info-tit .callout-txt")]
        title = clean_whitespace(" ".join(t for t in titles if t))
        if not title or date_range is None or title in seen:
            continue
        seen.add(title)
        poster = None
        for img in tab.css("img"):
            src = img.attributes.get("src") or ""
            if "/exhibition/" in src:
                poster = _absolute(src)
                break
        description = paragraphs_text(tab) or None
        payload = _payload(title, date_range, description, poster)
        if payload is not None:
            out.append(payload)
    return out


class EtriumExtractor:
    name = SourceName.ETRIUM
    country = "KR"

    def __init__(
        self, delay_s: float = 1.0, timeout_s: float = 30.0, past_size: int = 10
    ) -> None:
        self.delay_s = delay_s
        self.past_size = past_size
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
    def _get(self, url: str, params: dict | None = None) -> httpx.Response:
        r = self._client.get(url, params=params)
        r.raise_for_status()
        return r

    def _sleep(self) -> None:
        if self.delay_s > 0:
            time.sleep(self.delay_s)

    def crawl(self) -> Iterable[RawExhibition]:
        # Current shows first: they have no JSON endpoint and no per-show URL.
        for payload in _parse_current(self._get(_CURRENT_URL).text):
            yield RawExhibition(source=SourceName.ETRIUM, source_url=_CURRENT_URL, raw=payload)
        self._sleep()

        # Upcoming in full; only the most recent page of the past archive.
        for kind, size in (("upcoming", 50), ("past", self.past_size)):
            data = self._get(
                _API_URL.format(kind=kind), params={"page": "0", "size": str(size)}
            ).json()
            for item in data.get("content") or []:
                payload = _parse_api_item(item)
                if payload is None or item.get("id") is None:
                    continue
                yield RawExhibition(
                    source=SourceName.ETRIUM,
                    source_url=_DETAIL_URL.format(kind=kind, id=item["id"]),
                    raw=payload,
                )
            self._sleep()


register_source(SourceName.ETRIUM, EtriumExtractor)
