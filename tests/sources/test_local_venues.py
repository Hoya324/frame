"""Config-driven small-venue extractor: heuristics, gating, failure isolation."""

import httpx
import pytest
import respx

from crawler.models import SourceName
from crawler.sources._media import photo_practice_category
from crawler.sources.local_venues import (
    LocalVenue,
    LocalVenuesExtractor,
    canonical_url,
    find_date_range,
    parse_detail,
    parse_index,
)
from crawler.sources.local_venues_registry import VENUES

_PROSE = "작가는 십 년 동안 골목을 걸으며 사라지는 풍경을 흑백 필름 카메라로 기록해 왔다. " * 2


def _venue(**overrides) -> LocalVenue:
    base = dict(
        key="seoul_test",
        name="갤러리 테스트",
        region="서울",
        address="서울특별시 마포구 동교로 1",
        index_urls=("https://gallery.test/exhibitions",),
        link_pattern=r"/exhibitions/\d+$",
    )
    return LocalVenue(**{**base, **overrides})


@pytest.mark.parametrize(
    "text",
    [
        "2026.11.04 ~ 11.12",
        "2026. 11. 04 (WED) - 2026. 11. 12 (THU)",
        "2026-11-04 ~ 2026-11-12",
        "2026/11/4 - 2026/11/12",
        "전시기간: 2026년 11월 4일(수) ~ 11월 12일(목)",
        "2026년 11월 4일부터 2026년 11월 12일",
    ],
)
def test_find_date_range_accepts_common_korean_site_formats(text):
    assert find_date_range(text) == "2026.11.04~2026.11.12"


def test_find_date_range_rolls_a_yearless_end_over_new_year():
    assert find_date_range("2026.12.30 - 01.11") == "2026.12.30~2027.01.11"
    assert find_date_range("2026 11/25 – 11/30") == "2026.11.25~2026.11.30"
    # Same-month inversion is a typo on the page, not a rollover → no row.
    assert find_date_range("2026. 11. 11 - 11. 6") is None


def test_clean_title_strips_board_breadcrumbs_and_date_tails():
    from crawler.sources.local_venues import _clean_title

    v = _venue(name="인사아트센터", title_strip=("현재 전시",))
    assert _clean_title("홍길동 사진전 > 현재 전시 | 인사아트센터", v) == "홍길동 사진전"
    assert _clean_title("박OO 개인전 2026. 10. 28 - 11. 2", v) == "박OO 개인전"


def test_find_date_range_ignores_single_dates():
    assert find_date_range("작성일 2026-11-04 조회 12") is None


def test_canonical_url_drops_session_params_but_keeps_post_id():
    url = canonical_url(
        "https://g.test/bbs/board.php",
        "board.php?bo_table=exh&wr_id=7&page=2&PHPSESSID=abc#top",
        keep_params=("bo_table", "wr_id"),
    )
    assert url == "https://g.test/bbs/board.php?bo_table=exh&wr_id=7"


def test_parse_index_keeps_only_matching_same_host_links():
    html = """
      <a href="/exhibitions/12">a</a><a href="/exhibitions/12#x">dup</a>
      <a href="/exhibitions/11">b</a><a href="/notice/3">notice</a>
      <a href="https://instagram.com/exhibitions/9">off-site</a>
      <a href="javascript:void(0)">js</a>"""
    assert parse_index(html, "https://gallery.test/exhibitions", _venue()) == [
        "https://gallery.test/exhibitions/12",
        "https://gallery.test/exhibitions/11",
    ]


def test_parse_detail_reads_title_dates_poster_and_prose():
    html = f"""<head><meta property="og:title" content="골목의 시간 | 갤러리 테스트">
      <meta property="og:image" content="/files/poster.jpg"></head>
      <body><article><h1>골목의 시간</h1>
      <p>전시기간 2026년 11월 4일(수) ~ 11월 12일(목)</p><p>{_PROSE}</p></article></body>"""
    payload = parse_detail(html, "https://gallery.test/exhibitions/12", _venue())
    assert payload is not None
    assert payload["title"] == "골목의 시간"  # site-name suffix stripped
    assert payload["date_range"] == "2026.11.04~2026.11.12"
    assert payload["poster_image_url"] == "https://gallery.test/files/poster.jpg"
    assert payload["category"] == "사진"  # 필름 + 카메라 → practice gate
    assert payload["venue_name"] == "갤러리 테스트"
    assert "골목을 걸으며" in payload["description"]


def test_parse_detail_gates_non_photo_show_unless_venue_is_photo_only():
    html = """<body><article><h1>겹</h1><p>2026.11.04 ~ 2026.11.12</p>
      <p>유화 물감을 겹겹이 쌓아 올린 회화 신작을 선보이는 개인전이다. 작가는 색의 층위를
      탐구해 왔다.</p></article></body>"""
    url = "https://gallery.test/exhibitions/1"
    assert parse_detail(html, url, _venue()) is None
    assert parse_detail(html, url, _venue(photo_only=True))["category"] == "사진"


