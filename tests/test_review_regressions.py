"""Regressions for defects found in the independent review of the 2026-11 change."""

import httpx
import respx

from crawler.enrich.geocoder_google import GoogleMapsGeocoder
from crawler.enrich.translate import backfill_translations
from crawler.sinks.base import SheetName
from crawler.sources._media import photo_practice_category
from crawler.sources.local_venues import LocalVenue, _clean_title
from crawler.sources.mcst_culture import _QUERIES, McstCultureExtractor

_GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"
_MCST_LIST = "https://www.mcst.go.kr/site/s_culture/culture/cultureList.jsp"


# ── photo practice gate ─────────────────────────────────────────────────────


def test_visitor_photography_notice_does_not_make_a_painting_show_a_photo_show():
    note = "김화가 개인전. 유화와 수채 30여 점을 선보인다. 전시장 내 사진 촬영은 가능합니다."
    assert photo_practice_category(note) is None
    assert photo_practice_category("포토존이 마련되어 있으며 사진 및 영상 촬영 금지") is None


def test_english_variants_of_one_word_count_once():
    assert photo_practice_category("photography and photographs of the city") is None
    assert photo_practice_category("photographs made with a large-format camera") == "사진"


def test_a_real_photographers_note_still_passes():
    note = "카메라를 들었을 때 셔터는 생각보다 먼저 눌렸다. 사진 몇 장을 필름으로 다시 찍었다."
    assert photo_practice_category(note) == "사진"


# ── translation split vs. time budget ───────────────────────────────────────


class _Repo:
    def __init__(self, rows):
        self._rows = {SheetName.EXHIBITIONS: rows, SheetName.VENUES: [], SheetName.ARTISTS: []}

    def read_rows(self, sheet):
        return [dict(r) for r in self._rows[sheet]]

    def patch_rows(self, sheet, rows): ...
    def append_rows(self, sheet, rows): ...
    def clear_sheet(self, sheet): ...


def test_split_retry_stops_once_the_time_budget_is_spent():
    """Each failing call burns minutes; after the deadline the queued halves of
    a split must not start (before: 5 calls and double the budget)."""
    clock = {"t": 0.0}

    class AlwaysTimesOut:
        calls = 0

        def translate(self, *a):
            raise AssertionError("unused")

        def translate_batch(self, jobs):
            AlwaysTimesOut.calls += 1
            clock["t"] += 500.0  # 4 attempts x 120 s read timeout
            raise httpx.ReadTimeout("The read operation timed out")

    rows = [{"id": f"e{i}", "title": f"제목{i}", "description": "", "tr": "", "lang": ""}
            for i in range(5)]  # 5 rows x 2 locales = one batch of 10 jobs
    report = backfill_translations(
        _Repo(rows), AlwaysTimesOut(), max_seconds=900.0, now=lambda: clock["t"]
    )

    # t=500 after the full batch, t=1000 after its first half — past the 900 s
    # budget, so nothing further is attempted.
    assert AlwaysTimesOut.calls == 2
    assert report.errors == 10
    assert report.fields_translated == 0


# ── KR Google fallback precision ────────────────────────────────────────────


def _geocode_result(**extra) -> dict:
    result = {"geometry": {"location": {"lat": 37.5, "lng": 127.0},
                           "location_type": "ROOFTOP"}}
    result["geometry"].update(extra.pop("geometry", {}))
    result.update(extra)
    return {"status": "OK", "results": [result]}


@respx.mock
def test_kr_fallback_rejects_guesses_but_japan_behaviour_is_unchanged():
    route = respx.get(_GEOCODE_URL)
    g = GoogleMapsGeocoder(api_key="k")

    route.mock(return_value=httpx.Response(200, json=_geocode_result()))
    assert g.geocode("서울시립 서서울미술관 서울", "KR") == (37.5, 127.0)
    sent = str(route.calls.last.request.url)
    assert "region=kr" in sent and "language=ko" in sent

    # A partial match / area centroid would pin the venue to a city centre.
    route.mock(return_value=httpx.Response(200, json=_geocode_result(partial_match=True)))
    assert g.geocode("알 수 없는 갤러리 서울", "KR") == (None, None)
    approximate = _geocode_result(geometry={"location_type": "APPROXIMATE"})
    route.mock(return_value=httpx.Response(200, json=approximate))
    assert g.geocode("알 수 없는 갤러리 서울", "KR") == (None, None)

    # Japan (the primary Google use) still takes Google's best result.
    assert g.geocode("六本木") == (37.5, 127.0)
    assert "region=jp" in str(route.calls.last.request.url)


# ── title date tail with weekday parens ─────────────────────────────────────


def test_title_date_tail_with_weekdays_is_removed():
    venue = LocalVenue("k", "갤러리", "서울", "주소", ("https://x.test/",))
    assert _clean_title("제10회 회원전 2026.11.13(수) - 11.19(화)", venue) == "제10회 회원전"
    # A weekday paren that is part of a real title is left alone.
    assert _clean_title("일요일(일)의 산책", venue) == "일요일(일)의 산책"


# ── mcst_culture query isolation ────────────────────────────────────────────


@respx.mock
def test_one_failing_keyword_query_does_not_abort_the_source():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["pSearchWord"] == "포토":
            return httpx.Response(503)
        if request.url.params["pCurrentPage"] == "1":
            return httpx.Response(
                200, text='<a href="cultureView.jsp?pSeq=7&amp;pRo=1">x</a>'
            )
        return httpx.Response(200, text="")

    respx.get(_MCST_LIST).mock(side_effect=handler)
    assert McstCultureExtractor(delay_s=0)._candidates() == ["7"]


@respx.mock
def test_every_keyword_query_failing_is_raised():
    import pytest

    route = respx.get(_MCST_LIST).mock(return_value=httpx.Response(503))
    with pytest.raises(httpx.HTTPStatusError):
        McstCultureExtractor(delay_s=0)._candidates()
    assert route.call_count == len(_QUERIES)
