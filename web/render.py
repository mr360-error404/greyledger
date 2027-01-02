"""HTML for every Greyledger page. Pure functions: data in, HTML string out (no Streamlit here)."""
import base64
import html
import os
import re
from datetime import datetime, timedelta, timezone

from ipo import calls

REPO = "https://github.com/mr360-error404/greyledger"
LABELS = ["Good", "Moderate", "Risky", "Avoid"]
PLATFORM = {"youtube": "YouTube", "x": "X", "instagram": "Instagram", "reddit": "Reddit", "news": "News"}
GROUP_NOTE = {
    "Good": "Listing score 70 or above. In past tests, 97% of IPOs rated Good listed above their issue price.",
    "Moderate": "Listing score 50 to 69. Mixed signals. In past tests, 81% listed above issue price, with smaller gains.",
    "Risky": "Listing score 40 to 49, or lowered by a red flag.",
    "Avoid": "Listing score below 40, or lowered by red flags. In past tests, only 40% listed above issue price.",
    "Not enough data": "No grey market price yet, so there is no listing-day rating. One appears as soon as traders quote a price.",
}


def _scoped(css):
    """Scope the stylesheet to .gl so it can't restyle the host page (Streamlit's own <section>, <p>, ...).
    :root/body blocks become .gl itself; every other rule is nested under .gl (native CSS nesting)."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    own = []
    for sel in (":root", "body", "html"):
        m = re.search(r"(^|\n)\s*" + re.escape(sel) + r"\s*\{([^}]*)\}", css)
        if m:
            if sel != "html":
                own.append(m.group(2))
            css = css[:m.start()] + "\n" + css[m.end():]
    return ".gl{" + ";".join(own) + "}\n.gl{" + css + "}"


CSS = _scoped(open(os.path.join(os.path.dirname(__file__), "style.css"), encoding="utf-8").read())
FONTS = ("@import url('https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@62..125,400..800&"
         "family=Spline+Sans+Mono:wght@400;500;600;700&display=swap');")
esc = html.escape


# ---------------------------------------------------------------- small pieces

def cls(label):
    return "r-" + {"Good": "good", "Moderate": "moderate", "Risky": "risky", "Avoid": "avoid"}.get(label, "none")


def rating(label):
    return f'<span class="r {cls(label)}">{esc(label)}</span>'


def pct(x, signed=True, d=1):
    if x is None:
        return '<span class="muted">—</span>'
    s = f"{x:+.{d}f}%" if signed else f"{x:.{d}f}%"
    return f'<span class="{"pos" if x > 0 else "neg" if x < 0 else ""}">{s}</span>' if signed else s


def num(x, fmt="{:,.0f}", suffix=""):
    return '<span class="muted">—</span>' if x is None else fmt.format(x) + suffix


def when(iso):
    if not iso:
        return "—"
    try:
        return datetime.fromisoformat(iso).strftime("%-d %b %Y, %H:%M IST")
    except ValueError:
        try:
            return datetime.fromisoformat(iso).strftime("%d %b %Y, %H:%M IST").lstrip("0")
        except ValueError:
            return iso


def day(iso):
    if not iso:
        return "—"
    try:
        return datetime.fromisoformat(iso[:10]).strftime("%d %b").lstrip("0")
    except ValueError:
        return iso


def link(href, text, ext=False):
    tgt = ' target="_blank" rel="noopener"' if ext else ' target="_self"'
    return f'<a href="{esc(href)}"{tgt}>{text}</a>'


def md(text):
    """Tiny markdown for hand-written notes: headings, bullets, bold, links, paragraphs."""
    out, items = [], []
    def flush():
        if items:
            out.append("<ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>")
            items.clear()
    def inline(s):
        s = esc(s)
        s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
        s = re.sub(r"(?<![\w*])\*([^*\n]+?)\*(?![\w*])", r"<i>\1</i>", s)
        return re.sub(r"\[(.+?)\]\((https?://[^)\s]+)\)", r'<a href="\2" target="_blank" rel="noopener">\1</a>', s)
    for line in (text or "").splitlines():
        line = line.rstrip()
        if line.startswith("- "):
            items.append(inline(line[2:]))
            continue
        flush()
        if line.startswith("#"):
            out.append(f"<h3>{inline(line.lstrip('#').strip())}</h3>")
        elif line:
            out.append(f"<p>{inline(line)}</p>")
    flush()
    return "".join(out)


def status_line(c):
    bits = [c["status"]]
    if c.get("open") and c.get("close"):
        bits.append(f"bids {c['open']} – {c['close']}")
    if c.get("listing"):
        when_ = day(c["listing"]) if c["listing"][:4].isdigit() else c["listing"]
        bits.append(f"{'listed' if c['status'] == 'Listed' else 'lists'} {when_}")
    return " · ".join(bits)


EARLY_DAYS = 2    # the chance of a gain was tested on grey market prices from the last 2 days before listing


def today_ist():
    return datetime.now(timezone(timedelta(hours=5, minutes=30))).date()


def is_overdue(r, today=None):
    """A saved call whose listing day has passed without a listing price: postponed, or missed by the source."""
    d = (r.get("listing_day") or "")[:10]
    return r.get("actual") is None and bool(d) and d < (today or today_ist()).isoformat()


def days_to_listing(c, today=None):
    """Days until listing, or None if listed or not dated. Live dates look like '18-Dec' (no year)."""
    if c.get("status") == "Listed" or not c.get("listing"):
        return None
    today = today or today_ist()
    for text, fmt in ((c["listing"][:10], "%Y-%m-%d"), (f"{c['listing']}-{today.year}", "%d-%b-%Y")):
        try:
            d = datetime.strptime(text, fmt).date()
        except ValueError:
            continue
        if fmt == "%d-%b-%Y" and (today - d).days > 180:
            d = d.replace(year=d.year + 1)    # a January listing seen in December
        return (d - today).days
    return None


def is_early(c, today=None):
    n = days_to_listing(c, today)
    return n is not None and n > EARLY_DAYS


def gmp_move(c):
    """'+7.9 pts since 10 Dec': change from the last day the grey market price differed by a point or more."""
    now = c.get("gmp_pct")
    if now is None:
        return ""
    if c.get("gmp_asof"):   # both sources were down; this is the last price we logged
        return f'<span class="sub">last seen {esc(c["gmp_asof"].replace("-", " "))}</span>'
    trend = c.get("gmp_trend") or []
    for t in reversed(trend):
        if t["date"] == trend[-1]["date"]:
            continue    # the current day: the source can update it between our two page reads
        if t.get("gmp_pct") is not None and abs(now - t["gmp_pct"]) >= 1:
            return f'<span class="sub">{now - t["gmp_pct"]:+.1f} pts since {esc(t["date"].replace("-", " "))}</span>'
    return ""


# ---------------------------------------------------------------- charts (inline SVG, no libraries)

def line_chart(points, w=520, h=170, unit="%"):
    """points: [(label, value)]. A plain line with a zero baseline and first/last labels."""
    if len(points) < 2:
        return '<p class="muted small">Not enough grey-market history yet.</p>'
    vals = [v for _, v in points]
    lo, hi = min(min(vals), 0), max(max(vals), 0)
    if hi == lo:
        hi = lo + 1
    pad_l, pad_r, pad_t, pad_b = 34, 12, 12, 24
    x = lambda i: pad_l + i * (w - pad_l - pad_r) / (len(points) - 1)
    y = lambda v: pad_t + (hi - v) * (h - pad_t - pad_b) / (hi - lo)
    path = " ".join(f"{'M' if i == 0 else 'L'}{x(i):.1f},{y(v):.1f}" for i, v in enumerate(vals))
    ticks = sorted({round(lo), round(hi), 0})
    grid = "".join(f'<line x1="{pad_l}" x2="{w - pad_r}" y1="{y(t):.1f}" y2="{y(t):.1f}" stroke="#dcdcd6"/>'
                   f'<text x="{pad_l - 6}" y="{y(t) + 4:.1f}" text-anchor="end">{t:g}{unit}</text>' for t in ticks)
    last = f'<circle cx="{x(len(vals) - 1):.1f}" cy="{y(vals[-1]):.1f}" r="3.5" fill="#111111"/>'
    labels = (f'<text x="{x(0):.1f}" y="{h - 6}" text-anchor="start">{esc(points[0][0])}</text>'
              f'<text x="{x(len(vals) - 1):.1f}" y="{h - 6}" text-anchor="end">{esc(points[-1][0])}</text>')
    return svg_img(w, h, "Grey market premium over time",
                   f'{grid}<path d="{path}" fill="none" stroke="#111111" stroke-width="2"/>{last}{labels}')


def calibration_chart(cal, w=520, h=230, said="Model said", happened="Actually happened"):
    """Predicted probability buckets vs how often it happened; the diagonal is perfect calibration."""
    if not cal:
        return ""
    pad_l, pad_r, pad_t, pad_b = 40, 12, 12, 34
    pw, ph = w - pad_l - pad_r, h - pad_t - pad_b
    X = lambda p: pad_l + p / 100 * pw
    Y = lambda p: pad_t + (100 - p) / 100 * ph
    g = "".join(f'<line x1="{pad_l}" x2="{w - pad_r}" y1="{Y(t)}" y2="{Y(t)}" stroke="#dcdcd6"/>'
                f'<text x="{pad_l - 6}" y="{Y(t) + 4}" text-anchor="end">{t}%</text>' for t in (0, 25, 50, 75, 100))
    pts = []
    for c in cal:
        a, b = (int(s.rstrip("%")) for s in c["range"].split("-"))
        mid = (a + min(b, 100)) / 2
        pts.append((mid, c["actual"], c["n"], c["range"]))
    dots = "".join(f'<circle cx="{X(m):.1f}" cy="{Y(a):.1f}" r="{3 + min(n, 60) ** 0.5:.1f}" fill="#111111" opacity=".85"/>'
                   f'<text x="{X(m):.1f}" y="{h - 18}" text-anchor="middle">{esc(r)}</text>' for m, a, n, r in pts)
    return svg_img(w, h, "Calibration: predicted chance against how often it happened",
                   f'{g}<line x1="{X(0)}" y1="{Y(0)}" x2="{X(100)}" y2="{Y(100)}" stroke="#6e6e69" stroke-dasharray="4 4"/>'
                   f'{dots}<text x="{w - pad_r}" y="{h - 2}" text-anchor="end">{esc(said)} → bubble size = number of IPOs</text>')


def svg_img(w, h, alt, inner):
    """Charts go in as <img> data URLs: Streamlit's HTML sanitiser strips inline <svg>, but keeps images."""
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">'
           f'<style>text{{font:11px "Spline Sans Mono",monospace;fill:#6e6e69}}</style>{inner}</svg>')
    return f'<img class="chart" alt="{esc(alt)}" src="data:image/svg+xml;base64,{base64.b64encode(svg.encode()).decode()}">'


