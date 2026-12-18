#!/usr/bin/env python3
"""Build the publication list in publications.html from data/publications.json.

For each work in the JSON file, this fetches the title, authors, venue, date,
open-access status and citation count from OpenAlex (https://openalex.org),
then rewrites the part of publications.html between the PUBLICATIONS markers.
Run it again whenever you add a paper or want fresh citation counts:

    python3 scripts/build_publications.py

To show Altmetric attention scores, set an Altmetric API key first; without
one the page links to each paper's Altmetric page instead:

    ALTMETRIC_API_KEY=your-key python3 scripts/build_publications.py

It uses only the Python standard library.
"""
import datetime
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, OrderedDict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "publications.json"
PAGE = ROOT / "publications.html"
API = "https://api.openalex.org/works"

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
PREPRINT_SERVERS = {"biorxiv": "bioRxiv", "medrxiv": "medRxiv",
                    "research square": "Research Square", "arxiv": "arXiv"}
KIND_LABEL = {"preprint": "Preprint", "commentary": "Commentary",
              "protocol": "Protocol", "thesis": "PhD thesis"}
LONG_AUTHOR_LIST = 12


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "olm-lab-website-publications/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def fetch_openalex(entries):
    """Return {key: openalex_work} for every entry, keyed by DOI or OpenAlex id."""
    out = {}
    dois = [e["doi"] for e in entries if "doi" in e]
    for i in range(0, len(dois), 40):
        chunk = dois[i:i + 40]
        q = urllib.parse.urlencode({"filter": "doi:" + "|".join(chunk), "per-page": 50})
        for w in fetch(f"{API}?{q}")["results"]:
            out[w["doi"].replace("https://doi.org/", "").lower()] = w
    for e in entries:
        if "openalex" in e:
            out[e["openalex"]] = fetch(f"{API}/{e['openalex']}")
    return out


def fetch_altmetric(dois, key):
    """Return {doi: (score, details_url)} for the DOIs Altmetric knows about."""
    out = {}
    for doi in dois:
        url = "https://api.altmetric.com/v1/doi/" + urllib.parse.quote(doi, safe="/") + "?" + urllib.parse.urlencode({"key": key})
        try:
            d = fetch(url)
            out[doi.lower()] = (round(d.get("score") or 0), d.get("details_url"))
        except urllib.error.HTTPError as err:
            if err.code != 404:  # 404 means Altmetric has no record of this paper
                raise
        time.sleep(1)  # Altmetric asks for no more than one call per second
    return out


def esc(s):
    return html.escape(s or "", quote=True)


def nice_date(iso):
    y, m, d = (iso.split("-") + ["", ""])[:3]
    if m and d and not (m == "01" and d == "01"):
        return f"{MONTHS[int(m) - 1]} {int(d)}, {y}"
    return y


def member(name, date, members):
    for m in members:
        if date >= m["from"] and any(re.search(r"\b" + re.escape(k) + r"\b", name, re.I) for k in m["match"]):
            return m
    return None


def is_member(name, date, members):
    return member(name, date, members) is not None


def author_html(name, bold, equal):
    star = "*" if equal else ""
    if bold:
        return f'<strong style="font-weight: 600">{esc(name)}{star}</strong>'
    return esc(name) + star


def authors_block(names, date, members, equal):
    parts = [author_html(n, is_member(n, date, members), n in equal) for n in names]
    full = ", ".join(parts)
    if len(names) <= LONG_AUTHOR_LIST:
        return f'<span class="pub-authors">{full}</span>'
    keep = sorted({*range(6), len(names) - 1,
                   *[i for i, n in enumerate(names) if is_member(n, date, members)]})
    short, prev = [], -1
    for i in keep:
        if i != prev + 1:
            short.append("…")
        short.append(parts[i])
        prev = i
    return (f'<span class="pub-authors">{", ".join(short)}</span>'
            f'<details class="pub-all"><summary>All {len(names)} authors</summary>'
            f'<span class="pub-authors">{full}</span></details>')


def preprint_server(venue):
    v = (venue or "").lower()
    for key, label in PREPRINT_SERVERS.items():
        if key in v:
            return label
    return venue


