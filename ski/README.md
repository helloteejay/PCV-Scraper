# IceCoast

Daily at approximately **10 AM America/New_York**, send tomorrow's Indy ski briefing to the existing PCV Telegram chat. GitHub Actions schedules can run late. UTC triggers with a DST gate target 10:07 AM Eastern, with 11:07 AM and 12:07 PM catch-up checks. A cached delivery date prevents repeat daily messages after successful delivery. GitHub may delay or omit scheduled runs; this is not an exact-time delivery guarantee.

## Sources and limits

The official Indy directory snapshot is the membership reference. `resorts.json` contains the geographically relevant alpine candidates around Manhattan plus fringe candidates checked by actual road routing. Winter4Kids is excluded because it is a youth-only program, not general public skiing. Allied Belleayre, Gore, and Whiteface are explicitly labeled. The candidate list includes fringe mountains in New England, upstate New York, and Pennsylvania; road duration determines eligibility.

Candidates are sorted by calculated one-way road duration and filtered to ≤4.5 hours. OSRM estimates do **not** include traffic, departure-time forecasts, or road-weather delays. Origin defaults to an Upper East Side neighborhood centroid, not the exact home address; set `SKI_ORIGIN` as a repository secret containing `latitude,longitude` for door-to-door estimates. No address or phone number is committed.

OnTheSnow supplies a separately labeled operating-status fallback and projected opening dates, with its own update label and source link. Fresh secondary reports are parsed across the full terrain section, including both "Runs Open" and "Trails Open" layouts. Positive operating trail and lift counts establish current skiing even when an official site blocks automated access. Old season-opening projections elsewhere on a page cannot override current operating counts. Explicit known tomorrow closures and weekday restrictions are excluded. Future operation is expected from the current report, not guaranteed; the message labels current terrain separately from tomorrow's forecast. Unavailable official excerpts are omitted from Telegram. Zero trails/lifts, closed status, missing data, and reports over one day old remain excluded. If nothing qualifies, the daily job stays quiet. Routing/source failures are logged.


## Run

Install `ski/requirements.txt` and Playwright Chromium, then run `python ski/report.py` for a preview. `python ski/report.py --send` uses `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`. Preview is saved to `ski/output/latest.txt`. Tests: `python -m unittest discover -s tests -p test_ski.py`.

The separate `icecoast.yml` workflow uses the same Telegram secrets as PCV; no changes to the real-estate watcher. Manual runs default to preview, with an explicit send-message checkbox. Scheduled runs send every day. Reports are retained as Actions artifacts for seven days.

The same 4-hour-30-minute OSRM cutoff applies to every resort, with no favorite exceptions.
