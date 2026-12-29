#!/usr/bin/env python3
"""Careers watch for Dutch ticketing companies (and, with `python watch.py tech`, tech companies).

Which companies are read is set by the "Watched companies" tab of the Job Search Pipeline sheet
(see sheet_sources.py); the readers below are the custom ones for companies already set up.

Reads every source, compares with the previous run (data/current.json) and writes:
  data/current.json  - every posting currently listed, per source
  data/new.json      - only what changed since the last run (new / closed / errors)
  New postings carry "details" (location, Dutch, years, SQL/API mentions, text excerpt; see details.py).
The Claude task reads data/new.json and judges fit. No job filtering happens here,
except Fever, which is limited to Dutch and remote-Europe locations (it has ~560 jobs worldwide).
"""
import datetime
import hashlib
import json
import os
import pathlib
import re
import urllib.request
import xml.etree.ElementTree as ET
from urllib.parse import urljoin, urlparse

DATA = pathlib.Path(__file__).parent / "data"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"

PAGE_TEXT = 6000        # characters of page text kept for page-change sources

NL_PLACES = [
    "netherlands", "nederland", "amsterdam", "rotterdam", "the hague", "den haag", "utrecht",
    "haarlem", "leiden", "delft", "almere", "amersfoort", "hilversum", "zoetermeer", "dordrecht",
    "hoofddorp", "schiphol", "amstelveen", "eindhoven", "breda", "groningen", "tilburg", "arnhem",
    "nijmegen", "den bosch", "zwolle", "enschede", "maastricht",
]
REMOTE_EU = re.compile(r"remote.*(europe|emea|\beu\b|netherlands)|(europe|emea).*remote", re.I)
NL_CODE = re.compile(r"(^|[\s,/(|;-])NLD?($|[\s,/)|;-])")   # country code as an office, e.g. Personio office "NL"


# ---------- helpers ----------
def http_get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


class FeedItems(dict):
    """Postings kept by a feed reader, plus how many jobs the feed held before the location filter.
    A feed with jobs elsewhere but none in NL is working, not broken (health check in run())."""
    def __init__(self, *a, feed_total=0, **k):
        super().__init__(*a, **k)
        self.feed_total = feed_total


def item(id_, title, url, location="", text=""):
    it = {"id": str(id_), "title": " ".join(str(title).split()), "url": url,
          "location": " ".join(str(location or "").split())}
    if text:
        it["text"] = text            # description from the feed; stripped before saving current.json
    return it


ID_LIKE = re.compile(r"(?i)^(r_?\d+|\d+|[0-9a-f-]{20,}|overview|apply|details?|en(-[a-z]{2})?)$")


def slug_title(href):
    """Readable title from a job URL when the link has no text (e.g. /jobs/senior-product-specialist/R31217)."""
    segs = [x for x in urlparse(href).path.split("/") if x and not ID_LIKE.match(x)]
    slug = segs[-1] if segs else href.rsplit("/", 1)[-1]
    slug = re.sub(r"[-_]\d{4,}$", "", slug)
    return slug.replace("-", " ").replace("_", " ").strip().capitalize()


# card labels and bare URL words that are not a job title (e.g. Catawiki "Spotlight", Holie's "Job")
LABEL = re.compile(r"(?i)^(jobs?|vacanc(y|ies)|vacatures?|careers?|positions?|openings?|spotlight|featured|new|nieuw)$")


def is_label(t):
    return bool(LABEL.match((t or "").strip()))


def bad_title(t):
    return not t or t.startswith(("/", "http")) or bool(ID_LIKE.match(t))


# ---------- source readers ----------
def recruitee_api(sub):
    data = json.loads(http_get(f"https://{sub}.recruitee.com/api/offers/"))
    out = {}
    for o in data.get("offers", []):
        loc = o.get("location") or ", ".join(x for x in [o.get("city"), o.get("country")] if x)
        if o.get("remote"):
            loc = f"{loc} (remote possible)".strip()
        text = (o.get("description") or "") + "\n" + (o.get("requirements") or "")
        it = item(o.get("id") or o.get("slug"), o.get("title"), o.get("careers_url"), loc, text)
        out[it["id"]] = it
    return out


