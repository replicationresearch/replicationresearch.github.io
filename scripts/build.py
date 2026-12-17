#!/usr/bin/env python3
"""Render the static mirror site from data/*.json into _site/.

BASE_URL (env) is the path the site is served under. replicationresearch.
github.io is a <user-or-org>.github.io repo, so GitHub Pages serves it at
the domain root ("/") - a plain project-pages repo would need "/<repo>/"
instead. The __BASE__ placeholder in harvested HTML is replaced with it.
"""

import datetime
import html
import json
import os
import re
import shutil
import sys
import urllib.parse

from bs4 import BeautifulSoup, NavigableString
from jinja2 import Environment, FileSystemLoader, select_autoescape

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from pdf_fulltext import extract_fulltext
except ImportError:  # pymupdf not installed - build without full-text sections
    def extract_fulltext(pdf_path, fig_url_prefix):
        return {"html": "", "figures": []}
    print("pymupdf not available - skipping PDF full-text extraction.")
from manuscript_override import load_override, apply_table_overrides
from manuscript_fulltext import build_fulltext
from jats import build_jats, check as jats_check, pick_body
from sitemap import write_sitemap_and_robots

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
OUT = os.path.join(ROOT, "_site")
OVERRIDES = os.path.join(ROOT, "overrides")

BASE = os.environ.get("BASE_URL", "/")
# Public origin the site is served from: canonical links, Open Graph URLs and
# the sitemap are absolute. Other deployments (e.g. a GitLab copy) set SITE_URL
# to their own address.
SITE_URL = os.environ.get("SITE_URL", "https://www.replicationresearch.org").rstrip("/")
if not BASE.startswith("/"):
    BASE = "/" + BASE
if not BASE.endswith("/"):
    BASE += "/"


def load(name):
    with open(os.path.join(DATA, name), encoding="utf-8") as fh:
        return _rebase(json.load(fh))


def _rebase(value):
    if isinstance(value, str):
        return value.replace("__BASE__", BASE)
    if isinstance(value, list):
        return [_rebase(v) for v in value]
    if isinstance(value, dict):
        return {k: _rebase(v) for k, v in value.items()}
    return value


# Site-wide notice banner (dark red strip above the header on every page);
# None = no banner (e.g. the OJS-upgrade notice of 9-13 November 2026, whose
# text was: "Please note that no submissions will be accepted from 9 to 13
# November due to the OJS system upgrade!"). "until" (inclusive, YYYY-MM-DD) hides it in the
# visitor's browser after that day even if the site hasn't been rebuilt.
BANNER = None
# BANNER = {"text": "...", "until": "YYYY-MM-DD"}

FURTHER_PROJECTS = [
    {
        "title": "Replication Journal Federation",
        "img": "project-rjf.png",
        "url": "https://forrt.org/rjf/",
        "blurb": "A federation of journals championing replication "
                 "research together.",
    },
    {
        "title": "FLoRA Explorer",
        "img": "project-flora.png",
        "url": "https://forrt.org/flora-explorer/",
        "blurb": "Browse FORRT's Library of Reproduction and Replication "
                 "Attempts.",
    },
    {
        "title": "Handbook for Reproduction and Replication Studies",
        "img": "project-handbook.png",
        "url": "https://forrt.org/replication-handbook/",
        "blurb": "Practical, field-tested guidance for planning and "
                 "conducting replication work.",
    },
    {
        "title": "FORRT Replication Hub",
        "img": "project-hub.png",
        "url": "https://forrt.org/replication-hub/",
        "blurb": "Track, explore, disseminate, and conduct replications "
                 "in one place.",
    },
    {
        "title": "Zotero Replication Checker",
        "img": "project-zotero.png",
        "url": "https://forrt.org/flora-zotero/",
        "blurb": "A Zotero plugin that flags whether a reference in your "
                 "library has been replicated.",
    },
    {
        "title": "Love Replications Week",
        "img": "project-love-week.png",
        "url": "https://forrt.org/love-replications-week/",
        "blurb": "An annual celebration of replication research, with "
                 "events and showcases across the community.",
    },
    {
        "title": "Guess the Replication",
        "img": "project-guess.png",
        "url": "https://lukasroeseler.github.io/GuessTheReplication/",
        "blurb": "A quiz game that tests your intuitions about which "
                 "studies replicate.",
    },
    {
        "title": "Replication Atlas",
        "img": "project-atlas.svg",
        "url": "https://forrt.org/flora-replication-atlas/",
        "blurb": "Search any study to see whether it has been replicated, "
                 "powered by FORRT's FLoRA database.",
    },
    {
        "title": "FORRT ORE (Open Research Extension)",
        "img": "project-ore.png",
        "url": "https://forrt.org/forrt-ore/",
        "blurb": "A browser extension that shows replications, retractions, "
                 "PubPeer discussions, and open-access copies as you read.",
    },
]

SUBMISSION_RESOURCES = [
    {
        "title": "Manuscripts Under Review",
        "blurb": "See what submissions are currently under review.",
        "url": BASE + "#under-review",
    },
    {
        "title": "Pre-Submission Inquiry",
        "blurb": "Not sure your project is a fit? Check with the editors "
                 "before you write the full manuscript.",
        "url": "https://docs.google.com/forms/d/e/1FAIpQLScktynmACLlyYc7Ezp1dmcEWoyvr02Xy2D59F8o3JZyhCCaGw/viewform",
    },
    {
        "title": "Cover Letter Template",
        "blurb": "An optional template for the cover letter accompanying "
                 "your submission.",
        "url": "https://ejournals.uni-muenster.de/replicationresearch/libraryFiles/downloadPublic/180",
    },
    {
        "title": "Manuscript Template",
        "blurb": "An optional template for reproductions and "
                 "replications, hosted on OSF.",
        "url": "https://osf.io/brxtd/overview",
    },
]

REVIEWER_RESOURCES = [
    {
        "title": "Review Reports",
        "blurb": "Published peer review reports for completed submissions "
                 "(accepted or declined).",
        "url": "https://zenodo.org/communities/r2/records?q=review&l=list&p=1&s=10&sort=bestmatch",
    },
    {
        "title": "PubPeer Comments",
        "blurb": "Follow ongoing reviews as they happen, posted publicly "
                 "on PubPeer.",
        "url": 'https://pubpeer.com/search?q="Replication+Research+Peer+Review"',
    },
    {
        "title": "Reproducibility Certificates",
        "blurb": "Certificates confirming a submission's computational "
                 "reproducibility.",
        "url": 'https://zenodo.org/communities/r2/records?q="reproducibility%20certificate"&l=list&p=1&s=10&sort=bestmatch',
    },
]