# ---------------------------------------------------------------- frame

def top(active="", built=None):
    """Masthead (with the stylesheet). Each chunk of a page is its own .gl block."""
    nav = "".join(f'<a href="{href}" target="_self" class="{"on" if key == active else ""}">{name}</a>'
                  for key, href, name in (("home", "?", "Today"), ("track", "?page=track", "Track record"),
                                          ("analyzer", "?page=analyzer", "Analyzer"), ("method", "?page=method", "Method")))
    stamp = f"Updated {when(built)}" if built else ""
    return f"""<style>{FONTS}{CSS}</style>
<header class="mast"><div class="wrap">
  <a class="brand" href="?" target="_self">Greyledger<small>IPO calls, logged before listing</small></a>
  <nav>{nav}</nav>
</div></header>
<div class="dateline"><div class="wrap"><span>Indian mainboard &amp; SME IPOs · research project, not investment advice</span><span>{stamp}</span></div></div>"""


def bottom():
    return f"""<footer><div class="wrap">
  <div><b>Greyledger is a student research project.</b> Ratings come from a statistical model and public data
  (grey market premium, subscription, financials, broker reviews, news and social media). They are not
  recommendations to subscribe, buy or sell, and the author is not a SEBI-registered adviser or research analyst.
  Grey market prices are unofficial. Read the offer document (RHP) and decide for yourself.</div>
  <div>Built by Rupesh Anand.<br>© 2026 Greyledger. All rights reserved.</div>
</div></footer>"""