def build_item(e, w, members, altmetric):
    doi = e.get("doi")
    date = e.get("date") or w["publication_date"]
    title = e.get("title") or w["title"]
    venue = e.get("venue") or ((w.get("primary_location") or {}).get("source") or {}).get("display_name") or ""
    kind = e["kind"]
    if kind == "preprint":
        venue = preprint_server(venue)
    # The name as printed on the paper; OpenAlex's display_name often spells out middle names.
    names = [(a.get("raw_author_name") or a["author"]["display_name"]).strip() for a in w["authorships"]]
    # Members with "always_as" are shown under one spelling everywhere.
    names = [(member(n, date, members) or {}).get("always_as") or n for n in names]
    url = e.get("url") or (f"https://doi.org/{doi}" if doi else w["id"])
    cites = w.get("cited_by_count") or 0
    oa = (w.get("open_access") or {}).get("is_oa")

    tags = [kind] + (["featured"] if e.get("featured") else [])
    badges = []
    if e.get("featured"):
        badges.append('<span class="b b-feat">★ Featured</span>')
    if kind == "preprint":
        badges.append(f'<span class="b b-pre">Preprint · {esc(venue)}</span>')
    elif kind in KIND_LABEL:
        badges.append(f'<span class="b b-kind">{KIND_LABEL[kind]}</span>')
    if oa:
        badges.append('<span class="b b-oa">Open access</span>')

    links = [f'<a href="{esc(url)}">{"Preprint" if kind == "preprint" else "Paper"}'
             f'<span class="sr-only">: {esc(title)}</span></a>']
    for label, href in e.get("links", []):
        links.append(f'<a href="{esc(href)}">{esc(label)}<span class="sr-only">: {esc(title)}</span></a>')

    scholar = "https://scholar.google.com/scholar?" + urllib.parse.urlencode({"q": f'"{title}"'})
    metrics = [f'<a class="m" href="{esc(scholar)}" title="Citations counted by OpenAlex; opens the paper on Google Scholar">'
               f'<span class="m-k">Cited by</span><span class="m-v">{cites:,}</span>'
               f'<span class="sr-only"> (Google Scholar): {esc(title)}</span></a>']
    if doi and doi.lower() in altmetric:
        score, details = altmetric[doi.lower()]
        metrics.append(f'<a class="m" href="{esc(details or "https://www.altmetric.com/details/doi/" + doi)}" '
                       f'title="Altmetric Attention Score: news, social media and policy mentions">'
                       f'<span class="m-k">Altmetric</span><span class="m-v">{score:,}</span>'
                       f'<span class="sr-only"> attention score for: {esc(title)}</span></a>')
    elif doi:
        metrics.append(f'<a class="m" href="https://www.altmetric.com/details/doi/{esc(doi)}" '
                       f'title="News, social media and policy mentions on Altmetric">'
                       f'<span class="m-k">Altmetric</span><span class="m-v m-go" aria-hidden="true">↗</span>'
                       f'<span class="sr-only"> attention for: {esc(title)}</span></a>')

    venue_line = f"<em>{esc(venue)}</em>, {nice_date(date)}" if venue else nice_date(date)
    return date, kind, bool(e.get("featured")), f"""<li class="pub" data-kind="{' '.join(tags)}">
<div class="pub-badges">{''.join(badges)}</div>
<strong class="pub-title">{esc(title)}</strong>
{authors_block(names, date, members, set(e.get('equal', [])))}
<span class="pub-venue">{venue_line}</span>
<div class="pub-foot"><span class="pub-links">{''.join(links)}</span><span class="pub-metrics">{''.join(metrics)}</span></div>
</li>"""


