# local_venues — 소규모·대관 전시 공간 (설정 기반)

## 왜 필요한가

동네 갤러리, 대관 전시장, 작은 사진 공간의 전시(예: 연남동 갤러리 이트리움의
최마태 개인전)는 어떤 집계 사이트에도 올라오지 않는다. 구조화된 정보는 그 공간의
홈페이지가 유일하다. 이런 공간은 수백 곳이고 마크업이 제각각이라 사이트마다 모듈을
쓰는 방식은 확장되지 않는다.

그래서 공간 하나를 `LocalVenue` 설정 한 줄로 표현하고, 하나의 추출기
(`src/crawler/sources/local_venues.py`)가 전부 같은 방식으로 크롤링한다.

## 동작

1. `index_urls`를 GET → `link_pattern`(정규식)에 맞는 같은 호스트 링크 수집
   (공간당 최대 `max_items`건).
2. 상세 페이지에서 휴리스틱으로 추출
   - 제목: `title_css` → `og:title` → `<h1>` → `<title>` (사이트명 접미사 제거)
   - 기간: `date_css` 또는 본문 전체에서 첫 날짜 범위.
     `2026.11.04 ~ 11.12`, `2026-11-04 ~ 2026-11-12`, `2026/11/4 - 2026/11/12`,
     `2026년 11월 4일(수) ~ 11월 12일` 모두 인식.
   - 포스터: `og:image` → 본문 첫 이미지
   - 설명: `body_css` 문단 → meta description
   - 제목이나 기간이 없으면 건너뜀(공지글일 가능성이 높고, 기간 없이는 타임라인에
     둘 수 없음).
3. 게이트: `photo_only=True`(사진 전문 공간)는 전부 수집. 그 외는 사진/영상 키워드
   게이트 → 실패 시 작가 노트용 느슨한 게이트(`photo_practice_category`: 카메라·
   셔터·필름 등 서로 다른 사진 용어 2개 이상).

JavaScript는 실행하지 않는다. 인스타그램·네이버 블로그·JS 전용(Wix 등) 페이지는
대상이 될 수 없다.

## 실패 격리

공간 하나가 죽거나 개편돼도 나머지 수집은 계속된다(공간별 오류는 경고 로그).
**모든** 공간이 실패했을 때만 소스 전체가 실패로 보고된다.

## 공간 추가하기

`src/crawler/sources/local_venues_registry.py`의 `VENUES`에 항목을 추가하고 확인:

```bash
crawler probe-venue <key>     # 한 곳
crawler probe-venue           # 전체
```

새 모듈·enum·픽스처는 필요 없다. 주소는 공간 홈페이지에 적힌 실제 주소를 쓴다
(지오코딩에 사용).

## 관련 소스

- `etrium` — JSON API가 있는 갤러리 이트리움은 전용 모듈
  (`src/crawler/sources/etrium.py`).
- `mcst_culture` — 문화체육관광부 문화예술 일정(문화포털 피드). 전국 공공·민간
  공간이 직접 등록하는 목록에서 사진/영상 전시만 수집
  (`src/crawler/sources/mcst_culture.py`, 모듈 docstring에 URL·마크업 정리).
- `kp_gallery` — KP Gallery(후암동 사진 갤러리) 전용 모듈.