def block(inner):
    return f'<div class="gl">{inner}</div>'


def page(body, active="", built=None):
    """A whole page in one block (used when nothing interactive sits inside it)."""
    return block(top(active, built) + f"<main>{body}</main>" + bottom())


# ---------------------------------------------------------------- home

def expected(r):
    """Expected listing gain, or a plain note when there was no grey market price to estimate from."""
    mid = r["model"].get("gain_mid")
    return pct(mid) if mid is not None else '<span class="muted small">no grey market price</span>'


def call_of(m):
    """The listing-day call as words: the stored call, or for older entries the original up/down rule."""
    c = m.get("call")
    if c is None and m.get("p_positive") is not None:
        c = "up" if m["p_positive"] >= 0.5 else "down"
    return {"up": "Up", "down": "Down", "flat": "Flat"}.get(c, "")


def call_cell(r):
    """'Up · Right' style cell for the results tables."""
    c = call_of(r["model"])
    mark = r.get("direction_ok")
    verdict = "" if mark is None else ('<span class="ok">Right</span>' if mark else '<span class="bad">Wrong</span>')
    if not c:
        return unchecked(r)
    return f'<span>{c}{" · " + verdict if verdict else ""}</span>'


def unchecked(r):
    """Shown in the right/wrong columns when an IPO listed but had no estimate to check."""
    return ('<span class="muted small">not checked</span>'
            if r.get("actual") is not None and r["model"].get("gain_mid") is None else "")


def record_strip(rows, s, today=None):
    """Home-page summary of the live track record: results checked so far, then the next ones due."""
    mark = lambda x: "" if x is None else ('<span class="ok">Right</span>' if x else '<span class="bad">Wrong</span>')
    done = [r for r in rows if r.get("actual") is not None]
    done.sort(key=lambda r: r.get("listing_day") or "", reverse=True)
    due = sorted((r for r in rows if r.get("actual") is None and not is_overdue(r, today)), key=lambda r: r.get("listing_day") or "9999")
    trs = "".join(f"""<tr>
  <td><a class="name" href="?ipo={esc(r['slug'])}" target="_self">{esc(r['name'])}</a><span class="sub">listed {esc(day(r.get('listing_day')))}</span></td>
  <td data-k="Listing-day rating" class="l">{rating(r['listing']['label'])}</td>
  <td data-k="We expected" class="num">{expected(r)}</td>
  <td data-k="It listed at" class="num">{pct(r.get('actual'))}</td>
  <td data-k="Our call" class="l">{call_cell(r)}</td>
</tr>""" for r in done[:6])
    table = (f"""<table class="rows"><thead><tr><th>IPO</th><th class="l">Listing-day rating</th><th>We expected</th>
  <th>It listed at</th><th class="l">Our call</th></tr></thead><tbody>{trs}</tbody></table>"""
             if done else '<p class="muted">No IPO in our record has listed yet. The first results appear here on listing day.</p>')
    nxt = ", ".join(f'<a href="?ipo={esc(r["slug"])}" target="_self">{esc(r["name"])}</a> ({esc(day(r.get("listing_day")))})'
                    for r in due[:4])
    nxt_html = f'<p class="note" style="margin-top:12px">Next to be checked: {nxt}.</p>' if nxt else ""
    return f"""<div class="wrap"><section>
  <div class="sec-head"><h2>Results so far</h2><a href="?page=track" target="_self">See the full track record →</a></div>
  {table}
  {nxt_html}
</section></div>"""