TOOLS = [
    {
        "title": "Initial check",
        "img": "initialcheck.png",
        "blurb": "Desk-stage screening workflow and published initial "
                 "editorial checks for R2 submissions.",
        "url": "https://www.replicationresearch.org/initialcheck/index.html",
    },
    {
        "title": "Synthetic data generator",
        "img": "synth.png",
        "blurb": "Create privacy-preserving synthetic datasets when raw "
                 "human-subjects data cannot be shared.",
        "url": "https://www.replicationresearch.org/synth/",
    },
    {
        "title": "Issue Images generator",
        "img": "r2i2.png",
        "blurb": "Procedural cover-image generator (R2I2) for annual volumes "
                 "and special issues.",
        "url": "https://www.replicationresearch.org/r2i2/",
    },
    {
        "title": "Reviewer browser",
        "img": "reviewer-browser.png",
        "blurb": "Search and filter potential reviewers from FORRT by "
                 "research topics, methods, and roles.",
        "url": "https://lukaswallrich.github.io/forrt-reviewer-browser/",
    },
    {
        "title": "Manuscript Maker",
        "img": "manuscriptmaker.png",
        "blurb": "Typeset and preview .docx, .pdf, Markdown, or LaTeX "
                 "manuscripts in the Replication Research design.",
        "url": "https://lukasroeseler.github.io/manuscriptmaker/preview/",
    },
    {
        "title": "Dissemination Dashboard",
        "img": "r2d2.png",
        "blurb": "Bibliometrics, altmetrics, and OJS usage statistics (R2D2) "
                 "for published R2 articles.",
        "url": "https://lukasroeseler.github.io/r2d2/",
    },
    {
        "title": "ReproCrowd",
        "img": "reprocrowd.png",
        "blurb": "FORRT's crowdsourced platform for running and documenting "
                 "numerical reproductions.",
        "url": "https://forrt.org/reprocrowd/",
    },
    {
        "title": "Manuscriptchecker",
        "img": "manuscriptchecker.png",
        "blurb": "Automated meta-scientific quality checks for manuscripts "
                 "(MüCOS).",
        "url": "https://www.replicationresearch.org/manuscriptchecker/",
    },
]


def sort_issues_newest_first(issues, articles_by_path):
    """Newest-first order for issues and, within each issue's sections, its
    articles - rather than trusting whatever order OJS's archive/TOC pages
    happen to render in, which isn't guaranteed to stay newest-first.
    """
    def article_date(url_path):
        return (articles_by_path.get(url_path) or {}).get("datePublished") or ""

    issues = sorted(issues, key=lambda i: i.get("datePublished") or "",
                     reverse=True)
    for issue in issues:
        for section in issue["sections"]:
            section["articles"] = sorted(section["articles"],
                                          key=article_date, reverse=True)
    return issues


SURNAME_RE = re.compile(
    r"((?:(?:van|von|de|der|den|di|da|del|la|le|ter|ten|op|het)\s+)*"
    r"[A-ZÀ-Þ][\w'’.\-]*(?:\s[A-ZÀ-Þ][\w'’\-]*)?)"
    r"\s*,\s*[A-ZÀ-Þ]\.")

# ACL/computational-linguistics style bibliography entries look like
# "Firstname Middle Lastname[, Firstname2 Lastname2, ...][, and|and
# Firstname_n Lastname_n]. YYYY[a-z]?. Title..." - given-name-first order
# (no comma before the surname, unlike APA), and a bare "YYYY." rather than
# "(YYYY)". _ACL_ENTRY_RE finds the author segment + year; _ACL_SPLIT_RE
# then breaks that segment into individual names on every comma or " and ".
_ACL_ENTRY_RE = re.compile(r"^(.*?)\.\s*(\d{4}[a-z]?)\.\s")
_ACL_SPLIT_RE = re.compile(r",\s*(?:and\s+)?|\s+and\s+")

TAG_RE = re.compile(r"<[^>]*>")


def _reference_html(p):
    """Inner HTML of a reference <p>, whitespace-collapsed but with any
    <a href="https://doi.org/..."> link OJS wraps the DOI in kept intact -
    so the citation tooltip's DOI renders as a clickable link, not just
    plain text. Text nodes are escaped by hand since NavigableString yields
    already-decoded text (a literal "&" would otherwise corrupt the HTML
    fragment this gets spliced into); tag nodes serialize pre-escaped.
    """
    parts = []
    for node in p.contents:
        if isinstance(node, NavigableString):
            parts.append(html.escape(re.sub(r"\s+", " ", str(node))))
        else:
            parts.append(str(node))
    fragment = "".join(parts).strip()
    return re.sub(r"\s+([,.;:])", r"\1", fragment)


def _acl_surname(name):
    """Best-effort surname from one ACL-style "Firstname Middle Lastname"
    name: the last whitespace-separated token, which also does the right
    thing for a hyphenated given name ("Chih-Jen Lin" -> "Lin") and an
    initialed middle name ("Andrew W. E. McDonald" -> "McDonald")."""
    name = name.strip().rstrip(".")
    parts = name.split()
    return parts[-1] if parts else name


def _reference_entries(references_html):
    """[(html_fragment, surnames[], "YYYY[x]"), ...] parsed from the
    OJS-scraped reference list - one <p> per reference. Tries APA style
    first ("Surname, F., & Surname2, G. (YYYY[x]). Title..."); if that
    doesn't match, falls back to ACL/computational-linguistics style
    ("Firstname Lastname and Firstname2 Lastname2. YYYY[x]. Title...",
    e.g. as used in scripts/manuscript_override.py-sourced references
    too) - see _ACL_ENTRY_RE. Entries whose leading author/year can't be
    parsed by either are skipped (never shown as a tooltip is safer than
    a wrong one).
    """
    soup = BeautifulSoup(references_html or "", "html.parser")
    entries = []
    for p in soup.find_all("p"):
        text = re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip()
        m = re.match(r"^(.*?)\((\d{4}[a-z]?)\)", text)
        if m:
            author_segment, year = m.group(1), m.group(2)
            surnames = SURNAME_RE.findall(author_segment)
            if not surnames:
                m2 = re.match(r"^([A-ZÀ-Þ][\w'’\-]+)", author_segment.strip())
                if m2:
                    surnames = [m2.group(1)]
        else:
            m3 = _ACL_ENTRY_RE.match(text)
            if not m3:
                continue
            author_segment, year = m3.group(1), m3.group(2)
            names = [n.strip() for n in _ACL_SPLIT_RE.split(author_segment) if n.strip()]
            if len(names) >= 2 and " " not in names[0]:
                # ASA/Chicago style: "Aigner, Dennis J., and Glen G. Cain" - the
                # first author is inverted (surname, given names), the rest are not.
                surnames = [names[0]] + [_acl_surname(n) for n in names[2:]]
            else:
                surnames = [_acl_surname(n) for n in names]
        if surnames:
            entries.append((_reference_html(p), surnames, year))
    return entries


