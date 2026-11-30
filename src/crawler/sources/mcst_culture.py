"""문화체육관광부 문화예술공연 일정 (mcst.go.kr, 문화포털 feed) — nationwide extractor.

Why this source: every other Korean source is a single venue, almost all in
Seoul. This board is the Ministry of Culture's public listing of the 문화포털
(culture.go.kr) event feed, where venues of any size across the country
register their own shows — 국립제주박물관, 독도박물관, 울산시립미술관, a 청주
gallery, a 진주 culture centre. It is the one place regional exhibitions show
up in a uniform, server-rendered shape.

URL pattern (verified 2026-11-30):
  List:   GET https://www.mcst.go.kr/site/s_culture/culture/cultureList.jsp
              ?pType=전시&pSearchType=<01|02>&pSearchWord=<kw>&pCurrentPage=<n>
  Detail: GET https://www.mcst.go.kr/site/s_culture/culture/cultureView.jsp?pSeq=<n>

  pType        genre tab — "전시" keeps concerts/theatre out.
  pSearchType  01 = 제목 (title), 02 = 내용 (body).
  The default list is "on today or later" (current + upcoming), 6 per page.

Strategy: the 전시 tab holds ~300 shows of every medium, so instead of
fetching every detail page we let the site's own search narrow it: one query
per (search type, keyword) for the photo/film/media keywords, deduped by pSeq.
Body search is loose ("사진 촬영 가능" matches), so each candidate's detail page
is then put through :func:`crawler.sources._media.media_category` — title as
the short text, the 전시소개 prose as the long text — and only shows that pass
are yielded. The gate's return value seeds ``raw["category"]``.

List card (one ``<li>`` per show; only anchors carrying ``pRo=`` are result
cards — the "오늘의 공연" strip above the results links the same detail pages
without it and mixes in concerts):
  <li><a href="cultureView.jsp?pSeq=71068&amp;pRo=1" ...>
    <div class="tit-wrap"><span class="krds-badge">전시</span>
      <p class="sub-tit">TITLE</p></div>
    <ul class="list">
      <li><strong>기간</strong>: 2026.06.16.~2027.03.01.</li>
      <li><strong>장소</strong>: 제주&nbsp;|&nbsp;국립제주박물관</li>
    </ul></a></li>

Detail page:
  <div class="culture_view">
    <div class="img"><img src="/attachFiles/cultureInfoCourt/monthServ/….jpg"></div>
    <div class="board_detail"><h3 class="board_tit">TITLE</h3>
      <dl><dt>분야</dt><dd>전시</dd><dt>기간</dt><dd>2026.11.25.~2026.11.30.</dd>
          <dt>시간</dt><dd>-</dd><dt>장소</dt><dd>서울 | 갤러리 그림손</dd>
          <dt>요금</dt><dd>무료</dd><dt>문의</dt><dd>…</dd></dl></div></div>
  <div class="view_con"><h3>전시소개</h3><p>…prose…</p>
    <div class="culture-guide">…boilerplate, removed…</div></div>

Quirks:
- 장소 is "REGION | VENUE"; the region is one of the 17 시도 short names. No
  street address is published, so the geocoder falls back to "VENUE REGION".
- "-" is the site's empty-value placeholder (시간, 요금).
- The same show is often also crawled from the venue's own site (SeMA, MMCA,
  …). This source is registered as an aggregator in ``sinks/json_export`` so
  the venue's row wins the export-time dedupe.

Robots: /site/s_culture/ is not disallowed; crawl respectfully (1 s delay).
"""

from __future__ import annotations

import html as html_mod
import logging
import re
import time
from collections.abc import Iterable

import httpx
from selectolax.parser import HTMLParser
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from crawler.models import RawExhibition, SourceName
from crawler.normalize.text import clean_whitespace
from crawler.sources._detail import MIN_DESCRIPTION_LEN, paragraphs_text
from crawler.sources._media import media_category
from crawler.sources.base import register_source

log = logging.getLogger(__name__)

_BASE = "https://www.mcst.go.kr"
_LIST_URL = f"{_BASE}/site/s_culture/culture/cultureList.jsp"
_DETAIL_URL = f"{_BASE}/site/s_culture/culture/cultureView.jsp?pSeq={{seq}}"
_USER_AGENT = (
    "Mozilla/5.0 (compatible; PhotoExhibitionCrawler/0.1; +https://frame-photo.cloud)"
)

_SEARCH_TITLE = "01"
_SEARCH_BODY = "02"
# (search type, keyword). Title search uses the broad words; body search adds
# the compound terms the media gate accepts in prose, so a show whose title
# says nothing ("고요") is still found through its description.
_QUERIES: tuple[tuple[str, str], ...] = (
    (_SEARCH_TITLE, "사진"),
    (_SEARCH_TITLE, "포토"),
    (_SEARCH_TITLE, "영상"),
    (_SEARCH_TITLE, "미디어"),
    (_SEARCH_TITLE, "필름"),
    (_SEARCH_BODY, "사진"),
    (_SEARCH_BODY, "미디어아트"),
    (_SEARCH_BODY, "영상"),
)

_SEQ_RE = re.compile(r"pSeq=(\d+)")
_PRICE_RE = re.compile(r"(\d{1,3}(?:,\d{3})+|\d{3,})\s*원")
_EMPTY_VALUES = {"", "-", "–", "—"}


def _parse_list(html: str) -> list[str]:
    """Return the pSeq ids of the result cards on one list page, in order."""
    doc = HTMLParser(html)
    seqs: list[str] = []
    for a in doc.css("a"):
        href = a.attributes.get("href") or ""
        if "cultureView.jsp" not in href or "pRo=" not in href:
            continue
        m = _SEQ_RE.search(href)
        if m and m.group(1) not in seqs:
            seqs.append(m.group(1))
    return seqs


