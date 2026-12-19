"""Polite HTTP client shared by all fetchers: a descriptive User-Agent, sane
timeouts, a couple of retries, and a tiny on-disk cache so repeated refreshes
(and dev iteration) don't hammer neighbors' sites."""
import hashlib
import os
import time

import requests

from .paths import HTTP_CACHE_DIR

# The one User-Agent every outbound request carries (fetchers, headless renders,
# the geocoder): who we are and where to find us. Nominatim's usage policy
# requires an identifying UA; the project URL is the contact (its About dialog
# says how to reach the maintainer).
USER_AGENT = "AstoriaCalendarBot/1.0 (+https://calendar.astoria.app; community calendar)"


class Http:
    def __init__(self, timeout=15, cache_ttl=900):
        self.timeout = timeout
        self.cache_ttl = cache_ttl  # seconds; 0 disables the cache
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "en-US,en"})
        # epoch until which Reddit's per-IP rate-limit window is exhausted; the
        # reddit fetcher reads/sets this to skip calls that would 429 (shared
        # across all reddit sources in a run).
        self.reddit_blocked_until = 0.0
        # the one subreddit that gets a fresh fetch this run (refresh.pick_reddit_sub
        # rotates it); None = no rotation, every reddit source may fetch.
        self.reddit_chosen_sub = None

    def get_response(self, url, accept=None):
        """Single GET returning the raw Response (no retries, no cache, no raise) —
        for callers that must inspect status/headers, e.g. Reddit rate limits."""
        headers = {"Accept": accept} if accept else None
        return self.session.get(url, timeout=self.timeout, headers=headers)

    def _cache_path(self, url):
        h = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        return os.path.join(HTTP_CACHE_DIR, h)

    def get_text(self, url, accept=None, attempts=3):
        """GET a URL and return response text, using the disk cache when fresh.
        Raises on HTTP/network error (the caller's fetcher catches it). `attempts`
        caps the retry loop — pass 1 for fail-fast callers like the link checker."""
        if self.cache_ttl:
            path = self._cache_path(url)
            try:
                if time.time() - os.path.getmtime(path) < self.cache_ttl:
                    with open(path, encoding="utf-8") as fh:
                        return fh.read()
            except OSError:
                pass

        headers = {"Accept": accept} if accept else None
        last_exc = None
        for attempt in range(attempts):
            try:
                resp = self.session.get(url, timeout=self.timeout, headers=headers)
                resp.raise_for_status()
                # requests defaults to ISO-8859-1 when a text/* response omits a
                # charset, which mangles UTF-8 punctuation; sniff it instead.
                if "charset" not in resp.headers.get("content-type", "").lower():
                    resp.encoding = resp.apparent_encoding or "utf-8"
                text = resp.text
                if self.cache_ttl:
                    os.makedirs(HTTP_CACHE_DIR, exist_ok=True)
                    with open(self._cache_path(url), "w", encoding="utf-8") as fh:
                        fh.write(text)
                return text
            except requests.RequestException as exc:
                last_exc = exc
                time.sleep(1.5 * (attempt + 1))
        raise last_exc

    def get_json(self, url):
        import json
        return json.loads(self.get_text(url, accept="application/json"))

    def post_body_json(self, url, body, headers=None, attempts=3):
        """POST `body` as a JSON document (what Wix's site APIs expect) and return
        the parsed JSON reply. Never cached; retries like get_text; raises on error."""
        last_exc = None
        for attempt in range(attempts):
            try:
                resp = self.session.post(url, json=body, timeout=self.timeout,
                                         headers={"Accept": "application/json",
                                                  **(headers or {})})
                resp.raise_for_status()
                return resp.json()
            except (requests.RequestException, ValueError) as exc:
                last_exc = exc
                time.sleep(1.5 * (attempt + 1))
        raise last_exc

    def post_json(self, url, fields, headers=None, attempts=3):
        """POST `fields` as multipart/form-data (what browser SPAs like Bookmanager
        send) and return the parsed JSON body. Never cached: POST APIs tend to be
        session-bound. Retries like get_text; raises on HTTP/network error."""
        files = {k: (None, str(v)) for k, v in fields.items()}
        last_exc = None
        for attempt in range(attempts):
            try:
                resp = self.session.post(url, files=files, timeout=self.timeout,
                                         headers={"Accept": "application/json",
                                                  **(headers or {})})
                resp.raise_for_status()
                return resp.json()
            except (requests.RequestException, ValueError) as exc:
                last_exc = exc
                time.sleep(1.5 * (attempt + 1))
        raise last_exc