def linkify_citation(citation, doi_url):
    """HTML version of the plain-text CSL citation with its DOI URL (which
    OJS's csl-entry always spells out verbatim at the end) turned into a
    clickable link, so "How to cite" doesn't show it as inert text.
    """
    if not citation:
        return ""
    escaped = html.escape(citation)
    if doi_url:
        needle = html.escape(doi_url)
        if needle in escaped:
            escaped = escaped.replace(
                needle, '<a href="%s">%s</a>' % (needle, needle), 1)
    return escaped


def link_citations(fulltext_html, references_html):
    """Wrap in-text citations like "Dreber &amp; Johannesson (2025a)" with a
    hoverable tooltip showing the matching full reference - from OJS's
    reference list (the authoritative source both in the sidebar and here;
    full-text extraction already skips the PDF's own copy of it), not the
    PDF's own in-text formatting.
    """
    entries = _reference_entries(references_html)
    if not entries:
        return fulltext_html

    lookup = {}
    for full_html, surnames, year in entries:
        if len(surnames) == 1:
            whos = [surnames[0]]
        elif len(surnames) == 2:
            # Both joiners are real in-text forms, not just an APA-vs-ACL
            # split: "&" is the parenthetical-citation convention, "and"
            # the narrative one ("Smith and Jones (2020) found...") - and
            # it's also literally what ACL-style bibliographies + their
            # in-text citations use even parenthetically (e.g. "(Abbasi
            # and Chen, 2008)"). Generating surface forms for both covers
            # every case actually observed rather than assuming one style.
            whos = ["%s & %s" % (surnames[0], surnames[1]),
                    "%s and %s" % (surnames[0], surnames[1])]
        else:
            whos = ["%s et al." % surnames[0]]
        full = full_html
        # "van de Schoot" in the reference list is "Van de Schoot" when it
        # starts an in-text citation.
        whos = whos + [w[:1].upper() + w[1:] for w in whos if w[:1].islower()]
        for who in whos:
            who_amp = who.replace("&", "&amp;")
            # Every surface form the citation might take in-text: narrative
            # "(YYYY)", and the two parenthetical spacings seen in practice -
            # some journals put a comma before the year, some don't (the
            # latter also covers multi-citation groups like "(A 2020; B et
            # al. 2021)", since each piece is matched on its own without
            # the shared parens).
            for surface in ("%s (%s)" % (who_amp, year),
                            "%s, %s" % (who_amp, year),
                            "%s %s" % (who_amp, year),
                            "%s (%s" % (who_amp, year)):     # "Smith (2024: 895)"
                lookup.setdefault(surface, full)

    if not lookup:
        return fulltext_html
    # Longest surface text first, so a 3-author "et al." form can't be
    # pre-empted by a shorter, coincidentally-overlapping match.
    surfaces = sorted(lookup, key=len, reverse=True)
    pattern = re.compile("(" + "|".join(re.escape(s) for s in surfaces) + ")")

    def repl(m):
        surface = m.group(1)
        return ('<span class="cite-ref" tabindex="0">%s'
                '<span class="cite-tooltip">%s</span></span>'
                % (surface, lookup[surface]))

    # Substitute only in the text between tags, never inside a tag itself -
    # a figure caption (rendered into alt="...") that happens to match a
    # citation surface would otherwise get tooltip markup injected into the
    # attribute value, breaking it.
    tags = TAG_RE.findall(fulltext_html)
    parts = TAG_RE.split(fulltext_html)
    out = [pattern.sub(repl, parts[0])]
    for tag, part in zip(tags, parts[1:]):
        out.append(tag)
        out.append(pattern.sub(repl, part))
    return "".join(out)


ZENODO_ITEM_BADGES = {"review": "static/img/badges/openreview.svg",
                      "certificate": "static/img/badges/reprocert.svg"}


def build_articles_index(articles, zenodo_items=()):
    """Payload for the client-side Articles browsing page: one compact
    record per article - search/filter/sort all happen in the browser
    against this, so it only carries what's shown or filtered on, not
    full abstracts/references - plus the distinct sections/categories and
    year span needed to populate the filter controls.
    """
    records = []
    years = []
    sections, categories = set(), set()
    for a in articles:
        year = None
        if a.get("datePublished"):
            try:
                year = int(a["datePublished"][:4])
            except ValueError:
                pass
        if year:
            years.append(year)
        if a.get("section"):
            sections.add(a["section"])
        categories.update(a.get("categories") or [])
        stats = a.get("stats") or {}
        records.append({
            "title": a["title"],
            "subtitle": a.get("subtitle") or "",
            "url": "articles/%s/" % a["urlPath"],
            "section": a.get("section") or "",
            "categories": a.get("categories") or [],
            "authors": [au["name"] for au in a.get("authors") or []],
            "year": year,
            "date": a.get("datePublished") or "",
            "views": stats.get("totalViews"),
            "downloads": stats.get("pdfDownloads"),
            "type": "article",
        })
    # Review reports and reproducibility certificates (Zenodo records). They
    # inherit section/categories from the article they belong to so the
    # existing filters treat them consistently; views/downloads are Zenodo's.
    for item in zenodo_items:
        parent = item.get("belongsTo") or {}
        try:
            year = int(item["date"][:4])
        except (KeyError, ValueError):
            year = None
        if year:
            years.append(year)
        categories.update(parent.get("categories") or [])
        records.append({
            "title": item["title"],
            "subtitle": "",
            "url": item["url"],
            "external": True,
            "section": parent.get("section") or "",
            "categories": parent.get("categories") or [],
            "authors": item.get("authors") or [],
            "year": year,
            "date": item.get("date") or "",
            "views": item.get("views"),
            "downloads": item.get("downloads"),
            "type": item["kind"],
            "badge": ZENODO_ITEM_BADGES.get(item["kind"], ""),
            "belongsTo": {"title": parent["title"],
                          "url": ("articles/%s/" % parent["urlPath"])
                                 if parent.get("urlPath") else ""}
                         if parent.get("title") else None,
        })
    records.sort(key=lambda r: r["date"], reverse=True)
    this_year = datetime.date.today().year
    return {
        "records": records,
        "sections": sorted(sections),
        "categories": sorted(categories),
        "yearMin": min(years) if years else this_year,
        "yearMax": max(years) if years else this_year,
    }


def normalize_article_stats(stats):
    """Fill in missing keys with None so templates never render a blank
    number, and compute the combined view count shown in the compact
    article-card pill (OJS abstract views + GoatCounter mirror views).
    """
    if not stats:
        return None
    ojs_views = stats.get("ojsViews")
    mirror_views = stats.get("mirrorViews")
    parts, total = [], 0
    if ojs_views is not None:
        total += ojs_views
        parts.append("%d on OJS" % ojs_views)
    if mirror_views is not None:
        total += mirror_views
        parts.append("%d on this mirror" % mirror_views)
    stats["ojsViews"] = ojs_views
    stats["mirrorViews"] = mirror_views
    stats["pdfDownloads"] = stats.get("pdfDownloads")
    stats["totalViews"] = total if parts else None
    stats["viewsBreakdown"] = " · ".join(parts) if parts else ""
    return stats