STYLE = """<!-- PUBLICATIONS-STYLE:START -->
<style>
.pub-filter{display:flex;flex-wrap:wrap;gap:8px;margin:0;padding:0;border:0}
.pub-filter input{position:absolute;opacity:0;width:1px;height:1px}
.pub-filter label{display:inline-flex;align-items:center;gap:6px;min-height:36px;padding:0 14px;border:1px solid #CCCCCC;border-radius:999px;font-size:15px;font-weight:500;cursor:pointer;user-select:none}
.pub-filter label span{color:#646464;font-variant-numeric:tabular-nums}
.pub-filter label:hover{border-color:#000000}
.pub-filter input:checked+label{background:#000000;border-color:#000000;color:#FFFFFF}
.pub-filter input:checked+label span{color:#D9D9D9}
.pub-filter input:focus-visible+label{outline:3px solid #B07A12;outline-offset:2px}
.pub-yr{margin:0 0 16px;font-size:15px;font-weight:600;color:#646464;letter-spacing:.04em;font-variant-numeric:tabular-nums}
.pub-list{list-style:none;margin:0 0 40px;padding:0;display:flex;flex-direction:column;gap:28px}
.pub{display:flex;flex-direction:column;gap:3px}
.pub-badges{display:flex;flex-wrap:wrap;gap:6px}
.pub-badges:empty{display:none}
.pub-badges{margin-bottom:4px}
.b{display:inline-flex;align-items:center;min-height:22px;padding:0 9px;border-radius:999px;font-size:12.5px;font-weight:600;line-height:1;letter-spacing:.01em;border:1px solid transparent}
.b-feat{background:#FFF4DC;color:#6B4700;border-color:#E9C77A}
.b-pre{background:#EEF3FB;color:#1F4E8C;border-color:#B9CCEB}
.b-kind{background:#F2F2F2;color:#3D3D3D;border-color:#D9D9D9}
.b-oa{background:#EAF5EE;color:#1E6B3A;border-color:#B5DCC3}
.pub-title{font-weight:600;font-size:18px;line-height:1.4}
.pub-authors{font-size:16px;line-height:1.5}
.pub-all{font-size:14px;color:#646464}
.pub-all summary{cursor:pointer;width:max-content}
.pub-all[open] summary{margin-bottom:4px}
.pub-venue{color:#646464;font-size:16px}
.pub-foot{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px 20px;margin-top:6px}
.pub-links{display:flex;flex-wrap:wrap;gap:4px 20px;font-size:15px}
.pub-metrics{display:flex;flex-wrap:wrap;gap:6px}
a.m{display:inline-flex;align-items:stretch;border:1px solid #D9D9D9;border-radius:6px;overflow:hidden;font-size:12.5px;line-height:1;text-decoration:none;color:#000000}
a.m:hover{border-color:#000000}
.m-k{padding:5px 7px;background:#F5F5F5;color:#3D3D3D;font-weight:500}
.m-v{padding:5px 8px;font-weight:700;font-variant-numeric:tabular-nums}
.m-go{font-weight:500;color:#646464}
.pub-note{margin:0;font-size:15px;color:#646464}
.pubs:has(#pf-paper:checked) .pub:not([data-kind~=article]),
.pubs:has(#pf-pre:checked) .pub:not([data-kind~=preprint]),
.pubs:has(#pf-comm:checked) .pub:not([data-kind~=commentary]){display:none}
.pubs:has(#pf-paper:checked) .pub-year:not(:has([data-kind~=article])),
.pubs:has(#pf-pre:checked) .pub-year:not(:has([data-kind~=preprint])),
.pubs:has(#pf-comm:checked) .pub-year:not(:has([data-kind~=commentary])){display:none}
.pubs:has(#pf-paper:checked) .pub-era:not(:has([data-kind~=article])),
.pubs:has(#pf-pre:checked) .pub-era:not(:has([data-kind~=preprint])),
.pubs:has(#pf-comm:checked) .pub-era:not(:has([data-kind~=commentary])){display:none}
</style>
<!-- PUBLICATIONS-STYLE:END -->"""


def era_section(title, subtitle, items, first, by_year=True):
    items = sorted(items, key=lambda t: t[0], reverse=True)
    if by_year:
        years = OrderedDict()
        for date, _, _, li in items:
            years.setdefault(date[:4], []).append(li)
        groups = "\n".join(
            f'<div class="pub-year"><h3 class="pub-yr">{y}</h3>\n<ol class="pub-list">\n' + "\n".join(lis) + "\n</ol></div>"
            for y, lis in years.items())
    else:
        # In the Featured section the "Featured" badge would only repeat the heading.
        lis = [li.replace('<span class="b b-feat">★ Featured</span>', '') for _, _, _, li in items]
        groups = '<div class="pub-year">\n<ol class="pub-list">\n' + "\n".join(lis) + "\n</ol></div>"
    pad = "24px 0 0" if first else "48px 0 0"
    return f"""<section class="pub-era" style="display: flex; flex-wrap: wrap; align-items: baseline; gap: 16px 48px; padding: {pad}; border-top: 1px solid #E7E7E7">
<div style="flex: 1 1 220px; display: flex; flex-direction: column; gap: 4px">
<h2 style="margin: 0; font-size: 22px; line-height: 1.3; font-weight: 600">{title}</h2>
<p style="margin: 0; font-size: 15px; color: #646464">{subtitle}</p>
</div>
<div style="flex: 999 1 560px; min-width: 0; max-width: 72ch">
{groups}
</div>
</section>"""


