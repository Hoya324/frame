"""Google Maps Geocoding API geocoder.

Returns (lat, lng) on OK, (None, None) on anything else (ZERO_RESULTS,
OVER_QUERY_LIMIT, REQUEST_DENIED, INVALID_REQUEST, UNKNOWN_ERROR).

Tenacity retry covers transient httpx errors only — quota signals come
back as HTTP 200 with `status` in the JSON body, which we treat as
"no match" rather than retrying, since retrying inside the source loop
would just burn quota faster.
"""

from __future__ import annotations

import logging
import os

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

_URL = "https://maps.googleapis.com/maps/api/geocode/json"

log = logging.getLogger(__name__)

# country → (region bias, response language)
_BIAS = {"JP": ("jp", "ja"), "KR": ("kr", "ko")}


def _is_precise(result: dict) -> bool:
    """False for a guess: a partial match, or only an area centroid.

    For an unknown place name Google happily returns the centre of the city or
    district it recognised in the query. Saved as a venue's coordinates that is
    a confident-looking wrong pin, and it is permanent — the geocode backfill
    only revisits venues with *no* coordinates. No pin is the better outcome."""
    if result.get("partial_match"):
        return False
    return (result.get("geometry") or {}).get("location_type") != "APPROXIMATE"


class GoogleMapsGeocoder:
    def __init__(self, api_key: str, timeout: float = 10.0) -> None:
        self._key = api_key
        self._client = httpx.Client(timeout=timeout)

    @classmethod
    def from_env(cls) -> GoogleMapsGeocoder:
        return cls(api_key=os.environ["GOOGLE_MAPS_API_KEY"])

    @retry(
        retry=retry_if_exception_type(httpx.TransportError),
        wait=wait_exponential(multiplier=1, min=1, max=16),
        stop=stop_after_attempt(3),
        reraise=True,
    )
    def _get(self, params: dict) -> dict:
        r = self._client.get(_URL, params=params)
        r.raise_for_status()
        return r.json()

    def geocode(
        self, query: str, country: str = "JP"
    ) -> tuple[float | None, float | None]:
        """Geocode ``query``. ``country`` picks the region/language bias.

        JP (the default — Google is Japan's primary backend) accepts Google's
        best result as before. KR is only ever a second opinion after a Kakao
        miss, usually for a bare "VENUE REGION" query, so it is held to a
        higher bar: see ``_is_precise``."""
        if not query or not query.strip():
            return None, None
        region, language = _BIAS.get(country, _BIAS["JP"])
        data = self._get({
            "address": query,
            "key": self._key,
            "region": region,
            "language": language,
        })
        status = data.get("status")
        if status != "OK":
            # ZERO_RESULTS is an ordinary miss. Anything else (REQUEST_DENIED =
            # bad/unauthorised key or API not enabled, OVER_QUERY_LIMIT = quota)
            # is a configuration problem that would otherwise look exactly like
            # "no match" and silently leave every new venue off the map.
            if status != "ZERO_RESULTS":
                log.warning(
                    "google geocoding returned %s: %s",
                    status, data.get("error_message") or "(no error_message)",
                )
            return None, None
        results = data.get("results") or []
        if not results:
            return None, None
        if country == "KR" and not _is_precise(results[0]):
            return None, None
        loc = results[0]["geometry"]["location"]
        return float(loc["lat"]), float(loc["lng"])

    def close(self) -> None:
        self._client.close()