def main():
    journal = load("journal.json")
    # The scraped footer HTML ends with a "hosted by hbz" logo paragraph.
    # Pull it out so the template can group it next to the OJS/PKP badge
    # (both are "who runs this" credits) instead of leaving it stranded as
    # a large logo on its own row. Falls back gracefully if the markup or
    # the image ever changes: the logo just stays in footerHtml.
    footer_html = journal.get("footerHtml") or ""
    m = re.search(r"<p>\s*(<a\b[^>]*>)?\s*<img\b[^>]*>\s*(</a>)?\s*</p>",
                  footer_html, re.I | re.S)
    if m:
        journal["hostedByHtml"] = m.group(0)
        journal["footerHtml"] = footer_html[:m.start()] + footer_html[m.end():]
    else:
        journal["hostedByHtml"] = ""
    issues = load("issues.json")
    articles = load("articles.json")
    pages = load("pages.json")
    announcements = load("announcements.json")
    stats = load("stats.json")
    for p in pages + announcements:
        p["html"] = fix_harvested_typos(p.get("html") or "")

    submissions = None
    submissions_path = os.path.join(DATA, "submissions.json")
    if os.path.exists(submissions_path):
        submissions = load("submissions.json")

    under_review = []
    under_review_path = os.path.join(DATA, "under_review.json")
    if os.path.exists(under_review_path):
        under_review = load("under_review.json")

    # Normalize TeX-style quotes ( ``...'' ) that come through in some
    # Crossref-sourced titles/subtitles before they reach any template
    # or the submissions chart's hover cards.
    for a in articles:
        a["title"] = fix_typography(a.get("title"))
        if a.get("subtitle"):
            a["subtitle"] = fix_typography(a["subtitle"])
    for r in under_review:
        r["title"] = fix_typography(r.get("title"))

    # Shown on both the Submissions page and the homepage's Under Review
    # card - computed once here so both render() calls can share it.
    submissions_charts = None
    if submissions and submissions.get("monthly"):
        submissions_charts = {
            "monthlyChart": submissions_stacked_chart(
                submissions.get("monthlyByStatus"), submissions["monthly"],
                items=submissions.get("items"),
                stages={str(r.get("id")): _stage_key(r.get("status"))
                        for r in under_review},
                links=_submission_links(submissions.get("items"), articles,
                                        under_review)),
            "statusBar": status_stacked_bar(submissions["statusCounts"]),
            "statusCounts": submissions["statusCounts"],
            "total": submissions["total"],
        }

    team = {}
    team_path = os.path.join(DATA, "team.json")
    if os.path.exists(team_path):
        team = team_with_photos(load("team.json"))

    reviewers = []
    if os.path.exists(os.path.join(DATA, "reviewers.json")):
        reviewers = load("reviewers.json")

    published_extras = {}
    published_extras_path = os.path.join(DATA, "published_extras.json")
    if os.path.exists(published_extras_path):
        published_extras = load("published_extras.json")

    articles_by_path = {a["urlPath"]: a for a in articles}
    issues = sort_issues_newest_first(issues, articles_by_path)
    # Figure PNGs extracted from PDFs, held in memory until after the
    # assets/static copytree calls (their destination must not exist yet).
    fulltext_figures = []
    jats_outputs = []            # (urlPath, xml bytes, [(figure name, bytes)])
    for a in articles:
        # A hand-curated Markdown export of the copy-edited manuscript, if
        # one exists for this article, supplies cleaner tables/references
        # than what PDF extraction/the OJS scrape produce - see
        # scripts/manuscript_override.py's own docstring. Reading it here,
        # before referencesHtml is otherwise used below, so citation
        # tooltips build against whichever reference list ends up
        # canonical.
        override = load_override(OVERRIDES, a["urlPath"])
        if override and override.get("referencesHtml"):
            a["referencesHtml"] = override["referencesHtml"]

        a["stats"] = normalize_article_stats(stats.get(a["submissionId"]))
        pub_month = a["datePublished"][:7] if a.get("datePublished") else None
        a["statsChart"] = stats_chart(a["stats"], pub_month) if a["stats"] else ""
        extras = published_extras.get((a.get("doi") or "").strip().lower()) or {}
        # Data/Materials/Code often point at the same deposit (e.g. one
        # GitHub repo that doubles as both the materials and the code) -
        # merge those specific rows instead of repeating an identical link
        # two or three times in the sidebar text list.
        merge_fields = (("materialsUrl", "Materials"), ("dataUrl", "Data"),
                         ("codeUrl", "Code"))
        merged_by_url = {}
        merged_order = []
        for key, label in merge_fields:
            url = extras.get(key)
            if not url:
                continue
            if url not in merged_by_url:
                merged_by_url[url] = []
                merged_order.append(url)
            merged_by_url[url].append(label)
        a["materials"] = [
            {"label": label, "url": extras[key]}
            for key, label in (("peerReviewUrl", "Peer Review Report"),
                               ("reproCertUrl", "Repro. Certificate"),
                               ("preregisteredUrl", "Preregistration"))
            if extras.get(key)
        ] + [
            {"label": ", ".join(merged_by_url[url]), "url": url}
            for url in merged_order
        ]
        a["badges"] = [
            {"label": label, "url": extras[key], "icon": icon}
            for key, label, icon in (
                ("preregisteredUrl", "Preregistered", "static/img/badges/preregestered.png"),
                ("materialsUrl", "Open Materials", "static/img/badges/openmaterial.png"),
                ("dataUrl", "Open Data", "static/img/badges/opendata.png"),
                ("codeUrl", "Open Code", "static/img/badges/opencode.png"),
                ("reproCertUrl", "Reproducibility Certificate", "static/img/badges/reprocert.svg"),
                ("peerReviewUrl", "Open Review", "static/img/badges/openreview.svg"))
            if extras.get(key)
        ]
        a["laySummary"] = extras.get("laySummary") or ""
        # ISO date from the editors' sheet; only trusted if it parses as one
        # (an unparseable cell is kept as raw text by fetch.py).
        sub_date = extras.get("submissionDate") or ""
        a["submissionDate"] = sub_date if re.match(r"^\d{4}-\d{2}-\d{2}$", sub_date) else ""
        a["citationHtml"] = linkify_citation(a.get("citation"), a.get("doiUrl"))
        pdf = next((g for g in a["galleys"] if g["localPdf"]), None)
        a["pdf"] = pdf
        a["fullTextHtml"] = ""
        if pdf:
            a["pdfLocalUrl"] = BASE + "assets/pdf/" + pdf["localPdf"]
            a["viewerUrl"] = (BASE + "static/pdfjs/web/viewer.html?file="
                              + urllib.parse.quote(a["pdfLocalUrl"], safe="")
                              + "#zoom=page-width")
            pdf_path = os.path.join(ROOT, "assets", "pdf", pdf["localPdf"])
            if os.path.exists(pdf_path):
                prefix = BASE + "assets/fulltext/" + a["urlPath"] + "-"
                # overrides/<id>.fulltext-md next to overrides/<id>.md: build
                # the HTML view from the manuscript's Markdown instead of the
                # PDF (see scripts/manuscript_fulltext.py).
                slug = os.path.basename(a["urlPath"])
                md_path = os.path.join(OVERRIDES, slug + ".md")
                from_md = (os.path.exists(os.path.join(OVERRIDES, slug + ".fulltext-md"))
                           and os.path.exists(md_path))
                result = None
                if from_md:
                    try:
                        with open(md_path, encoding="utf-8") as fh:
                            result = build_fulltext(fh.read(), prefix)
                    except Exception as e:  # noqa: BLE001 - fall back to the PDF
                        print("  %s: Markdown full text failed (%s), using the PDF"
                              % (a["urlPath"], e), file=sys.stderr)
                        from_md = False
                if result is None:
                    result = extract_fulltext(pdf_path, prefix)
                full_html = result["html"]
                if full_html and not from_md and override and override.get("tables"):
                    full_html = apply_table_overrides(full_html, override["tables"],
                                                       a["urlPath"])
                if full_html and a.get("referencesHtml"):
                    full_html = link_citations(full_html, a["referencesHtml"])
                a["fullTextHtml"] = full_html
                for name, png in result["figures"]:
                    fulltext_figures.append(
                        (a["urlPath"] + "-" + name, png))
        else:
            a["pdfLocalUrl"] = a["viewerUrl"] = ""

        # overrides/<id>.jats: also publish a JATS XML version (scripts/jats.py;
        # WIP, derived - the PDF stays canonical). Body from the Markdown if
        # there is one, else from the PDF-derived HTML.
        a["jatsUrl"] = ""
        if os.path.exists(os.path.join(OVERRIDES, os.path.basename(a["urlPath"]) + ".jats")):
            try:
                jslug = os.path.basename(a["urlPath"])
                body, jfigs, jsource = pick_body(jslug, OVERRIDES, a["fullTextHtml"], jslug + "-")
                jxml, jnames = build_jats(a, body, SITE_URL, journal, jsource, link=link_citations)
                problems = jats_check(jxml, jnames, {jslug + "-" + n for n, _ in jfigs})
                if problems:
                    print("  %s: JATS XML has problems (%s), not published"
                          % (a["urlPath"], "; ".join(problems)), file=sys.stderr)
                else:
                    a["jatsUrl"] = BASE + "articles/%s/jats/%s.xml" % (jslug, jslug)
                    jats_outputs.append((jslug, jxml, jfigs))
            except Exception as e:  # noqa: BLE001 - the JATS file is optional
                print("  %s: JATS XML failed (%s)" % (a["urlPath"], e), file=sys.stderr)

    # Navigation: group nav entries that share a top-level dropdown in OJS.
    nav = build_nav(journal["nav"], pages)

    env = Environment(
        loader=FileSystemLoader(os.path.join(ROOT, "templates")),
        autoescape=select_autoescape(["html"]),
    )
    env.filters["excerpt"] = excerpt
    env.filters["slugify"] = slugify

    common = {
        "base": BASE,
        "site_url": SITE_URL,
        "banner": BANNER,
        "journal": journal,
        "nav": nav,
        "issues": issues,
        "announcements": announcements,
        "built": datetime.datetime.now(datetime.timezone.utc)
                 .strftime("%Y-%m-%d %H:%M UTC"),
    }

    if os.path.exists(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)

    def render(template, out_path, **ctx):
        # Path of the page inside the site ("" = front page, "articles/ie/"),
        # and its absolute canonical address.
        page_path = out_path.replace(os.sep, "/")
        page_path = "" if page_path == "index.html" else (
            page_path[:-len("index.html")] if page_path.endswith("/index.html") else page_path)
        html = env.get_template(template).render(
            **common, page_path=page_path,
            page_url="" if page_path == "404.html" else SITE_URL + BASE + page_path,
            **ctx)
        target = os.path.join(OUT, out_path)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(html)

    render("home.html", "index.html",
           articles_by_path=articles_by_path,
           recent_announcements=announcements[:3],
           further_projects=FURTHER_PROJECTS,
           under_review=under_review,
           submissions=submissions_charts)

    zenodo_items = []
    if os.path.exists(os.path.join(DATA, "zenodo_items.json")):
        zenodo_items = load("zenodo_items.json")
    articles_index = build_articles_index(articles, zenodo_items)
    render("articles.html", os.path.join("articles", "index.html"),
           articles_index=articles_index,
           articles_json=json.dumps(articles_index, ensure_ascii=False)
                             .replace("</", "<\\/"))

    network_blocks = [b for b in journal.get("sidebarBlocks") or []
                       if not b.get("titleHidden")]
    render("network.html", os.path.join("network", "index.html"),
           network_blocks=network_blocks)

    render("tools.html", os.path.join("tools", "index.html"),
           tools=TOOLS)

    render("issues.html", os.path.join("issues", "index.html"),
           articles_by_path=articles_by_path)
    for issue in issues:
        render("issue.html", os.path.join("issues", issue["id"], "index.html"),
               issue=issue, articles_by_path=articles_by_path)

    for a in articles:
        render("article.html",
               os.path.join("articles", a["urlPath"], "index.html"), article=a)

    render("announcements.html",
           os.path.join("announcements", "index.html"))
    for ann in announcements:
        render("announcement.html",
               os.path.join("announcements", ann["id"], "index.html"),
               announcement=ann)

    for page in pages:
        out = os.path.join(*page["slug"].split("/"), "index.html")
        if page["slug"] == "about/editorialTeam" and team.get("sections"):
            render("team.html", out, page=page, team=team, reviewers=reviewers)
        elif page["slug"] == "about/submissions":
            guide_html, guide_toc = sectionize_guide(page["html"])
            render("submissions.html", out, page=page,
                   resources=SUBMISSION_RESOURCES,
                   submissions=submissions_charts,
                   guide_html=guide_html, guide_toc=guide_toc)
        elif page["slug"] == "reviewer-guidelines":
            render("page.html", out, page=page,
                   resources=REVIEWER_RESOURCES,
                   resources_heading="Quick Links")
        else:
            render("page.html", out, page=page)

    # 404.html carries the recovery for IONOS's internal /defaultsite fallback
    # path; no separate page is generated for it.
    render("404.html", "404.html")

    # Static assets.
    shutil.copytree(os.path.join(ROOT, "assets"), os.path.join(OUT, "assets"))
    shutil.copytree(os.path.join(ROOT, "static"), os.path.join(OUT, "static"))
    if fulltext_figures:
        fig_dir = os.path.join(OUT, "assets", "fulltext")
        os.makedirs(fig_dir, exist_ok=True)
        for name, png in fulltext_figures:
            with open(os.path.join(fig_dir, name), "wb") as fh:
                fh.write(png)
    for jslug, jxml, jfigs in jats_outputs:
        jdir = os.path.join(OUT, "articles", jslug, "jats")
        os.makedirs(jdir, exist_ok=True)
        with open(os.path.join(jdir, jslug + ".xml"), "wb") as fh:
            fh.write(jxml)
        for name, data in jfigs:
            with open(os.path.join(jdir, jslug + "-" + name), "wb") as fh:
                fh.write(data)
    open(os.path.join(OUT, ".nojekyll"), "w").close()
    # Files that must sit in the site root as they are (search-console
    # verification files, ...): everything in site_root/.
    site_root = os.path.join(ROOT, "site_root")
    if os.path.isdir(site_root):
        for name in os.listdir(site_root):
            shutil.copy2(os.path.join(site_root, name), os.path.join(OUT, name))

    # sitemap.xml + robots.txt; lastmod only where the data has a real date.
    lastmods = {"articles/%s/" % a["urlPath"]: a.get("datePublished") or ""
                for a in articles}
    lastmods.update({"issues/%s/" % i["id"]: i.get("datePublished") or ""
                     for i in issues})
    lastmods.update({"announcements/%s/" % an["id"]: an.get("date") or ""
                     for an in announcements})
    n_urls = write_sitemap_and_robots(OUT, SITE_URL, BASE, lastmods)
    print("Wrote sitemap.xml (%d URLs) and robots.txt" % n_urls)

    n_pages = sum(len(files) for _, _, files in os.walk(OUT))
    print("Built %d files into _site/ (base URL %s)" % (n_pages, BASE))