def main():
    cfg = json.loads(DATA.read_text())
    members = cfg["lab_members"]
    entries = cfg["works"]
    found = fetch_openalex(entries)
    missing = [e.get("doi") or e.get("openalex") for e in entries
               if found.get((e.get("doi") or "").lower() or e.get("openalex")) is None]
    if missing:
        sys.exit("Not found in OpenAlex: " + ", ".join(missing))

    key = os.environ.get("ALTMETRIC_API_KEY")
    altmetric = fetch_altmetric([e["doi"] for e in entries if "doi" in e], key) if key else {}
    if not key:
        print("No ALTMETRIC_API_KEY set; showing Altmetric links without scores.")
    items = [build_item(e, found[(e.get("doi") or "").lower() or e["openalex"]], members, altmetric) for e in entries]
    lab = [t for t in items if t[0] >= cfg["lab_start"]]
    earlier = [t for t in items if t[0] < cfg["lab_start"]]
    n = Counter(k for _, k, _, _ in items)
    first_year = min(t[0] for t in items)[:4]
    today = datetime.date.today()
    updated = f"{MONTHS[today.month - 1]} {today.year}"

    def chip(id_, label, count, checked=False):
        return (f'<input type="radio" name="pub-filter" id="{id_}"{" checked" if checked else ""}>'
                f'<label for="{id_}">{label} <span>{count}</span></label>')

    body = f"""<!-- PUBLICATIONS:START (generated by scripts/build_publications.py from data/publications.json; edit those, not this block) -->
<div style="max-width: 1120px; margin: 0 auto; padding: 56px clamp(20px, 5vw, 48px) 72px">
<p style="margin: 0 0 12px; font-size: 19px; line-height: 1.55">Everything published by members of the Olm Lab while in the lab, along with Matt Olm’s earlier work. Lab members’ names are in <strong style="font-weight: 600">bold</strong>. You can also find these on <a href="https://scholar.google.com/citations?user=BoDUkpMAAAAJ&amp;hl=en">Google Scholar</a> and <a href="https://www.ncbi.nlm.nih.gov/myncbi/matthew.olm.1/bibliography/public/">PubMed</a>.</p>
<p class="pub-note" style="margin: 0 0 28px">Citation counts come from OpenAlex and were last updated in {updated}. Google Scholar’s counts are usually somewhat higher.</p>
<div class="pubs">
<fieldset class="pub-filter" style="margin: 0 0 32px">
<legend class="sr-only">Show</legend>
{chip("pf-all", "All", len(items), True)}
{chip("pf-paper", "Papers", n["article"])}
{chip("pf-pre", "Preprints", n["preprint"])}
{chip("pf-comm", "Commentaries", n["commentary"])}
</fieldset>
{era_section("Featured", "Selected papers and tools", [t for t in items if t[2]], True, by_year=False)}
{era_section("At the Olm Lab", f"CU Boulder, {cfg['lab_start'][:4]}–present", lab, False)}
{era_section("Earlier work", f"Matt Olm, {first_year}–{cfg['lab_start'][:4]}", earlier, False)}
</div>
<p class="pub-note">* Equal contribution</p>
</div>
<!-- PUBLICATIONS:END -->"""

    page = PAGE.read_text()
    if "<!-- PUBLICATIONS:START" in page:
        page = re.sub(r"<!-- PUBLICATIONS:START.*?<!-- PUBLICATIONS:END -->", lambda _: body, page, flags=re.S)
    else:
        start = '<div style="max-width: 1120px; margin: 0 auto; padding: 56px clamp(20px, 5vw, 48px) 72px">'
        i = page.index(start)
        j = page.index("\n</div>\n\n</main>", i) + len("\n</div>")
        page = page[:i] + body + page[j:]
    if "<!-- PUBLICATIONS-STYLE:START" in page:
        page = re.sub(r"<!-- PUBLICATIONS-STYLE:START.*?<!-- PUBLICATIONS-STYLE:END -->", lambda _: STYLE, page, flags=re.S)
    else:
        page = page.replace("</head>", STYLE + "\n</head>", 1)
    PAGE.write_text(page)
    print(f"Wrote {len(items)} works ({len(lab)} at the lab, {len(earlier)} earlier) to {PAGE.name}")


if __name__ == "__main__":
    main()
