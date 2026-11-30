"""mcst_culture / kp_gallery / etrium — markup mirrors the live pages (2026-11-30)."""

import httpx
import respx

from crawler.models import SourceName
from crawler.normalize import normalize_exhibition
from crawler.sources.etrium import EtriumExtractor
from crawler.sources.kp_gallery import KpGalleryExtractor
from crawler.sources.mcst_culture import McstCultureExtractor, _parse_fee

# ── mcst_culture ────────────────────────────────────────────────────────────

_MCST_LIST = "https://www.mcst.go.kr/site/s_culture/culture/cultureList.jsp"
_MCST_VIEW = "https://www.mcst.go.kr/site/s_culture/culture/cultureView.jsp"


def _mcst_list(seqs: list[int]) -> str:
    cards = "".join(
        f'<li><a href="cultureView.jsp?pSeq={s}&amp;pRo={i}">'
        f'<p class="sub-tit">card {s}</p></a></li>'
        for i, s in enumerate(seqs, 1)
    )
    # The "오늘의 공연" strip links detail pages WITHOUT pRo — must be ignored.
    return (
        '<a href="/site/s_culture/culture/cultureView.jsp?pSeq=999">[음악] 송년 음악회</a>'
        f"<ul>{cards}</ul>"
    )


def _mcst_detail(title: str, genre: str, place: str, fee: str, body: str) -> str:
    return f"""
    <div class="culture_view">
      <div class="imgWrap"><div class="img">
        <img src="/attachFiles/cultureInfoCourt/monthServ/1.jpg" alt=""></div></div>
      <div class="board_detail"><h3 class="board_tit">{title}</h3>
        <dl><dt>분야</dt><dd>{genre}</dd>
            <dt>기간</dt><dd>2026.06.16.~2027.03.01.</dd>
            <dt>시간</dt><dd>-</dd>
            <dt>장소</dt><dd>{place}</dd>
            <dt>요금</dt><dd>{fee}</dd></dl></div></div>
    <div class="view_con"><h3 class="title02">전시소개</h3>
      <p>{body}</p>
      <div class="culture-guide"><p>해당 공연·전시 프로그램은 변경될 수 있습니다.</p></div>
    </div>"""


@respx.mock
def test_mcst_culture_keeps_only_media_shows_from_search_candidates():
    def list_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["pType"] == "전시"
        # Every query lists the same two cards on page 1; page 2 is empty.
        first = request.url.params["pCurrentPage"] == "1"
        return httpx.Response(200, text=_mcst_list([71068, 78705] if first else []))

    prose = "제주의 오름과 바람을 평생 기록한 작가의 작품을 기증받아 선보이는 자리이다. " * 3
    details = {
        "71068": _mcst_detail(
            "찰나의 영원, 제주를 담다 - 고 김영갑 작가 기증 사진전",
            "전시", "제주 | 국립제주박물관", "무료", prose,
        ),
        # Painting show that only matched the loose body search → gated out.
        "78705": _mcst_detail(
            "사유적 풍경", "전시", "서울 | 갤러리 그림손", "무료",
            "작가는 도시와 하늘이 맞닿는 풍경을 그린다. 전시장 내 사진 촬영 가능합니다. " * 2,
        ),
    }
    respx.get(_MCST_LIST).mock(side_effect=list_handler)
    respx.get(_MCST_VIEW).mock(
        side_effect=lambda r: httpx.Response(200, text=details[r.url.params["pSeq"]])
    )

    raws = list(McstCultureExtractor(delay_s=0).crawl())

    assert [r.raw["title"] for r in raws] == [
        "찰나의 영원, 제주를 담다 - 고 김영갑 작가 기증 사진전"
    ]
    raw = raws[0]
    assert raw.source is SourceName.MCST_CULTURE
    assert str(raw.source_url).endswith("cultureView.jsp?pSeq=71068")
    assert raw.raw["venue_region"] == "제주"
    assert raw.raw["venue_name"] == "국립제주박물관"
    assert raw.raw["category"] == "사진"
    assert raw.raw["poster_image_url"].startswith("https://www.mcst.go.kr/attachFiles/")
    assert "변경될 수 있습니다" not in raw.raw["description"]  # boilerplate removed
    assert "open_hours" not in raw.raw  # "-" placeholder dropped

    n = normalize_exhibition(raw)
    assert (n.start_date.isoformat(), n.end_date.isoformat()) == ("2026-06-16", "2027-03-01")
    assert n.fee_type.value == "free"


