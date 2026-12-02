"""Read-only: render a JS page in headless Chromium and test CSS selectors against it,
so a curate pass (including the unattended nightly one) can repair a `rendered` fetch
block whose selectors rotted without an arbitrary-python grant.

    .venv/bin/python src/scripts/render_probe.py URL [--wait SEL] [--item SEL] [--select SEL ...] [--html N]

--item SEL      count items and print the first three items' outer HTML (trimmed)
--select SEL    run each selector inside every item (or the whole page) and print matches
--html N        print the first N chars of the rendered <body> text structure
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from bs4 import BeautifulSoup

from scrapers.headless import render_html


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--wait")
    ap.add_argument("--item")
    ap.add_argument("--select", action="append", default=[])
    ap.add_argument("--html", type=int, default=0)
    a = ap.parse_args(argv)
    if not a.url.startswith(("http://", "https://")):
        print("url must be http(s)")
        return 2
    try:
        html = render_html(a.url, wait_for=a.wait)
    except Exception as exc:  # noqa: BLE001
        print(f"render failed: {exc}"[:400])
        return 1
    soup = BeautifulSoup(html, "html.parser")
    scopes = [soup]
    if a.item:
        try:
            scopes = soup.select(a.item)
        except Exception as exc:  # noqa: BLE001
            print(f"bad --item selector: {exc}"[:300])
            return 2
        print(f"{len(scopes)} items match {a.item!r}")
        for el in scopes[:3]:
            print("---\n" + el.prettify()[:2500])
    for sel in a.select:
        print(f"=== {sel!r}")
        for i, scope in enumerate(scopes[:10]):
            try:
                hits = [x.get_text(" ", strip=True)[:120] for x in scope.select(sel)]
            except Exception as exc:  # noqa: BLE001
                print(f"  bad selector: {exc}"[:300])
                break
            print(f"  [{i}] {hits}")
    if a.html:
        body = soup.body or soup
        print(body.prettify()[: a.html])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
