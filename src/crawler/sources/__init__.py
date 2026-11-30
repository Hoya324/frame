"""Source extractors: one module per site.

Importing this package triggers registration of every installed source via the
side-effecting `register_source(...)` call at the bottom of each module.
"""

# Order doesn't matter; we just need each module to be imported.
from crawler.sources import (
    acc,  # noqa: F401
    apma,  # noqa: F401
    arko,  # noqa: F401
    art_space_j,  # noqa: F401
    artmap,  # noqa: F401
    canon_gallery,  # noqa: F401
    daegu_art_museum,  # noqa: F401
    etrium,  # noqa: F401
    fujifilm_square,  # noqa: F401
    gallery_bresson,  # noqa: F401
    gallery_kong,  # noqa: F401
    gallery_lux,  # noqa: F401
    gallery_now,  # noqa: F401
    gallery_tosei,  # noqa: F401
    gmoma,  # noqa: F401
    goeun,  # noqa: F401
    ilmin,  # noqa: F401
    ilwoo_space,  # noqa: F401
    koba,  # noqa: F401
    kp_gallery,  # noqa: F401
    local_venues,  # noqa: F401
    mcst_culture,  # noqa: F401
    mmca,  # noqa: F401
    moca_busan,  # noqa: F401
    museum_hanmi,  # noqa: F401
    njp_art_center,  # noqa: F401
    pgi,  # noqa: F401
    photo_sema,  # noqa: F401
    place_m,  # noqa: F401
    ryugaheon,  # noqa: F401
    sangsangmadang,  # noqa: F401
    sema,  # noqa: F401
    tokyo_art_beat,  # noqa: F401
    tokyo_photographic_art_museum,  # noqa: F401
    totem_pole,  # noqa: F401
    zen_foto,  # noqa: F401
)

# BLOCKED in M3: Naver requires either OAuth (Open API) or JS rendering (Playwright).
# Deferred to v1.5. See docs/sources/naver.md for recon details.
# from crawler.sources import naver  # noqa: F401