def test_parse_detail_skips_pages_without_a_date_range():
    html = f"<body><article><h1>휴관 안내</h1><p>{_PROSE}</p></article></body>"
    assert parse_detail(html, "https://gallery.test/exhibitions/1", _venue()) is None


def test_strict_date_ignores_neighbouring_posts_listed_under_the_post():
    html = f"""<body><article><h1>가을 사진전 9.01~9.06</h1><p>{_PROSE}</p></article>
      <ul class="other-posts"><li>지난 전시 2026.05.08 ~ 2026.05.31</li></ul></body>"""
    url = "https://gallery.test/exhibitions/1"
    # Default: the fallback wrongly adopts the neighbour's period.
    assert parse_detail(html, url, _venue())["date_range"] == "2026.05.08~2026.05.31"
    assert parse_detail(html, url, _venue(strict_date=True, date_css=".period")) is None


def test_period_in_title_tail_is_used_before_the_page_fallback():
    html = f"""<body><article><h1>골목의 시간 2026.11.04 ~ 11.12</h1><p>{_PROSE}</p>
      </article><p>지난 전시 2026.05.08 ~ 2026.05.31</p></body>"""
    payload = parse_detail(html, "https://gallery.test/exhibitions/1", _venue())
    assert payload["title"] == "골목의 시간"
    assert payload["date_range"] == "2026.11.04~2026.11.12"


def test_photo_practice_gate_needs_two_distinct_terms():
    assert photo_practice_category("사진을 참고해 그린 회화") is None
    assert photo_practice_category("카메라를 들고 셔터를 눌렀다") == "사진"
    assert photo_practice_category(None) is None


@respx.mock
def test_one_broken_venue_does_not_cost_the_others_their_crawl():
    good = _venue(key="good")
    bad = _venue(
        key="bad", name="닫힌 갤러리", index_urls=("https://closed.test/exhibitions",)
    )
    respx.get("https://closed.test/exhibitions").mock(return_value=httpx.Response(500))
    respx.get("https://gallery.test/exhibitions").mock(
        return_value=httpx.Response(200, text='<a href="/exhibitions/12">x</a>')
    )
    respx.get("https://gallery.test/exhibitions/12").mock(
        return_value=httpx.Response(
            200,
            text=f"<body><article><h1>골목의 시간</h1>"
            f"<p>2026.11.04 ~ 11.12</p><p>{_PROSE}</p></article></body>",
        )
    )

    extractor = LocalVenuesExtractor(venues=[bad, good], delay_s=0)
    raws = list(extractor.crawl())

    assert [r.raw["title"] for r in raws] == ["골목의 시간"]
    assert raws[0].source is SourceName.LOCAL_VENUES
    assert list(extractor.venue_errors) == ["bad"]


@respx.mock
def test_raises_when_every_venue_fails():
    respx.get("https://closed.test/exhibitions").mock(return_value=httpx.Response(500))
    bad = _venue(key="bad", index_urls=("https://closed.test/exhibitions",))
    with pytest.raises(RuntimeError, match="all 1 local venues failed"):
        list(LocalVenuesExtractor(venues=[bad], delay_s=0).crawl())


def test_registry_entries_are_well_formed():
    keys = [v.key for v in VENUES]
    assert len(keys) == len(set(keys)), "duplicate venue key"
    regions = {
        "서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종", "경기",
        "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주",
    }
    for v in VENUES:
        assert v.name and v.address, v.key
        assert v.region in regions, f"{v.key}: unknown region {v.region!r}"
        assert v.index_urls and all(u.startswith("http") for u in v.index_urls), v.key
        assert 1 <= v.max_items <= 20, v.key


@respx.mock
def test_venue_whose_every_detail_page_fails_is_reported_not_silently_empty():
    respx.get("https://gallery.test/exhibitions").mock(
        return_value=httpx.Response(
            200, text='<a href="/exhibitions/1">a</a><a href="/exhibitions/2">b</a>'
        )
    )
    respx.get(url__regex=r"https://gallery\.test/exhibitions/\d+").mock(
        return_value=httpx.Response(403)
    )
    extractor = LocalVenuesExtractor(venues=[_venue()], delay_s=0)
    with pytest.raises(RuntimeError, match="all 2 detail pages failed"):
        list(extractor.crawl_venue(_venue()))
    # …and through crawl() it lands in venue_errors / the all-failed safeguard.
    with pytest.raises(RuntimeError, match="all 1 local venues failed"):
        list(extractor.crawl())
    assert "seoul_test" in extractor.venue_errors
