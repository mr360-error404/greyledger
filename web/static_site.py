"""Builds Greyledger as plain HTML files for GitHub Pages, so search engines can read every page.

    python -m web.static_site [out_dir]     default out_dir: _site

The Streamlit app draws its pages with JavaScript, which search engines don't run: to Google it is an empty
page. This renders the same pages (web.render) to static files instead: the home page, the track record, the
method page, and one page per IPO that stays up after the IPO lists. The interactive Analyzer stays on Streamlit
and is linked from the menu.

IPO pages survive listing because data/ipo_archive.json keeps the last pre-listing snapshot of every IPO
(updated by web.snapshot on each run).
"""
import html
import json
import os
import re
import sys
from datetime import datetime

from ipo.ledger import IST
from web import render, snapshot

SITE = "https://mr360-error404.github.io/greyledger/"
BASE = "/greyledger/"
APP = "https://greyledger.streamlit.app/"
GOOGLE_VERIFY = "WZqvr6_cTgsd3713iMmFqVBd_LitzwCsPQo2H5nijow"  # Google Search Console ownership (not a secret)
ARCHIVE = os.path.join(os.path.dirname(snapshot.SNAPSHOT), "ipo_archive.json")
FAVICON = ("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E"
           "%3Crect width='16' height='16' fill='%23111'/%3E%3Crect x='4' y='4' width='8' height='8' fill='%23c8211b'/%3E%3C/svg%3E")


def links(page, have=()):
    """Turn the Streamlit query-string links into real paths (and the Analyzer into the Streamlit app).
    An IPO without a static page (it listed before the archive began) links to the Analyzer instead."""
    page = re.sub(r'href="\?page=analyzer&(?:amp;)?ipo=([^"&]+)"', lambda m: f'href="{APP}?page=analyzer&amp;ipo={m.group(1)}"', page)
    page = re.sub(r'href="\?page=analyzer"', f'href="{APP}?page=analyzer"', page)
    page = re.sub(r'href="\?ipo=([^"&]+)"', lambda m: f'href="{BASE}ipo/{m.group(1)}/"' if m.group(1) in have
                  else f'href="{APP}?page=analyzer&amp;ipo={m.group(1)}"', page)
    page = re.sub(r'href="\?page=(track|method)"', lambda m: f'href="{BASE}{m.group(1)}/"', page)
    page = page.replace('href="?"', f'href="{BASE}"')
    return page.replace(' target="_self"', "")