def test_mcst_title_entities_are_unescaped():
    from crawler.sources.mcst_culture import _parse_detail

    title = "기념전시 「산수&amp;middot;격물」"
    html = _mcst_detail(title, "전시", "서울 | 박노수미술관", "-", "x")
    assert _parse_detail(html)["title"] == "기념전시 「산수·격물」"


def test_mcst_fee_parsing():
    assert _parse_fee("무료") == {"fee_text": "무료"}
    paid = _parse_fee("성인 5,000원 / 청소년 3,000원")
    assert (paid["price_min"], paid["price_max"]) == (3000, 5000)


# ── kp_gallery ──────────────────────────────────────────────────────────────

_KP_DETAIL = """
<head><meta property="og:title" content="PHYSICAL LANDSCAPE | KP Gallery">
<meta property="og:image" content="https://kpgallery.co.kr/wp-content/uploads/og.jpg"></head>
<div class="single_exhibition"><div class="title_top">
  <h1 class="second_font">PHYSICAL LANDSCAPE</h1>
  <div class="value_mid"><span class="exhibition-date">2026. 11. 18</span>&nbsp;&#45;&nbsp;
    <span class="exhibition-date">2026. 12. 10</span></div></div>
  <div class="exhibition_content"><div class="wrap_content">
    <div class="feature_img"><img src="https://kpgallery.co.kr/wp-content/uploads/poster.jpg"></div>
    <p>한국 현대 사진예술의 토대를 만들고 고요의 사진미학을 평생에 걸쳐 추구했던 한정식의
    미공개 유작을 소개하는 전시가 KP Gallery에서 개최된다.</p></div></div></div>
"""


@respx.mock
def test_kp_gallery_dedupes_links_across_home_and_list():
    home = (
        '<a href="https://kpgallery.co.kr/exhibition/physical-landscape">Click Here</a>'
        '<a href="https://kpgallery.co.kr/exhibition/">all</a>'
        '<a href="https://kpgallery.co.kr/event/open-critic/">program</a>'
    )
    listing = '<a href="https://kpgallery.co.kr/exhibition/physical-landscape/?back=ago">x</a>'
    respx.get("https://kpgallery.co.kr/").mock(return_value=httpx.Response(200, text=home))
    respx.get("https://kpgallery.co.kr/exhibitions/").mock(
        return_value=httpx.Response(200, text=listing)
    )
    detail = respx.get("https://kpgallery.co.kr/exhibition/physical-landscape/").mock(
        return_value=httpx.Response(200, text=_KP_DETAIL)
    )

    raws = list(KpGalleryExtractor(delay_s=0).crawl())

    assert detail.call_count == 1
    assert len(raws) == 1
    raw = raws[0].raw
    assert raw["title"] == "PHYSICAL LANDSCAPE"
    assert raw["date_range"] == "2026.11.18~2026.12.10"
    assert raw["category"] == "사진"
    assert raw["poster_image_url"].endswith("poster.jpg")
    assert "한정식" in raw["description"]


# ── etrium ──────────────────────────────────────────────────────────────────