def greenhouse_fever():
    data = json.loads(http_get("https://boards-api.greenhouse.io/v1/boards/feverup/jobs?content=true"))
    out = {}
    for j in data.get("jobs", []):
        loc = (j.get("location") or {}).get("name", "")
        low = loc.lower()
        if any(p in low for p in NL_PLACES) or REMOTE_EU.search(loc):
            it = item(j["id"], j.get("title"), j.get("absolute_url"), loc, j.get("content") or "")
            out[it["id"]] = it
    return out


def homerun_sitemap(base):
    xml = http_get(base.rstrip("/") + "/sitemap.xml")
    root = ET.fromstring(xml)
    out = {}
    for loc in root.iter():
        if not loc.tag.endswith("loc") or not loc.text:
            continue
        parts = [p for p in urlparse(loc.text.strip()).path.split("/") if p]
        if not parts:
            continue
        slug = parts[0]
        out[slug] = item(slug, slug.replace("-", " ").title(), f"{base.rstrip('/')}/{slug}")
    return out


def page_links(page, url, href_pattern, exclude=None):
    """Render the page in a real browser and collect job links matching href_pattern."""
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    try:
        page.wait_for_load_state("networkidle", timeout=20000)
    except Exception:
        pass
    page.wait_for_timeout(4000)  # let JS-built lists finish
    links = page.eval_on_selector_all(
        "a[href]", "els => els.map(e => [e.href, e.innerText])")
    pat, exc = re.compile(href_pattern), re.compile(exclude) if exclude else None
    out = {}
    for href, text in links:
        href = urljoin(url, href).split("#")[0].split("?")[0].rstrip("/")
        if not pat.search(href) or (exc and exc.search(href)):
            continue
        lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
        title = lines[0] if lines and not bad_title(lines[0]) else slug_title(href)
        prev = out.get(href)
        if prev and len(prev["title"]) >= len(title):
            continue
        out[href] = item(href, title, href, " | ".join(lines[1:4]))
    return out


def page_text_hash(page, url):
    """For pages with no postings: report a change if the visible text changes."""
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    try:
        page.wait_for_load_state("networkidle", timeout=20000)
    except Exception:
        pass
    page.wait_for_timeout(2000)
    body = page.inner_text("body")
    h = hashlib.sha256(" ".join(body.split()).encode()).hexdigest()[:12]
    it = item(f"page-{h}", "Careers page changed - read snippet (added = new lines), no need to open the page", url)
    # keep the page text, so the change can be judged without opening the page again
    it["snippet"] = "\n".join(" ".join(l.split()) for l in body.splitlines() if l.strip())[:PAGE_TEXT]
    return {it["id"]: it}


def page_change(old, it):
    """Lines added to / removed from a page-change source since the last run (needs a stored text)."""
    before = next((v["snippet"] for v in old.values() if v.get("snippet")), None)
    if before is None or not it.get("snippet"):
        return {}
    a, b = before.splitlines(), it["snippet"].splitlines()
    return {"added": [l for l in b if l not in a], "removed": [l for l in a if l not in b]}


# ---------- source list ----------
def browser_sources():
    return {
        "Celebratix": lambda p: page_text_hash(p, "https://www.celebratix.io/en/careers"),
        "WeTicket": lambda p: page_text_hash(p, "https://www.weticket.com/jobs"),
        "Bleep": lambda p: page_text_hash(p, "https://www.justbleep.it/jobs"),
        "Fastlane": lambda p: page_links(p, "https://www.fastlane.events/vacatures", r"/vacatures/[^/]+$"),
        "Eventim": lambda p: page_links(p, "https://careers.eventim.nl/openings?jobs-705be1b5%5Btab%5D=NL", r"/o/[^/]+$"),
        "Tixly": lambda p: tixly(p),
    }


def tixly(page):
    url = "https://tixly.careers.hibob.com/jobs"
    found = page_links(page, url, r"hibob\.com/jobs/[^/]+", exclude=r"/jobs$")
    if not found:
        # HiBob job cards are not links: watch the rendered job-list text instead
        text = " ".join(page.inner_text("body").split())
        m = re.search(r"Total:\s*(\d+)", text)
        if not m:
            raise RuntimeError("job list not found on rendered page")
        snippet = text[m.start():m.start() + 1500]
        h = hashlib.sha256(snippet.encode()).hexdigest()[:12]
        it = item(f"list-{h}", f"Job list changed ({m.group(0)} openings) - read snippet", url)
        it["snippet"] = snippet
        return {it["id"]: it}
    return found