def stats_chart(stats, min_month=None, width=256, height=96):
    """Inline SVG grouped-bar chart of monthly views and PDF downloads.

    The views series is OJS abstract views plus GoatCounter mirror views,
    summed per month - the same combination shown as the single "views"
    number on article cards, just over time. Downloads come straight from
    OJS (the mirror's Download button hits the canonical OJS URL, so OJS
    counts those too).

    min_month (a "YYYY-MM" string, typically the article's publication
    month) drops earlier months: an article published in April naturally
    has zero views/downloads for October through March because it didn't
    exist yet, and charting those as real zeros is misleading rather than
    informative.
    """
    ojs = stats.get("monthlyOjsViews") or {}
    mirror = stats.get("monthlyMirrorViews") or {}
    views = {m: ojs.get(m, 0) + mirror.get(m, 0)
             for m in set(ojs) | set(mirror)
             if not min_month or m >= min_month}
    downloads = {m: v for m, v in (stats.get("monthlyDownloads") or {}).items()
                 if not min_month or m >= min_month}
    months = sorted(set(views) | set(downloads))
    if len(months) < 2:
        return ""
    peak = max([*views.values(), *downloads.values(), 1])
    label_h = 14
    axis_w = 30       # room left of the y-axis for its tick labels
    plot_h = height - label_h
    x0, x1 = axis_w + 4, width - 6
    step = (x1 - x0) / (len(months) - 1)

    def point(i, value):
        # 4px headroom so the peak's dot isn't clipped at the top edge.
        return (x0 + i * step,
                4 + (plot_h - 8) * (1 - value / peak))

    parts = [
        '<line class="chart-axis" x1="%d" y1="2" x2="%d" y2="%d"/>'
        % (axis_w, axis_w, plot_h),
        '<line class="chart-axis" x1="%d" y1="%d" x2="%d" y2="%d"/>'
        % (axis_w, plot_h, width, plot_h),
        '<text class="chart-label" x="%d" y="10" text-anchor="end">%d</text>'
        % (axis_w - 4, peak),
        '<text class="chart-label" x="%d" y="%d" text-anchor="end">0</text>'
        % (axis_w - 4, plot_h),
    ]
    for series, css, kind in ((views, "views", "views"),
                              (downloads, "downloads", "downloads")):
        coords = [point(i, series.get(m, 0)) for i, m in enumerate(months)]
        parts.append('<polyline class="line-%s" points="%s"/>'
                     % (css, " ".join("%.1f,%.1f" % c for c in coords)))
        for (x, y), month in zip(coords, months):
            parts.append(
                '<circle class="dot-%s" cx="%.1f" cy="%.1f" r="2.5">'
                '<title>%s: %d %s</title></circle>'
                % (css, x, y, month, series.get(month, 0), kind))
    parts.append(
        '<text class="chart-label" x="%d" y="%d">%s</text>'
        '<text class="chart-label" x="%d" y="%d" text-anchor="end">%s</text>'
        % (axis_w, height - 2, months[0], width, height - 2, months[-1]))
    return ('<svg viewBox="0 0 %d %d" width="100%%" role="img" '
            'aria-label="Monthly readers: views and PDF downloads per month">'
            '%s</svg>' % (width, height, "".join(parts)))