def scoreboard(rows, s, n_live, today=None):
    """Home-page headline: a cricket-style board of every call that has been checked, oldest first."""
    done = sorted((r for r in rows if r.get("actual") is not None), key=lambda r: (r.get("listing_day") or "", r["name"]))
    due = sorted((r for r in rows if r.get("actual") is None and r.get("listing_day") and not is_overdue(r, today)),
                 key=lambda r: r["listing_day"])
    right = sum(1 for r in done if r.get("direction_ok") is True)
    wrong = sum(1 for r in done if r.get("direction_ok") is False)
    unchecked_n = len(done) - right - wrong

    def ball(r):
        ok = r.get("direction_ok")
        kind = "right" if ok is True else "wrong" if ok is False else "none"
        word = {"right": "right", "wrong": "wrong", "none": "not checked (no grey market price)"}[kind]
        tip = f"{r['name']}, listed {day(r.get('listing_day'))}: {call_of(r['model']) or 'no call'}, {word}"
        return f'<span class="ball {kind}" title="{esc(tip)}"></span>'

    balls = "".join(ball(r) for r in done) + "".join(
        f'<span class="ball next" title="{esc(r["name"] + ", lists " + day(r.get("listing_day")))}"></span>' for r in due[:8])
    inside = s.get("range_hit") or (None, 0)
    rate = f"{right / (right + wrong) * 100:.0f}%" if right + wrong else "—"
    nxt = due[0] if due else None
    nxt_txt = f'Next result: <b>{esc(nxt["name"])}</b>, {esc(day(nxt["listing_day"]))}' if nxt else "No listing due yet"
    return f"""<div class="wrap"><div class="board-wrap">
  <div>
    <h1>Every Indian IPO, called before it lists. Then scored.</h1>
    <p class="lede">Each call is saved with the time, before 09:00 IST on listing day, in a record that can't be
    edited later. When the IPO lists, the real result goes next to it. Wrong calls stay up too.</p>
    <span class="stamp"><b>Logged before listing</b>{len(rows)} IPOs on record · {n_live} live now</span>
  </div>
  <div class="board">
    <div class="board-title"><span>Scoreboard · listing-day calls</span><span>{rate} right</span></div>
    <div class="tally">
      <div><div class="d">{right}</div><div class="l">Right</div></div>
      <div><div class="d">{wrong}</div><div class="l">Wrong</div></div>
      <div><div class="d">{unchecked_n}</div><div class="l">Not checked</div></div>
    </div>
    <div class="balls">{balls}</div>
    <div class="key"><i style="background:#2fbf6b"></i>right<i style="background:#e5483f"></i>wrong<i style="border:1.5px solid #6a6a64"></i>no grey market price<i style="border:1.5px dashed #6a6a64"></i>coming up</div>
    <div class="board-foot"><span>{nxt_txt}</span><span>Inside predicted range: <b>{"—" if inside[0] is None else f"{inside[0]:.0f}%"}</b></span></div>
  </div>
</div></div>"""


def horizon_tag(horizon):
    """Small label next to a rating group, so readers know which rating it is."""
    return f'<span class="for">for {"listing day" if horizon == "listing" else "holding"}</span>'


def home(snap, ledger_summary, bt, ledger_n=0, rows=None):
    ipos = snap.get("ipos", [])
    s = ledger_summary or {}
    out = [scoreboard(rows or [], s, len(ipos)) + record_strip(rows or [], s)]
    groups = {}
    for c in ipos:
        groups.setdefault(c["verdict"]["listing"]["label"], []).append(c)
    body = []
    for label in LABELS + ["Not enough data"]:
        rows = sorted(groups.get(label, []), key=lambda c: -(c["verdict"]["listing"]["score"] or 0))
        if not rows:
            continue
        trs = []
        for c in rows:
            p = c["prediction"]
            exp = (f'{pct(p["gain_mid"])}<span class="sub">{p["gain_low"]:+.0f}% to {p["gain_high"]:+.0f}%</span>'
                   if p.get("gain_mid") is not None else '<span class="muted">no GMP yet</span>')
            sme = ' <span class="tag">SME</span>' if c.get("sme") else ""
            trs.append(f"""<tr>
  <td><a class="name" href="?ipo={esc(c['slug'])}" target="_self">{esc(c['name'])}</a>{sme}<span class="sub">{esc(status_line(c))}</span></td>
  <td data-k="Price" class="num">{num(c.get('price'), '₹{:,.0f}')}</td>
  <td data-k="Grey market" class="num">{pct(c.get('gmp_pct'))}{gmp_move(c)}</td>
  <td data-k="Subscribed" class="num">{num(c.get('subscription'), '{:,.2f}', '×')}</td>
  <td data-k="Expected at listing" class="num">{exp}</td>
  <td data-k="Chance of a gain" class="num">{num(None if p.get('p_positive') is None else p['p_positive'] * 100, '{:.0f}%')}<span class="sub">{('call: ' + call_of(dict(p, call=calls.call_for(p.get('gain_mid'), p.get('p_positive')))).lower() + (' · early' if is_early(c) else '')) if p.get('gain_mid') is not None else ''}</span></td>
  <td data-k="Long-term rating">{rating(c['verdict']['long_term']['label'])}</td>
</tr>""")
        body.append(f"""<div class="group">
  <div class="group-title {cls(label)}"><h3>{esc(label)} {horizon_tag('listing')}</h3><span class="count">{len(rows)} IPO{'s' if len(rows) != 1 else ''}</span></div>
  <p class="group-note">{esc(GROUP_NOTE[label])}</p>
  <table class="rows"><thead><tr><th>IPO</th><th>Price</th><th>Grey market</th><th>Subscribed</th>
  <th>Expected at listing</th><th>Chance of a gain</th><th class="l">Long-term rating</th></tr></thead><tbody>{''.join(trs)}</tbody></table>
</div>""")
    if not body:
        body.append('<p class="muted">No IPOs are open or about to list right now. Check back soon, or look one up below.</p>')
    out.append(f"""<div class="wrap"><section>
  <div class="sec-head"><h2>Live IPOs</h2><span class="muted small">Grouped by listing-day rating. The long-term rating is shown separately and can be different.</span></div>
  <p class="note">Grey market prices change every day until listing, and our numbers move with them. <b>Early</b> means listing
  is more than {EARLY_DAYS} days away: the chance of a gain was only tested on prices from the last {EARLY_DAYS} days, so expect it to change.</p>
  {''.join(body)}
</section></div>""")
    return "".join(out)