API_SOURCES = {
    "Weeztix": lambda: recruitee_api("weeztix"),
    "CM.com": lambda: recruitee_api("cmcom"),
    "Fever": greenhouse_fever,
    "Stager": lambda: homerun_sitemap("https://stager.homerun.co"),
}


# ---------- title pre-filter (tech set only: big employers post dozens of irrelevant roles) ----------
KEEP = re.compile(r"operation|\bops\b|implementation|integration|onboarding|delivery|partner|"
                  r"product|technical account|\btam\b|solution|customer success|marketplace|"
                  r"trust|safety|excellence|analyst|enablement|program|project|journey|"
                  r"improvement|transformation|\bplatforms?\b|\bfraud\b|ticketing|automation|workflow|"   # 29 Dec 2026
                  r"\b(release|change|incident) manage(r|ment)\b|\b(technical|business|functional) consultant|"
                  r"\bprocess(es)?\b|\b(technical|tech|product|partner) (customer )?support", re.I)
# "engineering" alone is often just the department (Program Manager, ... Engineering); manager/lead roles still go
# "stage" is the Dutch word for internship, not early-stage / late-stage / backstage
# "intern" must be a whole word: as a fragment it also dropped "International ..." and "Internal ..." roles
DROP = re.compile(r"engineer(?!ing)|engineering (manager|lead|director)|developer|\bintern(s|ships?)?\b|(?<!early[- ])(?<!late[- ])(?<!multi[- ])(?<!back)stage\b|stagiair|werkstudent|working student|"
                  r"designer|scientist|recruit|counsel|legal|accountant|account executive", re.I)


ALWAYS = re.compile(r"(implementation|integration|solutions?|onboarding|partner) (engineer|consultant|specialist|manager)", re.I)


def keep_title(t):
    if ALWAYS.search(t or "") or is_label(t):   # no real title found: keep it, details.py reads it from the page
        return True
    return bool(KEEP.search(t or "")) and not DROP.search(t or "")