# Bottom-to-top stacking order and colours (style.css) of the submissions
# chart. "Under review" is split by the stage the editors show publicly.
STACK_STATUSES = (("published", "status-published", "Published"),
                  ("copyEditing", "status-copyedit", "Copy-editing"),
                  ("withAuthors", "status-withauthor", "With author(s)"),
                  ("inReview", "status-inreview", "Under review / inviting reviewers"),
                  ("assessment", "status-assessment", "Initial editorial assessment"),
                  ("declined", "status-declined", "Declined"),
                  ("withdrawn", "status-withdrawn", "Withdrawn"),
                  ("submissions", "status-unknown", "Submissions"))


def _stage_key(stage):
    """Chart class for an under-review submission from its public "Stage
    website" text ("Copy-Editing", "With authors (1st revision)", "Pre-Review
    Revision", "Under review (2nd round)", "Inviting Reviewers", "Initial
    Editorial Assessment", ...)."""
    s = (stage or "").lower()
    if "copy" in s:
        return "copyEditing"
    if "author" in s or "revision" in s:
        return "withAuthors"
    if "assessment" in s:
        return "assessment"
    return "inReview"


def _chart_class(item, stages):
    if item["status"] == "underReview":
        return stages.get(item["id"], "inReview")
    return item["status"]          # published / declined / withdrawn


# Typos in the OJS source text, corrected at build time so the daily
# re-harvest doesn't bring them back. Remove an entry once OJS is fixed.
HARVEST_TYPO_FIXES = ((" ther ", " their "),
                      ("incldue", "include"),
                      ("need to be complement", "need to complement"),
                      ("(Stanford University, USA<", "(Stanford University, USA)<"),
                      ("On 10/10/2026, Replication Research was opened",
                       "On 10/10/2025, Replication Research was opened"))


def fix_harvested_typos(text):
    for wrong, right in HARVEST_TYPO_FIXES:
        text = text.replace(wrong, right)
    return text