def doc(path, title, description, body, have=()):
    url = SITE + path
    e = html.escape
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)}</title>
<meta name="description" content="{e(description)}">
<link rel="canonical" href="{e(url)}">
<meta name="google-site-verification" content="{GOOGLE_VERIFY}">
<link rel="icon" href="{FAVICON}">
<meta property="og:type" content="website"><meta property="og:site_name" content="Greyledger">
<meta property="og:title" content="{e(title)}"><meta property="og:description" content="{e(description)}">
<meta property="og:url" content="{e(url)}"><meta name="twitter:card" content="summary">
</head><body style="margin:0;background:#fff">
{links(body, have)}
</body></html>"""


def load_archive():
    if not os.path.exists(ARCHIVE):
        return {}
    with open(ARCHIVE, encoding="utf-8") as f:
        return json.load(f)


def update_archive(ipos, save=True):
    """Keep the newest snapshot of every IPO, so its page outlives the live list. Returns the archive.
    web.snapshot saves it on every run (the daily job commits it); the site build only merges in memory."""
    arch = load_archive()
    for c in ipos:
        arch[c["slug"]] = c
    if save:
        os.makedirs(os.path.dirname(ARCHIVE), exist_ok=True)
        with open(ARCHIVE, "w", encoding="utf-8") as f:
            json.dump(arch, f, ensure_ascii=False)
    return arch


def _pct(x):
    return "no grey market price yet" if x is None else f"{x:+.1f}%"


def ipo_description(c, rec):
    p, v = c["prediction"], c["verdict"]
    kind = "SME IPO" if c.get("sme") else "IPO"
    lst = ("no listing-day rating yet" if v["listing"]["label"] == "Not enough data"
           else f"rated {v['listing']['label']} for listing day")
    lt = ("no long-term rating yet" if v["long_term"]["label"] == "Not enough data"
          else f"rated {v['long_term']['label']} for holding")
    bits = [f"{c['name']} {kind}: {lst}, {lt}."]
    if p.get("gain_mid") is not None:
        bits.append(f"Grey market premium {_pct(c.get('gmp_pct'))}, expected listing gain {_pct(p['gain_mid'])} "
                    f"({p['gain_low']:+.0f}% to {p['gain_high']:+.0f}%), chance of a gain {p['p_positive'] * 100:.0f}%.")
    if rec and rec.get("actual") is not None:
        bits.append(f"Listed at {_pct(rec['actual'])}.")
    bits.append("Logged before listing.")
    return " ".join(bits)


def build(out="_site"):
    snap = snapshot.load()
    track = snap.get("track") or {}
    rows, summary = track.get("rows", []), track.get("summary", {})
    arch = update_archive(snap.get("ipos", []), save=False)
    have = set(arch)
    with open(os.path.join(os.path.dirname(snapshot.SNAPSHOT), "backtest_public.json"), encoding="utf-8") as f:
        bt = json.load(f)
    built = snap.get("built")
    latest = {r["slug"]: r for r in rows}
    pages = {}

    s = summary
    right = s.get("direction", (None, 0))
    pages[""] = doc("", "Greyledger: Indian IPO predictions logged before listing, then scored",
                    f"Every Indian mainboard and SME IPO rated before it lists, with grey market premium, expected listing "
                    f"gain and the real result. {s.get('scored', 0)} results checked so far"
                    + (f", {right[0]:.0f}% of calls right." if right and right[0] is not None else "."),
                    render.block(render.top("home", built) + "<main>" + render.home(snap, summary, bt, rows=rows)
                                 + '<div class="wrap"><section><h2>Look up any IPO</h2><p>Analyse any live or past IPO '
                                   f'in the <a href="?page=analyzer">Analyzer</a>.</p></section></div>'
                                 + "</main>" + render.bottom()), have)
    pages["track/"] = doc("track/", "IPO prediction track record: every call and how it turned out | Greyledger",
                          "Every IPO listing-day call Greyledger logged before listing, with the expected gain, the actual "
                          "listing gain and whether the call was right. Tamper-evident and public.",
                          render.page(render.track(rows, summary, track.get("chain", [True, 0, None]), track.get("board", []),
                                                   track.get("sentiment_test", dict(n=0, rho=None, min_n=10))), "track", built), have)
    pages["method/"] = doc("method/", "How the IPO listing prediction model works | Greyledger",
                           "How Greyledger rates IPOs: grey market premium, subscription, financials and sentiment, "
                           "tested on past mainboard IPOs, with its limits.",
                           render.page(render.method(bt), "method", built), have)
    for slug, c in arch.items():
        rec = latest.get(slug)
        title = f"{c['name']} IPO GMP, listing gain prediction and rating | Greyledger"
        pages[f"ipo/{slug}/"] = doc(f"ipo/{slug}/", title, ipo_description(c, rec),
                                    render.page(render.ipo_page(c, rec), "home", built), have)

    for path, text in pages.items():
        d = os.path.join(out, path)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "index.html"), "w", encoding="utf-8") as f:
            f.write(text)
    today = datetime.now(IST).date().isoformat()
    urls = "".join(f"<url><loc>{SITE}{p}</loc><lastmod>{today}</lastmod></url>" for p in pages)
    with open(os.path.join(out, "sitemap.xml"), "w", encoding="utf-8") as f:
        f.write(f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>')
    with open(os.path.join(out, "robots.txt"), "w", encoding="utf-8") as f:
        f.write(f"User-agent: *\nAllow: /\nSitemap: {SITE}sitemap.xml\n")
    with open(os.path.join(out, ".nojekyll"), "w") as f:
        f.write("")
    return len(pages)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    n = build(sys.argv[1] if len(sys.argv) > 1 else "_site")
    print(f"static site: {n} pages")