# ---------------------------------------------------------------- one IPO

def _verdict_block(title, v, lines):
    flags = [t for sev, t in v["flags"] if sev]
    cautions = [t for sev, t in v["flags"] if not sev]
    comps = "".join(
        f'<div class="comp"><div>{esc(c["name"])}</div>'
        f'<div class="bar"><i style="width:{c["score"] or 0}%"></i></div>'
        f'<div class="s">{"—" if c["score"] is None else c["score"]}</div></div>'
        for c in v["components"] if c["weight"])
    why = "".join(f"<li>{esc(n)}</li>" for c in v["components"] if c["weight"] for n in c["notes"][:2])
    fl = (f'<ul class="flags">{"".join(f"<li>{esc(t)}</li>" for t in flags)}</ul>' if flags else "")
    ca = (f'<ul class="flags caution">{"".join(f"<li>{esc(t)}</li>" for t in cautions)}</ul>' if cautions else "")
    down = f" · pulled down by {v['severe']} red flag{'s' if v['severe'] > 1 else ''}" if v.get("severe") else ""
    li = "".join(f"<li><span>{esc(k)}</span><b>{val}</b></li>" for k, val in lines)
    score = ("Waiting for more data before rating this one" if v["score"] is None else
             f"Score {v['score']:.0f}/100 · {esc(v.get('confidence') or '—')} confidence ({v.get('coverage') or 0}% of inputs){down}")
    what = "What we know so far" if v["score"] is None else "What went into this score"
    return f"""<div class="verdict">
  <div class="kicker">{esc(title)}</div>
  <div class="big {cls(v['label'])}">{esc(v['label'])}</div>
  <div class="score">{score}</div>
  {fl}{ca}
  <ul>{li}</ul>
  <details><summary>{what}</summary>{comps}<ul class="small muted">{why}</ul></details>
</div>"""