def _submission_links(items, articles, under_review):
    """{sheet ID: {url, title, authors, status}} for submissions the site
    already shows publicly: published ones (matched on DOI to their article
    page) and those on the home page's Under Review list. Declined,
    withdrawn and not-yet-listed submissions get no entry, so the chart
    never reveals more about them than their status and month.
    """
    by_doi = {(a.get("doi") or "").lower(): a for a in articles if a.get("doi")}
    listed = {str(r.get("id")): r for r in under_review or []}
    links = {}
    for item in items or []:
        art = by_doi.get(item.get("publishedDoi") or "")
        if item["status"] == "published" and art:
            links[item["id"]] = {
                "url": BASE + "articles/%s/" % art["urlPath"],
                "title": art.get("title") or "",
                "authors": [au.get("name", "") for au in art.get("authors") or []],
                "detail": _published_label(art.get("datePublished")),
                "cta": "Read article"}
        elif item["status"] == "underReview" and item["id"] in listed:
            r = listed[item["id"]]
            links[item["id"]] = {
                "url": BASE + "#under-review-%s" % item["id"],
                "title": r.get("title") or "",
                "authors": [au.get("name", "") for au in r.get("authors") or []],
                "detail": r.get("status") or "",
                "cta": "View submission"}
    return links


def _published_label(iso):
    try:
        d = datetime.date.fromisoformat((iso or "")[:10])
    except ValueError:
        return "Published"
    return "Published %d %s" % (d.day, d.strftime("%B %Y"))


def _short_authors(names):
    names = [n for n in names if n]
    if len(names) > 3:
        return "%s et al." % names[0]
    return ", ".join(names)


def submissions_stacked_chart(monthly_by_status, monthly, plot_h=190,
                              items=None, links=None, stages=None):
    """Stacked column chart of new submissions per month: one column per
    month since launch (empty months stay as gaps), every submission one
    block coloured by its current status (the same colours the status bar
    uses). Plain HTML/CSS with a hover/focus tooltip per status block
    ("Under review: 2 - March 2026") - like status_stacked_bar(), not a
    native SVG <title>, which is unreliable across browsers and absent on
    touch. Falls back to a single neutral colour when only month totals are
    known (data written before per-status counts were collected).

    With per-submission `items`, every submission is its own block, and
    the ones in `links` (see _submission_links) become links to their
    article or Under Review entry, with a title card on hover/focus.
    """
    links = links or {}
    stages = stages or {}
    by_month = {}
    for item in items or []:
        item = dict(item, cls=_chart_class(item, stages))
        by_month.setdefault(item["month"], []).append(item)
    if items:
        data = {ym: {} for ym in (monthly_by_status or monthly or {})}
        for ym, its in by_month.items():
            for item in its:
                counts = data.setdefault(ym, {})
                counts[item["cls"]] = counts.get(item["cls"], 0) + 1
    elif monthly_by_status:
        data = {ym: {k: v for k, v in counts.items() if v}
                for ym, counts in monthly_by_status.items()}
    else:
        data = {ym: ({"submissions": n} if n else {})
                for ym, n in (monthly or {}).items()}
    months = sorted(data)
    if len(months) < 2:
        return ""
    totals = {ym: sum(data[ym].values()) for ym in months}
    peak = max([*totals.values(), 1])
    unit = min(plot_h / peak, 56.0)
    plot_px = unit * peak
    sparse_labels = len(months) > 18

    def month_name(ym):
        return datetime.date(int(ym[:4]), int(ym[5:7]), 1).strftime("%B %Y")

    cols = []
    for idx, ym in enumerate(months):
        full = month_name(ym)
        segs = []
        for key, css, label in STACK_STATUSES:
            n = data[ym].get(key, 0)
            if not n:
                continue
            singles = [i for i in by_month.get(ym, []) if i["cls"] == key]
            if len(singles) == n:
                segs.extend(_submission_block(i, css, label, full, unit,
                                              links.get(i["id"]))
                            for i in singles)
                continue
            segs.append(
                '<span class="stack-seg %s" style="height:%.2fpx;--u:%.2fpx" tabindex="0">'
                '<span class="stack-tooltip">%s: %d &middot; %s</span></span>'
                % (css, n * unit, unit, label, n, full))
        if not segs:
            segs.append(
                '<span class="stack-empty" tabindex="0">'
                '<span class="stack-tooltip">No submissions &middot; %s</span></span>'
                % full)
        mon = full[:3]
        show_label = not sparse_labels or ym[5:] in ("01", "04", "07", "10")
        label = ""
        if show_label:
            label = mon + ('<br>' + ym[:4] if ym[5:] == "01" or idx == 0 else "")
        edge = " stack-col-first" if idx == 0 else (
            " stack-col-last" if idx == len(months) - 1 else "")
        cols.append('<div class="stack-col%s"><div class="stack-bar">%s</div>'
                    '<span class="stack-x">%s</span></div>'
                    % (edge, "".join(segs), label))

    ticks = sorted({0, peak} | ({*range(1, peak)} if peak <= 6 else set()))
    yaxis = "".join(
        '<span class="stack-y" style="bottom:%.2fpx">%d</span>' % (t * unit, t)
        for t in ticks)
    grid = "".join(
        '<span class="stack-grid" style="bottom:%.2fpx"></span>' % (t * unit)
        for t in ticks if t)
    present = {k for ym in months for k in data[ym]}
    legend = "".join(
        '<span class="stack-legend-item"><i class="%s"></i>%s</span>'
        % (css, label) for key, css, label in STACK_STATUSES if key in present)
    return ('<div class="stack-chart" role="img" '
            'aria-label="New submissions per month, coloured by status">'
            '<div class="stack-legend">%s</div>'
            '<div class="stack-plot" style="height:%.2fpx">'
            '<div class="stack-yaxis">%s</div>%s'
            '<div class="stack-cols">%s</div></div></div>'
            % (legend, plot_px, yaxis, grid, "".join(cols)))


def _submission_block(item, css, label, month, unit, link):
    """One submission's block in submissions_stacked_chart(): a link with a
    title card if the submission is public, else a plain status tooltip."""
    esc = html.escape
    style = 'style="height:%.2fpx;--u:%.2fpx"' % (unit, unit)
    if not link:
        return ('<span class="stack-seg %s" %s tabindex="0">'
                '<span class="stack-tooltip">%s &middot; %s</span></span>'
                % (css, style, label, month))
    authors = _short_authors(link["authors"])
    # The card is framed in the block's own colour (--c, see style.css).
    card = ('<span class="stack-tooltip stack-card">'
            '<span class="stack-card-status">%s</span>'
            '<span class="stack-card-title">%s</span>%s</span>'
            % (esc(link["detail"] or label), esc(link["title"]),
               '<span class="stack-card-authors">%s</span>' % esc(authors)
               if authors else ""))
    return ('<a class="stack-seg stack-link %s" %s href="%s" aria-label="%s: %s">%s</a>'
            % (css, style, esc(link["url"]), label, esc(link["title"]), card))


