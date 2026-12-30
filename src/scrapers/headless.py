"""Headless render helper — for JS-rendered sites (Squarespace/Wix/WordPress
calendars) that build their event list client-side and expose no feed. Drives the
system Chromium via Playwright with a network-idle wait + scrolling so lazy-loaded
content is present (unlike `chromium --dump-dom`, which flakes on lazy load).

Slow (~10-15s/page), so reserve it for high-value sources via dedicated fetchers.
Import is lazy so the rest of the pipeline runs even if Playwright isn't installed.
"""
import os
import shutil

from .http import USER_AGENT

# The system browser Playwright drives (no bundled download). CHROMIUM_PATH wins;
# otherwise the first of these found on PATH; otherwise the Debian location.
CHROMIUM = (os.environ.get("CHROMIUM_PATH")
            or next((p for p in map(shutil.which, ("chromium", "chromium-browser",
                                                   "google-chrome", "google-chrome-stable")) if p), None)
            or "/usr/bin/chromium")


def render_html(url, scroll=4, timeout=45000, wait_for=None, min_count=1, attempts=2):
    """Return the fully-rendered HTML of `url`, or raise. Scrolls to trigger lazy
    loading and re-waits for network idle to catch AJAX-loaded lists. Optionally
    waits until `wait_for` (a CSS selector) has at least `min_count` matches — use
    for AJAX calendars (EventON etc.) that populate after first paint. Retries once
    on transient navigation errors (a fresh browser per attempt)."""
    last_exc = None
    for _ in range(attempts):
        try:
            return _render_once(url, scroll, timeout, wait_for, min_count)
        except Exception as exc:  # noqa: BLE001 — transient nav/crash; retry fresh
            last_exc = exc
    raise last_exc


def _render_once(url, scroll, timeout, wait_for, min_count):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        # Keep Chromium's own sandbox ON: it renders arbitrary third-party pages.
        # Playwright adds --no-sandbox unless chromium_sandbox=True. Verified on
        # the production host (2026-10-02) as the service user and under the dupe job's
        # NoNewPrivileges=yes unit, where it uses unprivileged user namespaces.
        browser = p.chromium.launch(
            executable_path=CHROMIUM,
            chromium_sandbox=True,
            args=["--disable-gpu", "--disable-dev-shm-usage"])
        try:
            page = browser.new_page(user_agent=USER_AGENT)
            try:
                page.goto(url, wait_until="networkidle", timeout=timeout)
            except Exception:  # noqa: BLE001 — never idled; settle and continue
                page.goto(url, wait_until="load", timeout=timeout)
                page.wait_for_timeout(3000)
            for _ in range(scroll):
                page.mouse.wheel(0, 4000)
                page.wait_for_timeout(700)
            try:  # let any scroll/AJAX-triggered requests settle
                page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:  # noqa: BLE001
                pass
            if wait_for:
                # poll until enough items are present (AJAX lists trickle in)
                for _ in range(12):
                    if page.locator(wait_for).count() >= min_count:
                        break
                    page.wait_for_timeout(1000)
            return page.content()
        finally:
            browser.close()