def ipo_page(c, record=None, live=False):
    v, p, m = c["verdict"], c["prediction"], c["metrics"]
    lst = []
    if p.get("gain_mid") is not None:
        lst += [("Expected listing gain", pct(p["gain_mid"])),
                ("Likely range (80% of past outcomes)", f'{p["gain_low"]:+.0f}% to {p["gain_high"]:+.0f}%'),
                ("Chance it lists above issue price", f'{p["p_positive"] * 100:.0f}%')]
        if is_early(c):
            lst.append(("How firm is this?", f"Early: lists in {days_to_listing(c)} days, can change a lot"))
    else:
        lst.append(("Expected listing gain", '<span class="muted">needs a grey market price</span>'))
    if p.get("mood_median") is not None:
        lst.append(("IPO market mood (last 10 listings)", f'median {p["mood_median"]:+.1f}%, {p["mood_positive"]:.0f}% up'))
    lt = []
    if p.get("p_beat") is not None:
        lt.append(("Chance to beat IPOs of its quarter", f'{p["p_beat"] * 100:.0f}%'))
    roe = m.get("roe") if m.get("roe") is not None else m.get("roe_calc")
    de = m.get("de") if m.get("de") is not None else m.get("de_calc")
    lt += [("Return on equity", num(roe, "{:.0f}%")), ("Debt / equity", num(de, "{:.2f}")),
           ("P/E vs listed peers", f'{num(m.get("pe"), "{:.0f}")} vs {num(m.get("peer_pe"), "{:.0f}")}')]
    sme = ' <span class="tag">SME</span>' if c.get("sme") else ""
    banner = ""
    if c["status"] == "Listed" and c.get("listing_gain_pct") is not None:
        banner = (f'<p class="callout">Listed at <b>{c["listing_gain_pct"]:+.1f}%</b>. The ratings below are what the model '
                  f'would have said from the data available before listing.</p>')
    rec = ""
    if record:
        rec = (f'<p class="note">On the public record: this call was logged {esc(when(record["logged_at"]))}, '
               f'hash <span class="hash">{esc(record["hash"][:16])}…</span>. {link("?page=track", "See the track record")}.</p>')
    head = f"""<div class="wrap hero">
  <div class="kicker">{'Live analysis' if live else 'IPO'} · {esc(c.get('sector') or ('SME' if c.get('sme') else 'Mainboard'))}</div>
  <h1>{esc(c['name'])}{sme}</h1>
  <p class="lede">{esc(status_line(c))}{' · ₹' + format(c['price'], ',.0f') + ' a share' if c.get('price') else ''}{' · ₹' + format(c['size_cr'], ',.0f') + ' crore issue' if c.get('size_cr') else ''}</p>
  {banner}{rec}
</div>"""
    verdicts = f"""<div class="wrap"><div class="verdicts">
  {_verdict_block("For listing day", v["listing"], lst)}
  {_verdict_block("For holding", v["long_term"], lt)}
</div></div>"""

    sub = c.get("sub") or {}
    facts = [("Grey market premium", pct(c.get("gmp_pct"))),
             ("Subscribed, total", num(sub.get("total") or c.get("subscription"), "{:,.2f}", "×")),
             ("Institutions (QIB)", num(sub.get("qib"), "{:,.2f}", "×")),
             ("Retail", num(sub.get("retail"), "{:,.2f}", "×")),
             ("Issue size", num(c.get("size_cr"), "₹{:,.0f} Cr")),
             ("Offer for sale", num(m.get("ofs_pct"), "{:.0f}%")),
             ("Promoters before → after", f'{num(c.get("promoter_pre"), "{:.1f}%")} → {num(c.get("promoter_post"), "{:.1f}%")}'),
             ("Market cap at issue", num(m.get("mcap"), "₹{:,.0f} Cr"))]
    facts_html = "".join(f'<div class="fact"><div class="k">{esc(k)}</div><div class="v">{val}</div></div>' for k, val in facts)

    trend = [(t["date"], t["gmp_pct"]) for t in c.get("gmp_trend", [])]
    fin = c.get("financials") or {}
    fin_html = ""
    if fin.get("periods") and fin.get("rows"):
        head_cells = "".join(f"<th>{esc(pp)}</th>" for pp in fin["periods"])
        body_rows = "".join(f"<tr><td>{esc(k)}</td>" + "".join(f"<td>{num(x, '{:,.1f}')}</td>" for x in vals) + "</tr>"
                            for k, vals in fin["rows"].items())
        fin_html = f'<table class="fin"><thead><tr><th>₹ crore</th>{head_cells}</tr></thead><tbody>{body_rows}</tbody></table>'
    objs = "".join(f'<li>{esc(o)}<span class="meta"> · {num(a, "₹{:,.1f} Cr")}</span></li>' for o, a in c.get("objects", []))
    links = " · ".join(x for x in (link(c["url"], "Chittorgarh page", True) if c.get("url") else "",
                                    link(c["rhp"], "Offer document (RHP)", True) if c.get("rhp") else "") if x)
    numbers = f"""<div class="wrap"><section>
  <div class="sec-head"><h2>The numbers</h2><span class="muted small">{links}</span></div>
  <div class="facts">{facts_html}</div>
  <div class="cols" style="margin-top:28px">
    <div><h3>Grey market premium over time</h3><p class="note">Unofficial price traders quote before listing. It often fades in the last days.</p>{line_chart(trend)}</div>
    <div><h3>Where the money goes</h3><ul class="list">{objs or '<li class="muted">Not disclosed in the data.</li>'}</ul></div>
  </div>
  {f'<div style="margin-top:28px"><h3>Financials</h3><p class="note">{esc(c.get("about") or "")}</p>{fin_html}</div>' if fin_html else ''}
</section></div>"""

    sen = c.get("sentiment") or {}
    src_rows = "".join(
        f'<tr><td>{esc(PLATFORM.get(name, name.capitalize()))}</td><td data-k="Items" class="num">{v_.get("n") or 0}</td>'
        f'<td data-k="Tone" class="num">{"—" if v_.get("score") is None else f"{v_["score"]:+.2f}"}</td></tr>'
        for name, v_ in sen.items() if name != "overall" and isinstance(v_, dict))
    voices = "".join(
        f'<li><span class="stance {esc(vv["stance"])}">{esc(vv["stance"])}</span>'
        f'{link(vv["url"], esc(vv["title"]), True) if vv.get("url") else esc(vv["title"])}'
        f'<div class="meta">{esc(PLATFORM.get(vv["platform"], vv["platform"]))} · {esc(vv["source"])}'
        f'{" · " + format(int(vv["views"]), ",") + " views" if vv.get("views") else ""}</div></li>'
        for vv in c.get("voices", [])[:8])
    news = "".join(f'<li>{link(n["url"], esc(n["title"]), True)}<div class="meta">{esc(n.get("source") or "")} · {esc(n.get("date") or "")}</div></li>'
                   for n in c.get("news", [])[:6])
    talk = f"""<div class="wrap"><section>
  <div class="sec-head"><h2>What people are saying</h2><span class="muted small">Overall tone {'—' if sen.get('overall') is None else f"{sen['overall']:+.2f}"} on a −1 to +1 scale. Counts only 5% towards the rating: it can't be backtested.</span></div>
  <div class="cols">
    <div><h3>Videos and posts about this IPO</h3><p class="note">Stance read automatically from titles and transcripts, Hindi and Hinglish included. It can misread sarcasm.</p><ul class="list">{voices or '<li class="muted">None found yet.</li>'}</ul></div>
    <div><h3>News</h3><ul class="list">{news or '<li class="muted">No recent news found.</li>'}</ul>
      <h3 style="margin-top:22px">Tone by source</h3><table class="rows"><thead><tr><th>Source</th><th>Items</th><th>Tone</th></tr></thead><tbody>{src_rows}</tbody></table></div>
  </div>
</section></div>"""
    note = (f'<div class="wrap"><section><h2>Notes</h2><div class="prose">{md(c["note"])}</div></section></div>'
            if c.get("note") else "")
    return head + verdicts + numbers + talk + note


# ---------------------------------------------------------------- track record