_ETRIUM_CURRENT = """
<div class="exhibition-detail"><div class="tab-body"><div class="tab-content">
  <div class="intro-info"><div class="intro-info-tit">
    <div class="callout"><div class="callout-txt">《존재의 결》展</div></div>
    <div class="callout"><div class="callout-txt"></div></div></div>
    <p class="intro-info-date">2026. 11. 18 (WED) - 2026. 12. 06 (SUN)</p></div>
  <p>캔버스 위에 물감을 겹겹이 쌓아 올려 존재의 결을 드러내는 회화 작업을 선보인다.
  작가는 오랜 시간 붓질을 반복하며 화면의 깊이를 만들어 왔다.</p>
</div></div></div>
"""

_ETRIUM_NOTE = (
    "카메라를 들었을 때, 한 사람이 우연히 내 프레임 안으로 걸어 들어왔다.\r\n\r\n"
    "셔터는 대개 생각보다 먼저 눌렸다. 디지털로 찍은 사진 가운데 몇 장을 골라 "
    "포트라 160 필름으로 다시 찍었다."
)


@respx.mock
def test_etrium_catches_a_small_photo_show_and_drops_painting():
    respx.get("https://etrium.art/exhibition/current").mock(
        return_value=httpx.Response(200, text=_ETRIUM_CURRENT)
    )
    respx.get("https://etrium.art/api/exhibition/upcoming").mock(
        return_value=httpx.Response(200, json={"content": []})
    )
    respx.get("https://etrium.art/api/exhibition/past").mock(
        return_value=httpx.Response(200, json={"content": [
            {
                "id": 39,
                "title": "최마태 《WHILE IT LASTS : 언젠가 사라질 것들》",
                "title2": "",
                "content": _ETRIUM_NOTE,
                "startDate": "2026-11-04T00:00:00",
                "endDate": "2026-11-12T00:00:00",
                "referURL": "/content-disposition/inline/exhibition/mobile/202610/a.jpg",
            },
            {
                "id": 38,
                "title": "황정란 《오래 바라본 풍경》",
                "content": "오래 바라본 풍경을 유화로 옮긴 회화 연작을 소개한다. " * 3,
                "startDate": "2026-10-21T00:00:00",
                "endDate": "2026-10-26T00:00:00",
                "referURL": None,
            },
        ]})
    )

    raws = list(EtriumExtractor(delay_s=0).crawl())

    # The note never says "사진전" — it is caught by the practice-vocabulary gate.
    assert [r.raw["title"] for r in raws] == ["최마태 《WHILE IT LASTS : 언젠가 사라질 것들》"]
    raw = raws[0]
    assert str(raw.source_url) == "https://etrium.art/exhibition/past/39"
    assert raw.raw["artists"] == ["최마태"]
    assert raw.raw["venue_name"] == "갤러리 이트리움"
    assert raw.raw["poster_image_url"] == (
        "https://etrium.art/content-disposition/inline/exhibition/mobile/202610/a.jpg"
    )
    n = normalize_exhibition(raw)
    assert (n.start_date.isoformat(), n.end_date.isoformat()) == ("2026-11-04", "2026-11-12")
    assert n.medium.value == "photo"


@respx.mock
def test_mcst_pagination_continues_past_a_page_of_already_seen_cards():
    """A later keyword's page 1 can be entirely cards an earlier keyword already
    returned; its page 2 may still hold new shows and must be fetched."""
    def list_handler(request: httpx.Request) -> httpx.Response:
        page = request.url.params["pCurrentPage"]
        second_query = (
            request.url.params["pSearchType"] == "01"
            and request.url.params["pSearchWord"] == "포토"
        )
        if page == "1":
            return httpx.Response(200, text=_mcst_list([1]))
        if page == "2" and second_query:
            return httpx.Response(200, text=_mcst_list([2]))
        # Out-of-range pages re-serve the query's last page.
        return httpx.Response(200, text=_mcst_list([2] if second_query else [1]))

    respx.get(_MCST_LIST).mock(side_effect=list_handler)
    assert McstCultureExtractor(delay_s=0, max_pages=5)._candidates() == ["1", "2"]
