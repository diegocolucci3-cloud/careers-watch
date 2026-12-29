# careers-watch

Check of Dutch ticketing (`python watch.py`) and tech (`python watch.py tech`) careers pages. Both run on GitHub Actions on Sunday, Tuesday and Thursday evenings, ready for the Monday, Wednesday and Friday check (mornings until 29 Dec 2026) and write `data/new.json` (only what changed) and `data/current.json` (all current postings). Public job postings only.

## What new.json holds (since 2 Dec 2026)

- `new`, `closed`, `errors`, `counts`, `baseline_sources` as before.
- Each new posting has `details` (see `details.py`): location, `abroad`, work mode, `dutch` (required / nice-to-have / mentioned - check / Dutch-language posting / not mentioned) with the sentence it came from, years-of-experience snippets, SQL / API / Python mentions, seniority words from the title, `page_says_filled`, and a text excerpt of up to 5,000 characters (opening lines, duties, requirements; perks and about-us sections left out). Text comes from the feed where it has one, otherwise from the posting page (JobPosting JSON-LD or the page text), up to 30 pages a run.
- `baseline_items`: the postings of sources read for the first time (or whose reader changed), with the same details, so the task never needs current.json.
- `warnings`: a reader that found no job links and fell back to a page-change alert, or a source that returned nothing for 3+ runs in a row. Feed readers (Greenhouse, Ashby, Lever, Workable, Personio) count as healthy when the feed has jobs elsewhere but none in NL (`feed_total` in current.json), so no warning for those (since 7 Dec 2026).
- `details_coverage`: how many postings got text.

## Reading more than one run

`new.json` is overwritten by every run. `python pending.py ticketing|tech <run_at>` merges every run after that time from the git history (needs a full clone), so a late or extra run is never missed.

## Which companies are watched

The list lives in the "Watched companies" tab of the Job Search Pipeline Google Sheet, published as CSV (URL in `sheet_sources.py`). Each run reads it:

- Add a row (Company, Watch = Ticketing or Tech, Source URL) and the next run reads that company. Its first run records a baseline: current openings appear in `baseline_sources`, not as new.
- The reader is picked from the Source URL: Greenhouse, Ashby, Recruitee, Homerun, Lever, Workable and Personio feeds (worldwide boards limited to NL and remote Europe), HiBob job-list text, or for any other site the job links on the page, falling back to a page-change alert.
- Companies with a custom reader in `watch.py` / `tech_sources.py` keep it; changing their URL in the tab has no effect.
- Delete a row to stop watching a company.
- If the tab can't be read, the built-in list is used and `errors` in `new.json` says so.

`test-tab.yml` dry-runs both watches after a change to the reader and saves only `data/test-run.json`. Start it by hand with `all_postings` ticked to save the details of every open posting to `data/test-details.json`.