def track(rows, s, chain, board, senttest):
    ok, n, bad = chain
    mark = lambda x: "" if x is None else ('<span class="ok">Yes</span>' if x else '<span class="bad">No</span>')
    fmt = lambda v: "—" if v[0] is None else f"{v[0]:.0f}%"
    stats = [(s["n"], "IPOs in our saved record"), (s["scored"], "results checked"),
             (fmt(s["direction"]), f"calls right: up, down or flat ({s['direction'][1]} checked)"),
             (fmt(s["range_hit"]), f"landed inside our predicted range ({s['range_hit'][1]} checked)")]
    trs = "".join(f"""<tr>
  <td><a class="name" href="?ipo={esc(r['slug'])}" target="_self">{esc(r['name'])}</a>{' <span class="tag">SME</span>' if r.get('sme') else ''}<span class="sub logged">logged {esc(when(r['logged_at']))}</span></td>
  <td data-k="Lists on">{esc(day(r.get('listing_day')))}</td>
  <td data-k="Rating" class="l">{rating(r['listing']['label'])}</td>
  <td data-k="Expected" class="num">{expected(r)}</td>
  <td data-k="Chance of gain" class="num">{num(None if r['model'].get('p_positive') is None else r['model']['p_positive'] * 100, '{:.0f}%')}</td>
  <td data-k="Actual" class="num">{pct(r.get('actual')) if r.get('actual') is not None else '<span class="muted">' + ("result missing" if is_overdue(r) else "waiting") + '</span>'}</td>
  <td data-k="In range">{mark(r.get('inside')) or unchecked(r)}</td>
  <td data-k="Our call">{call_cell(r) if r.get('actual') is not None else call_of(r['model'])}</td>
</tr>""" for r in reversed(rows))
    chain_txt = (f"All {n} saved calls were checked: none was edited or removed." if ok
                 else f"The check failed at saved call {bad}: the file was changed by hand.")
    board_html = ""
    if board:
        board_html = "<table class=\"rows scorecard\"><thead><tr><th>Channel or account</th><th>Calls</th><th>Right</th><th>Hit rate</th></tr></thead><tbody>" + "".join(
            f'<tr><td>{esc(b["source"])}<span class="sub">{esc(b["platform"])} · {esc(b["ipos"])}</span></td>'
            f'<td data-k="Calls" class="num">{b["calls"]}</td><td data-k="Right" class="num">{b["right"]}</td>'
            f'<td data-k="Hit rate" class="num">{b["accuracy"]:.0f}%</td></tr>' for b in board[:25]) + "</tbody></table>"
    else:
        board_html = '<p class="muted">This appears once the IPOs in our record have listed.</p>'
    sent = (f'Link between pre-listing sentiment and how far off the grey market was: <b>{senttest["rho"]:+.2f}</b> across {senttest["n"]} IPOs (0 means no link, +1 means a strong link).'
            if senttest.get("rho") is not None else
            f'We need {senttest["min_n"]} listed IPOs with sentiment saved before listing before we can say ({senttest["n"]} so far).')
    return f"""<div class="wrap hero">
  <div class="kicker">Track record</div>
  <h1>Our past calls, and how they turned out.</h1>
  <p class="lede">Tests on past data can be adjusted until they look good. A live record cannot. Several times a day,
  an automated job saves our rating for every IPO that has not listed yet. After the IPO lists, we compare the rating
  with the real result and mark it right or wrong here.</p>
</div>
<div class="wrap"><div class="stats">{''.join(f'<div class="stat"><div class="v">{v}</div><div class="k">{esc(k)}</div></div>' for v, k in stats)}</div></div>
<div class="wrap"><section>
  <div class="sec-head"><h2>Every call on record</h2><span class="muted small">Only the last rating saved before 09:00 IST on listing day counts.</span></div>
  <table class="rows"><thead><tr><th>IPO</th><th class="l">Lists</th><th class="l">Rating</th><th>Expected</th><th>Chance of gain</th><th>Actual</th><th class="l">In range</th><th class="l">Our call</th></tr></thead><tbody>{trs}</tbody></table>
  <p class="note" style="margin-top:14px">A few results prove little. Judge this record after 20 to 30 listings.</p>
</section>
<section>
  <h2>How we prove the dates are real</h2>
  <div class="prose"><p>Every saved rating includes a digital fingerprint (a SHA-256 hash) of the rating before it. If
  anyone edits or deletes an old rating, every fingerprint after it stops matching, and the check fails. After each run
  the record is also saved to GitHub, which shows when each version was saved. {chain_txt} {link(REPO + "/blob/main/data/ledger.jsonl", "Read the raw ledger", True)} ·
  {link(REPO + "/commits/main/data/ledger.jsonl", "see every commit", True)}.</p></div>
</section>
<section>
  <h2>Do news and social posts add anything to the grey market?</h2>
  <div class="prose"><p>We can't test this fairly on past IPOs, because a search today finds posts written after the
  listing. So we save the tone of news and posts at the time of each live rating, and test it once enough IPOs have
  listed. {sent}</p></div>
</section>
<section>
  <h2>Finfluencer scorecard</h2>
  <p class="note">Each YouTube channel or account that took a side (apply or avoid) before an IPO listed, and whether it
  was right. The side is read automatically from the title and transcript, so some may be misread. A few calls cannot
  show how accurate a channel is: treat this as an experiment, not a verdict on anyone.</p>
  {board_html}
</section></div>"""


# ---------------------------------------------------------------- method