# ---------- main ----------
def main(watch_set="ticketing"):
    global API_SOURCES, browser_sources, DATA
    prefilter = False
    if watch_set == "tech":
        import tech_sources
        API_SOURCES, browser_sources = tech_sources.API_SOURCES, tech_sources.browser_sources
        DATA, prefilter = DATA / "tech", True
    DATA.mkdir(parents=True, exist_ok=True)
    cur_path = DATA / "current.json"
    prev = json.loads(cur_path.read_text()) if cur_path.exists() else {}
    results, errors = {}, {}

    # company list comes from the "Watched companies" tab; built-in list if the tab can't be read
    import sheet_sources
    api_sources, browsers, tab_errors = sheet_sources.apply_tab(watch_set, API_SOURCES, browser_sources())
    errors.update(tab_errors)
    API_SOURCES, browser_sources = api_sources, (lambda: browsers)

    for name, fn in API_SOURCES.items():
        try:
            results[name] = fn()
        except Exception as e:
            errors[name] = f"{type(e).__name__}: {e}"[:300]

    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(user_agent=UA, locale="en-GB")
            for name, fn in browser_sources().items():
                for attempt in (1, 2):       # a slow page often loads the second time (Rituals)
                    page = ctx.new_page()
                    try:
                        results[name] = fn(page)
                        errors.pop(name, None)
                        break
                    except Exception as e:
                        errors[name] = f"{type(e).__name__}: {e}"[:300]
                    finally:
                        page.close()
            browser.close()
    except Exception as e:
        for name in browser_sources():
            errors.setdefault(name, f"browser failed: {e}"[:300])

    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    current, new, closed, baseline, warnings = {}, [], [], [], {}
    for name in list(API_SOURCES) + list(browser_sources()):
        old = prev.get(name, {}).get("items", {})
        if name not in results:          # failed: keep last known list, report nothing as closed
            if name in prev:
                current[name] = prev[name]
            continue
        items = results[name]
        raw_count = len(items)
        if prefilter and os.environ.get("TECH_DEBUG"):   # test runs: keep the unfiltered list for tuning
            (DATA / "debug").mkdir(exist_ok=True)
            (DATA / "debug" / f"raw_{name}.json").write_text(json.dumps(items, indent=1, ensure_ascii=False))
        if prefilter:
            kept = {k: v for k, v in items.items() if k.startswith(("page-", "list-")) or keep_title(v["title"])}
            if raw_count and not kept:   # everything filtered out: save titles so the reader can be checked
                (DATA / "debug").mkdir(exist_ok=True)
                (DATA / "debug" / f"filtered_{name}.json").write_text(
                    json.dumps(sorted(v["title"] for v in items.values()), indent=1, ensure_ascii=False))
            items = kept
        # health check: a reader that keeps returning nothing is probably broken
        page_only = all(k.startswith(("page-", "list-")) for k in items) and bool(items)
        feed_total = getattr(results[name], "feed_total", 0)   # jobs in the feed before the NL filter
        healthy = (raw_count and not page_only) or feed_total > 0
        zero_runs = 0 if healthy else prev.get(name, {}).get("zero_runs", 0) + 1
        is_alert_source = name in prev and all(k.startswith(("page-", "list-")) for k in old) and bool(old) and page_only
        if any(v.get("fallback") for v in items.values()):
            warnings[name] = "job links not found on the page; fell back to a page-change alert - reader needs fixing"
        elif zero_runs >= 3 and not is_alert_source:
            warnings[name] = (f"no postings read for {zero_runs} runs in a row"
                              + (" (page-change alert only)" if page_only else "") + " - reader may be broken")
        current[name] = {"items": {k: {f: x for f, x in v.items() if f != "text"} for k, v in items.items()},
                         "checked_at": now, "raw_count": raw_count, "zero_runs": zero_runs,
                         **({"feed_total": feed_total} if feed_total else {})}
        old_kind = {k.startswith(("page-", "list-")) for k in old}
        new_kind = {k.startswith(("page-", "list-")) for k in items}
        reader_changed = bool(old) and bool(items) and old_kind != new_kind
        if name not in prev or reader_changed:
            baseline.append(name)        # first read (or reader changed): record, don't flood "new"
            continue
        new += [dict(v, company=name, **(page_change(old, v) if k.startswith("page-") else {}))
                for k, v in items.items() if k not in old]
        closed += [dict({f: x for f, x in v.items() if f != "text"}, company=name) for k, v in old.items() if k not in items]

    baseline_items = [dict(v, company=name) for name in baseline for v in results[name].values()
                      if not prefilter or v["id"].startswith(("page-", "list-")) or keep_title(v["title"])]
    with_text = without_text = 0
    try:
        import details
        with_text, without_text = details.enrich(new + baseline_items, _browser_ctx)
    except Exception as e:
        errors["details"] = f"posting details not added: {type(e).__name__}: {e}"[:300]
        for it in new + baseline_items:
            it.pop("text", None)

    if prefilter:      # titles read from the posting page have not been through the title filter yet
        new = [it for it in new if it["id"].startswith(("page-", "list-")) or keep_title(it["title"])]
        baseline_items = [it for it in baseline_items if it["id"].startswith(("page-", "list-")) or keep_title(it["title"])]

    cur_path.write_text(json.dumps(current, indent=1, ensure_ascii=False, sort_keys=True))
    (DATA / "new.json").write_text(json.dumps({
        "run_at": now,
        "new": new,
        "closed": closed,
        "errors": errors,
        "warnings": warnings,
        "baseline_sources": baseline,
        "baseline_items": baseline_items,
        "details_coverage": {"with_text": with_text, "without_text": without_text},
        "counts": {k: len(v.get("items", {})) for k, v in current.items()},
    }, indent=1, ensure_ascii=False))
    print(f"new={len(new)} closed={len(closed)} errors={list(errors)} warnings={list(warnings)} "
          f"baseline={baseline} details={with_text}/{with_text + without_text}")


class _browser_ctx:
    """Context manager: a fresh Chromium context for opening posting pages."""
    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch()
        return self._browser.new_context(user_agent=UA, locale="en-GB")

    def __exit__(self, *a):
        try:
            self._browser.close()
        finally:
            self._pw.stop()


if __name__ == "__main__":
    import sys
    main(sys.argv[1] if len(sys.argv) > 1 else "ticketing")
