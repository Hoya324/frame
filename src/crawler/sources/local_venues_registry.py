"""Registry of small independent / rental venues crawled by ``local_venues``.

One :class:`LocalVenue` per venue. Verify a new entry with::

    crawler probe-venue <key>

Entries are grouped by region. Keep ``key`` stable — it is only a handle for
probing and logs, but renaming it loses that history. Addresses are the ones
each venue publishes on its own site. Every entry below was probed against the
live site on 2026-11-30.

``photo_only`` is set only for dedicated photography spaces; rental and
multi-genre galleries go through the photo/film keyword gate, so most of their
painting and craft shows are (correctly) dropped and only the photo-club,
graduation and solo photography shows come through.
"""

from __future__ import annotations

from crawler.sources.local_venues import LocalVenue

_SEOUL: tuple[LocalVenue, ...] = (
    # ── 인사동 — the densest cluster of rental galleries in the country ──────
    LocalVenue(
        key="seoul_gallery_index",
        name="갤러리 인덱스",
        region="서울",
        address="서울특별시 종로구 인사동길 45, 3층",
        index_urls=("https://www.galleryindex.co.kr/",),
        link_pattern=r"/(Current|Upcoming)$",
        photo_only=True,
        title_css=".cl_caption .fsize30",
        date_css=".cl_caption",
        body_css=".cl_caption",
    ),
    LocalVenue(
        key="seoul_maru_art_center",
        name="마루아트센터",
        region="서울",
        address="서울특별시 종로구 인사동길 35-4",
        index_urls=(
            "http://www.maruartcenter.co.kr/default/exhibit/exhibit01.php?sub=01",
            "http://www.maruartcenter.co.kr/default/exhibit/exhibit02.php?sub=02",
        ),
        link_pattern=r"com_board_basic=read_form",
        keep_params=("sub", "com_board_basic", "com_board_idx", "com_board_id"),
        encoding="euc-kr",
        title_css="td.board_desc",
        max_items=20,
    ),
    LocalVenue(
        key="seoul_insa_art_center",
        name="인사아트센터",
        region="서울",
        address="서울특별시 종로구 인사동길 41-1",
        index_urls=(
            "http://www.insaartcenter.com/bbs/board.php?bo_table=exhibition_current",
            "http://www.insaartcenter.com/bbs/board.php?bo_table=exhibition_current&future=1",
        ),
        link_pattern=r"bo_table=exhibition_current&wr_id=\d+",
        keep_params=("bo_table", "wr_id"),
        title_strip=("현재 전시",),
        max_items=20,
    ),
    LocalVenue(
        key="seoul_gallery_insaart",
        name="갤러리 인사아트",
        region="서울",
        address="서울특별시 종로구 인사동길 56",
        index_urls=(
            "https://www.galleryinsaart.com/exhibitions-current/",
            "https://www.galleryinsaart.com/",
        ),
        link_pattern=r"/exhibition/[^/]+/?$",
        title_css="h1",
    ),
    LocalVenue(
        key="seoul_insa1010",
        name="갤러리 인사1010",
        region="서울",
        address="서울특별시 종로구 인사동10길 10",
        index_urls=("http://www.insa1010.com/WW",),
        link_pattern=r"bmode=view",
        keep_params=("bmode", "idx", "t"),
        title_strip=("INSA1010",),
    ),
    LocalVenue(
        key="seoul_topohaus",
        name="토포하우스",
        region="서울",
        address="서울특별시 종로구 인사동11길 6",
        index_urls=("https://www.topohaus.com/current-현재전시",),
        link_pattern=r"/post/",
        title_strip=("Topohaus",),
    ),
    # ── 서촌 ────────────────────────────────────────────────────────────────
    LocalVenue(
        key="seoul_the_reference",
        name="더레퍼런스",
        region="서울",
        address="서울특별시 종로구 자하문로24길 44",
        index_urls=("https://the-ref.kr/exhibition.php",),
        link_pattern=r"exhibition\.detail\.php",
        keep_params=("wr_id",),
        photo_only=True,  # photobook shop + photography exhibition space
        title_css=".exSubject .title",
        date_css=".exInfor .date",
        body_css=".txtSec",
        strict_date=True,
    ),
    # ── 마포 ────────────────────────────────────────────────────────────────
    LocalVenue(
        key="seoul_outhouse",
        name="별관 OUTHOUSE",
        region="서울",
        address="서울특별시 마포구 망원로 74 2층",
        index_urls=("https://outhouse.kr/category/Exhibitions",),
        link_pattern=r"outhouse\.kr/entry/",
    ),
    LocalVenue(
        key="seoul_ujeongguk",
        name="탈영역우정국",
        region="서울",
        address="서울특별시 마포구 독막로20길 42",
        index_urls=("https://ujeongguk.com/category/exhibitions/",),
        link_pattern=(
            r"ujeongguk\.com/(?!category|ujeongguk|schedule|archives|space|visit"
            r"|page|tag|author|wp-)[^/?#]+/$"
        ),
        title_strip=("Post Territory Ujeongguk",),
    ),
)

_INCHEON: tuple[LocalVenue, ...] = (
    # Board posts list other posts (with dates) below the post, so the period
    # is only trusted when it is in the post's own title.
    LocalVenue(
        key="incheon_baedari_photo",
        name="사진공간 배다리",
        region="인천",
        address="인천광역시 동구 금곡로 3-1",
        index_urls=("http://www.uram54.com/",),
        link_pattern=r"/info/\?.*idx=\d+",
        keep_params=("idx", "bmode"),
        title_strip=("집현전 배다리 전시안내",),
        open_hours="12:00-18:00, 월요일 휴관",
        strict_date=True,
    ),
)

_BUSAN: tuple[LocalVenue, ...] = (
    LocalVenue(
        key="busan_openspace_bae",
        name="오픈스페이스 배",
        region="부산",
        address="부산광역시 중구 동광길 43",
        index_urls=("http://spacebae.com/category/exhibition/",),
        link_pattern=r"spacebae\.com/(?!category/)[^/?#]+/$",
        title_strip=("Space Bae",),
    ),
    LocalVenue(
        key="busan_space_heem",
        name="공간 힘",
        region="부산",
        address="부산광역시 수영구 수미로50번가길 3",
        index_urls=("https://www.spaceheem.com/exhibition",),
        link_pattern=r"/exhibition/\d+$",
        title_strip=("SPACE HEEM",),
        max_items=3,  # shows are infrequent; older links are years-old archive
    ),
)

_DAEGU: tuple[LocalVenue, ...] = (
    LocalVenue(
        key="daegu_debec_gallery",
        name="대백프라자갤러리",
        region="대구",
        address="대구광역시 중구 명덕로 333 대백프라자 12층",
        index_urls=(
            "http://www.debecgallery.com/~exhibition",
            "http://www.debecgallery.com/~exhibition2",
        ),
        link_pattern=r"~exhibition2?/view\?article_id=\d+",
        keep_params=("article_id",),
        max_items=10,
    ),
)

VENUES: tuple[LocalVenue, ...] = (*_SEOUL, *_INCHEON, *_BUSAN, *_DAEGU)