def method(bt):
    if not bt:
        return '<div class="wrap hero"><h1>Method</h1><p class="lede">Backtest results are not available.</p></div>'
    s, h, wf = bt["summary"], bt["holdout"], bt.get("walk_forward") or {}
    sme = bt.get("walk_forward_sme") or {}
    sme_hit = (f" For SME IPOs, which swing more and have their own wider range, it was {sme['range_hit']:.0f}% of "
               f"{sme['n']}.") if sme else ""
    def by_label(part, col, col2):
        return "".join(f'<tr><td>{rating(g["label"])}</td><td data-k="IPOs" class="num">{g["n"]}</td>'
                       f'<td data-k="{esc(col)}" class="num">{pct(g["median"])}</td>'
                       f'<td data-k="{esc(col2)}" class="num">{g["win"]:.0f}%</td></tr>' for g in part["by_label"])
    lst, lt = s["listing"], s["long_term"]
    return f"""<div class="wrap hero">
  <div class="kicker">Method</div>
  <h1>What the model does, and what it can't.</h1>
  <p class="lede">Tested on {s['n']} mainboard IPOs listed from January 2024, using only what was known before each listing,
  and checked on newer IPOs the model had never seen.</p>
</div>
<div class="wrap">
<section><div class="prose">
  <p class="callout">The honest headline: the grey market price is still the strongest single sign of how an IPO will list.</p>
  <p>The expected listing gain follows the grey market. What Greyledger adds, from past IPOs, is how wide the likely
  range is, how likely a gain really is, and a separate view on whether the company is worth holding.</p>
</div></section>
<section>
  <div class="cols">
    <div><h2>Listing-day rating</h2>
      <p class="note">Rank correlation with the real listing gain: {lst['spearman']:+.2f} on all IPOs, {h['listing']:+.2f} on the {h['n_listing']} held out.</p>
      <table class="rows"><thead><tr><th>Rating</th><th>IPOs</th><th>Median gain</th><th>Listed up</th></tr></thead><tbody>{by_label(lst, "Median gain", "Listed up")}</tbody></table></div>
    <div><h2>Long-term rating</h2>
      <p class="note">Rank correlation with return beyond IPOs of the same quarter: {lt['spearman']:+.2f}, {h['long_term']:+.2f} held out (n = {h['n_long']}). A modest edge, not a crystal ball.</p>
      <table class="rows"><thead><tr><th>Rating</th><th>IPOs</th><th>Median return</th><th>In profit</th></tr></thead><tbody>{by_label(lt, "Median return", "In profit")}</tbody></table></div>
  </div>
</section>
<section>
  <div class="cols">
    <div><h2>Are the odds honest?</h2>
      <p class="note">Each quarter predicted using only earlier IPOs ({wf.get('n', 0)} IPOs). When the model said a chance was
      high, it should come true about that often: dots on the dashed line are perfectly calibrated.</p>
      {calibration_chart(wf.get('calibration'))}
      <p class="note">The listing range caught {wf.get('range_hit', 0):.0f}% of real mainboard outcomes (target: 80%).{sme_hit}</p></div>
    <div><h2>What a rating looks at</h2><div class="prose small">
      <p><b>Listing day:</b> mainly the grey market, along with demand for the issue, broker views, how similar IPOs
      listed recently, price and public mood.</p>
      <p><b>Holding:</b> the company itself: its size, growth, profits, debt, price, who is selling in the IPO and who
      is backing it.</p>
      <p><b>Red flags</b>, such as a loss-making company or heavy debt, pull a rating down. They are listed on each IPO's page.</p>
    </div></div>
  </div>
</section>
<section><div class="prose">
  <h2>Limits</h2>
  <ul>
    <li><b>Up, down or flat.</b> From 10 December 2026, when the grey market expects less than 2% either way, the call is
    "flat", and it counts as right if the IPO lists within 2% of its issue price. Before that date every call was up or
    down, and those results are scored by the old rule, unchanged.</li>
    <li><b>No price, no rating.</b> From 12 December 2026, an IPO without a grey market price gets no listing-day rating.
    Before that it was rated on whatever else was known, and those older ratings are left as they were.</li>
    <li><b>Sharper odds, wider SME ranges.</b> From 15 December 2026, IPOs with a weak or negative grey market price get
    a lower chance of a gain, and SME IPOs get a wider range of their own, never above +90%, the most an SME has been
    allowed to list at since July 2024. Earlier predictions are left as they were.</li>
    <li><b>Two gaps.</b> From 17 December 2026 (11:00 IST) to 19 December (12:00 IST) our main grey market source
    changed its page and the readings saved in that window had no price and no listing date. They stay in the record
    but are not scored. From 29 December 2026 (about 10:15 IST) to 2 January 2027 (about 12:10 IST) the source changed
    again and nothing was saved. In both cases each IPO is judged on its last good call before listing, which can be a
    day or more older than usual. If the source stops giving prices, the site shows the last saved price, with its
    date, for up to three days.</li>
    <li>2024–26 was mostly a rising market. A long slump could behave differently.</li>
    <li>The grey market is unofficial and can be pushed around, especially for small SME issues.</li>
    <li>Older IPOs lack the institution / retail subscription split, so that part is tested on fewer cases.</li>
    <li>Public mood is read automatically from news and posts, so it can misread sarcasm or slang. It counts for little.</li>
  </ul>
  <h2>Data</h2>
  <p>Grey market and subscription from investorgain and chittorgarh (backup for the IPO list: ipopremium); company financials and broker reviews from chittorgarh;
  news from Google News; videos and transcripts from YouTube; posts from Reddit, X and Instagram. All public.
  The scraped history is not republished; only the results above are.</p>
</div></section>
</div>"""


def lookup_intro():
    return """<div class="wrap"><section style="border-bottom:0;padding-bottom:6px">
  <div class="sec-head"><h2>Look up any IPO</h2><span class="muted small">Runs a fresh analysis. Takes up to a minute.</span></div>
</section></div>"""