def _split_place(text: str) -> tuple[str | None, str | None]:
    """Split "서울 | 갤러리 그림손" into (region, venue)."""
    region, sep, venue = text.partition("|")
    if not sep:
        return None, clean_whitespace(text) or None
    return clean_whitespace(region) or None, clean_whitespace(venue) or None


def _parse_fee(text: str | None) -> dict:
    """Map the 요금 cell onto the fee fields ``normalize_exhibition`` reads."""
    if not text:
        return {}
    prices = [int(p.replace(",", "")) for p in _PRICE_RE.findall(text)]
    if prices:
        return {
            "price_min": 0 if "무료" in text else min(prices),
            "price_max": max(prices),
            "price_notes": text,
        }
    return {"fee_text": text}


def _parse_detail(html: str) -> dict | None:
    """Parse a detail page into a raw payload, or None when it isn't a show.

    Returns None for non-전시 genres and for pages missing a title or date —
    the caller skips those.
    """
    doc = HTMLParser(html)
    title_node = doc.css_first(".board_detail .board_tit")
    if title_node is None:
        return None
    # Titles are stored double-escaped upstream ("산수&amp;middot;격물"), so one
    # entity layer survives HTML parsing.
    title = clean_whitespace(html_mod.unescape(title_node.text()))
    if not title:
        return None

    fields: dict[str, str] = {}
    for dl in doc.css(".board_detail dl"):
        label: str | None = None
        for child in dl.iter():
            if child.tag == "dt":
                label = clean_whitespace(child.text())
            elif child.tag == "dd" and label:
                fields[label] = clean_whitespace(child.text())
                label = None

    if fields.get("분야") and fields["분야"] != "전시":
        return None
    date_range = fields.get("기간")
    if not date_range:
        return None

    region, venue = _split_place(fields.get("장소", ""))

    poster = None
    img = doc.css_first(".culture_view .img img")
    if img is not None:
        src = (img.attributes.get("src") or "").strip()
        if src:
            poster = src if src.startswith("http") else _BASE + src

    description = ""
    body = doc.css_first(".view_con")
    if body is not None:
        for junk in body.css(".culture-guide, script, style, h3"):
            junk.decompose()
        description = paragraphs_text(body)

    payload: dict = {
        "title": title,
        "date_range": date_range,
        "venue_name": venue,
        "venue_region": region,
        "poster_image_url": poster,
        "artists": [],
    }
    if len(description) >= MIN_DESCRIPTION_LEN:
        payload["description"] = description
    hours = fields.get("시간")
    if hours and hours not in _EMPTY_VALUES:
        payload["open_hours"] = hours
    fee = fields.get("요금")
    if fee and fee not in _EMPTY_VALUES:
        payload.update(_parse_fee(fee))
    return payload


class McstCultureExtractor:
    name = SourceName.MCST_CULTURE
    country = "KR"

    def __init__(
        self,
        delay_s: float = 1.0,
        timeout_s: float = 30.0,
        max_pages: int = 15,
    ) -> None:
        self.delay_s = delay_s
        self.max_pages = max_pages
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
    def _get(self, url: str, params: dict | None = None) -> str:
        r = self._client.get(url, params=params)
        r.raise_for_status()
        return r.text

    def _sleep(self) -> None:
        if self.delay_s > 0:
            time.sleep(self.delay_s)

    def _candidates(self) -> list[str]:
        """Union of pSeq ids across every keyword query, in first-seen order."""
        seqs: list[str] = []
        errors: list[Exception] = []
        for search_type, keyword in _QUERIES:
            try:
                self._collect_query(search_type, keyword, seqs)
            except Exception as exc:  # noqa: BLE001 — one query must not sink the rest
                errors.append(exc)
                log.warning(
                    "mcst_culture: query %s/%s failed: %s: %s",
                    search_type, keyword, type(exc).__name__, str(exc)[:120],
                )
        # Every query failing is the site being down or blocking us — surface
        # it instead of reporting a quiet zero.
        if len(errors) == len(_QUERIES):
            raise errors[0]
        return seqs

    def _collect_query(self, search_type: str, keyword: str, seqs: list[str]) -> None:
        """Walk one keyword query's pages, appending unseen pSeq ids to ``seqs``."""
        previous: list[str] | None = None
        for page in range(1, self.max_pages + 1):
            html = self._get(
                _LIST_URL,
                params={
                    "pType": "전시",
                    "pSearchType": search_type,
                    "pSearchWord": keyword,
                    "pCurrentPage": str(page),
                },
            )
            page_seqs = _parse_list(html)
            seqs.extend(s for s in page_seqs if s not in seqs)
            self._sleep()
            # End of this query's results: an empty page, or the same page
            # served again (an out-of-range page re-serves the last one).
            # Compared against this query's previous page only — a page whose
            # cards were all seen under an earlier keyword is not the end, and
            # later pages may still hold new shows.
            if not page_seqs or page_seqs == previous:
                break
            previous = page_seqs

    def crawl(self) -> Iterable[RawExhibition]:
        for seq in self._candidates():
            url = _DETAIL_URL.format(seq=seq)
            try:
                payload = _parse_detail(self._get(url))
            except Exception:  # noqa: BLE001 — one bad page must not abort the crawl
                payload = None
            self._sleep()
            if payload is None:
                continue
            category = media_category(payload["title"], payload.get("description"))
            if category is None:
                continue
            payload["category"] = category
            yield RawExhibition(
                source=SourceName.MCST_CULTURE,
                source_url=url,
                raw=payload,
            )


register_source(SourceName.MCST_CULTURE, McstCultureExtractor)