def status_stacked_bar(counts):
    """A single horizontal bar split into published/under-review/declined
    segments, proportional to their share of all submissions. Plain HTML
    (not SVG) with a hover/focus-revealed tooltip per segment, mirroring
    the in-text citation tooltip - a native SVG <title> looked right in
    testing (the text content is correct) but is unreliable in practice:
    support for hovering an SVG shape to trigger its title varies by
    browser, with no touch equivalent at all, so it silently never showed
    for some visitors.
    """
    order = [("published", "status-published", "Published"),
             ("underReview", "status-underreview", "Under review"),
             ("declined", "status-declined", "Declined"),
             ("withdrawn", "status-withdrawn", "Withdrawn")]
    total = sum(counts.get(k, 0) for k, _, _ in order) or 1
    segs = []
    for key, css, label in order:
        value = counts.get(key, 0)
        if not value:
            continue
        pct = 100 * value / total
        segs.append(
            '<span class="status-segment %s" style="width:%.3f%%" tabindex="0">'
            '<span class="status-tooltip">%s: %d (%.0f%%)</span></span>'
            % (css, pct, label, value, pct))
    return ('<span class="status-bar" role="img" '
            'aria-label="Submission status breakdown">%s</span>'
            % "".join(segs))


TEAM_IMG_EXTS = (".jpg", ".jpeg", ".png", ".webp")


def team_with_photos(team):
    """Attach photo URLs (assets/team/<slug>.*) and initials to members."""
    team_dir = os.path.join(ROOT, "assets", "team")
    for section in team.get("sections", []):
        for member in section["members"]:
            slug = member["slug"]
            member["photo"] = ""
            for ext in TEAM_IMG_EXTS:
                if os.path.exists(os.path.join(team_dir, slug + ext)):
                    member["photo"] = BASE + "assets/team/" + slug + ext
                    break
            parts = [p for p in member["name"].split() if p]
            member["initials"] = (parts[0][0] + parts[-1][0]).upper() \
                if len(parts) > 1 else (parts[0][:2].upper() if parts else "?")
            # Deterministic accent tone for the placeholder circle.
            member["hue"] = sum(ord(c) for c in slug) % 5
    return team


def fix_typography(text):
    """Turn *paired* TeX/BibTeX-style quotes that leak in from Crossref
    titles into real typographic quotes: ``...'' -> “...”, `...' -> ‘...’.

    Only matched open/close pairs are converted, so overloaded characters
    are left alone in their non-quote uses: a lone `` '' `` (inch marks,
    prime/derivative notation like Y'') and a lone backtick (code or
    package names like `lme4`) never trigger, and ordinary apostrophes /
    possessives ("world's") are untouched because the single-quote rule
    requires a literal backtick to anchor it. Quotes must sit at word
    boundaries, so the closing backtick of `lme4` can't pair with a later
    possessive. Applied to plain-text fields (titles, subtitles) only."""
    if not text:
        return text
    text = re.sub(r"(?<![\w`])``([^`]+?)''(?![\w'])", r"“\1”", text)
    text = re.sub(r"(?<![\w`])`(?=\w)([^`']+?)'(?![\w'])", r"‘\1’", text)
    return text


def excerpt(fragment, length=220):
    """Plain-text preview of an HTML fragment."""
    text = re.sub(r"<[^>]+>", " ", fragment or "")
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:length].rsplit(" ", 1)[0] + "…" if len(text) > length else text


def slugify(text):
    """Lowercase URL slug for a heading anchor, matching sectionize_guide."""
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def sectionize_guide(page_html):
    """Wrap each top-level <h2> and the content up to the next one in a
    collapsible <details>, and build a matching table of contents - used
    for the long Submissions/guidelines page only, so its many sections can
    be hidden/expanded individually instead of one long wall of text.
    """
    soup = BeautifulSoup(page_html, "html.parser")
    headings = soup.find_all("h2")
    if not headings:
        return page_html, []

    toc = []
    seen_ids = set()
    for i, h2 in enumerate(headings):
        text = h2.get_text(" ", strip=True)
        slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "section-%d" % i
        unique, n = slug, 2
        while unique in seen_ids:
            unique = "%s-%d" % (slug, n)
            n += 1
        seen_ids.add(unique)
        h2["id"] = unique
        toc.append((unique, text))

        details = soup.new_tag("details", **{"class": "guide-section", "open": ""})
        summary = soup.new_tag("summary")
        body = soup.new_tag("div", **{"class": "guide-section-body"})
        h2.insert_before(details)
        summary.append(h2.extract())
        details.append(summary)
        details.append(body)

        next_h2 = headings[i + 1] if i + 1 < len(headings) else None
        node = details.next_sibling
        while node is not None and node is not next_h2:
            following = node.next_sibling
            body.append(node.extract())
            node = following

    return str(soup), toc


def build_nav(nav_items, pages):
    """Recreate the OJS two-level nav as [{label, url, children:[...]}].

    OJS flattens dropdowns in our scrape (parent followed by its children),
    so rebuild groups from the known structure: a nav item whose path is a
    mirrored page or an index route becomes a link; the OJS nav order kept.
    """
    page_slugs = {p["slug"] for p in pages}

    def url_for(path):
        if path in ("home", "index"):
            return BASE
        if path in ("issues", "issue/archive", "issue/current"):
            return BASE + "issues/"
        if path == "network":  # synthetic page, not scraped from OJS
            return BASE + "network/"
        if path in page_slugs:
            return BASE + path + "/"
        return None

    # Group children under "About" and "Issues" the way the OJS menu does.
    groups = {
        "about": {"label": "About", "children": [
            "about", "about/editorialTeam", "mentorshipprogram",
            "constitution", "network",
        ]},
    }
    used = set()
    for g in groups.values():
        used.update(g["children"])

    # OJS's own nav labels, overridden for the mirror only - the URL/slug
    # stays whatever OJS uses (editorialTeam/) so links keep working.
    label_overrides = {"about/editorialTeam": "Who we are", "network": "Our Network"}

    nav = []
    about_children = []
    for path in groups["about"]["children"]:
        u = url_for(path)
        label = label_overrides.get(path) or next(
            (i["label"] for i in nav_items if i["path"] == path), None)
        if u and label:
            about_children.append({"label": label, "url": u})
    if about_children:
        nav.append({"label": "About", "url": about_children[0]["url"],
                    "children": about_children})
    nav.append({"label": "Articles", "url": BASE + "articles/", "children": []})
    nav.append({"label": "Announcements", "url": BASE + "announcements/",
                "children": []})
    seen = {"issues", "issue/current", "issue/archive", "home", "index",
            "announcement"} | used
    for item in nav_items:
        if item["path"] in seen:
            continue
        seen.add(item["path"])
        u = url_for(item["path"])
        if u:
            nav.append({"label": item["label"], "url": u, "children": []})
    return nav


if __name__ == "__main__":
    main()
