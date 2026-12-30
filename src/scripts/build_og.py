"""Render src/web/og.png, the 1200x630 link-preview card every page shares.

Run: python3 src/scripts/build_og.py   (needs `chromium` on PATH and network
for the Google Fonts the site itself uses)

The card is the masthead restated at card size: the eyebrow, the site name,
the one-line blurb, and the masthead's own Hell Gate illustration (the SVG
below is copied from src/web/index.html; the colours are style.css's). It is
generated rather than hand-exported so it can be re-cut when the name or the
art changes. Two things the first hand-made card got wrong, both fixed here:

- The name was lowercase. The site has been "Astoria Community Calendar",
  title-cased everywhere, since 2026-08-14 (see CLAUDE.md).
- The blurb ran into the bridge. The art now sits in its own lower-right
  corner and the blurb is capped short of it.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.normpath(os.path.join(HERE, "..", "web", "og.png"))

ART = """<svg class="art" viewBox="0 0 560 170" fill="none" aria-hidden="true">
  <circle class="art-sun" cx="305" cy="102" r="31"/>
  <g class="art-trees" stroke-width="1.8">
    <path d="M34 150 v-22"/><circle cx="34" cy="120" r="11"/>
    <path d="M60 150 v-28"/><circle cx="60" cy="116" r="13"/>
    <path d="M84 150 v-18"/><circle cx="84" cy="126" r="9"/>
  </g>
  <g class="art-bridge" stroke-width="2" stroke-linejoin="round" stroke-linecap="round">
    <path d="M150 128 v-74 h30 v74"/>
    <path d="M430 128 v-74 h30 v74"/>
    <path d="M150 54 v-8 h30 v8"/><path d="M430 54 v-8 h30 v8"/>
    <path d="M165 128 C 230 46, 380 46, 445 128" stroke-width="2.6"/>
    <path d="M150 116 H460" stroke-width="2"/>
  </g>
  <g class="art-hangers" stroke-width="1">
    <path d="M200 79 V116"/><path d="M245 62 V116"/><path d="M305 56 V116"/><path d="M365 62 V116"/><path d="M410 79 V116"/>
  </g>
  <g class="art-river" stroke-width="1.6" stroke-linecap="round">
    <path d="M120 150 q22 -7 44 0 t44 0 t44 0 t44 0 t44 0 t44 0 t44 0"/>
    <path d="M150 161 q22 -6 44 0 t44 0 t44 0 t44 0 t44 0 t44 0"/>
  </g>
</svg>"""

HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8">
<link href="https://fonts.googleapis.com/css2?family=Source+Serif+4:opsz,wght@8..60,700&family=Inter:wght@400;700&display=swap" rel="stylesheet">
<style>
  html, body { margin: 0; width: 1200px; height: 630px; overflow: hidden; }
  body {
    background: linear-gradient(168deg, #e7f0ea 0%, #eaf3f4 34%, #f6faf6 66%, #fbfcfa 100%);
    font-family: Inter, sans-serif; color: #1b1d1a;
  }
  .card {
    position: absolute; inset: 26px; border: 3px solid #15543b; border-radius: 22px;
    overflow: hidden;
  }
  .eyebrow {
    position: absolute; left: 64px; top: 70px; margin: 0;
    font-weight: 700; font-size: 22px; letter-spacing: 0.2em; color: #15543b;
  }
  h1 {
    position: absolute; left: 60px; top: 118px; margin: 0;
    font-family: "Source Serif 4", serif; font-weight: 700; font-size: 118px;
    line-height: 1.0; letter-spacing: -0.02em;
  }
  .sub {
    position: absolute; left: 64px; bottom: 70px; margin: 0; width: 500px;
    font-size: 29px; line-height: 1.38; color: #585c54;
  }
  .art { position: absolute; right: 36px; bottom: 34px; width: 560px; height: 170px; }
  .art-sun { fill: #e3a24c; opacity: 0.5; }
  .art-trees { stroke: #2e7d5b; opacity: 0.55; }
  .art-bridge { stroke: #15543b; opacity: 0.62; }
  .art-hangers { stroke: #15543b; opacity: 0.38; }
  .art-river { stroke: #5b93b8; opacity: 0.55; }
</style></head>
<body><div class="card">
  <p class="eyebrow">QUEENS, NEW YORK</p>
  <h1>Astoria Community<br>Calendar</h1>
  <p class="sub">A lovingly kept calendar of gatherings, groups, and <span style="white-space: nowrap">goings-on</span> around the neighborhood.</p>
  ART
</div></body></html>
""".replace("ART", ART)


def main():
    with tempfile.TemporaryDirectory(prefix="og-") as tmp:
        page = os.path.join(tmp, "og.html")
        with open(page, "w", encoding="utf-8") as fh:
            fh.write(HTML)
        profile = os.path.join(tmp, "profile")
        subprocess.run(
            ["chromium", "--headless=new", "--no-sandbox", "--disable-gpu",
             "--hide-scrollbars", f"--user-data-dir={profile}",
             "--window-size=1200,630", "--virtual-time-budget=8000",
             f"--screenshot={OUT}", f"file://{page}"],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=120)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    sys.exit(main())
