# IceCoast

Daily at approximately **10 AM America/New_York**, send tomorrow's Indy ski briefing to the existing PCV Telegram chat. GitHub Actions schedules can run late. Two UTC triggers with a DST gate prevent a second scheduled report.

## Sources and limits

The official Indy directory snapshot is the membership reference. `resorts.json` contains the geographically relevant alpine candidates around Manhattan plus fringe candidates checked by actual road routing. Winter4Kids is excluded because it is a youth-only program, not general public skiing. Allied Belleayre, Gore, and Whiteface are explicitly labeled. The candidate list includes fringe mountains in New England, upstate New York, and Pennsylvania; road duration determines eligibility.

Candidates are sorted by calculated one-way road duration and filtered to ≤4.5 hours. OSRM estimates do **not** include traffic, departure-time forecasts, or road-weather delays. Origin defaults to an Upper East Side neighborhood centroid, not the exact home address; set `SKI_ORIGIN` as a repository secret containing `latitude,longitude` for door-to-door estimates. No address or phone number is committed.

OnTheSnow supplies a separately labeled operating-status fallback and projected opening dates, with its own update label and source link. Official resort excerpts are shown verbatim with links and explicitly unverified publication dates. They may contain old reports, and are not treated as tomorrow's confirmed operating status. Open-Meteo supplies a separate next-day forecast at the base coordinates. Failures are labeled, never converted into invented conditions. This first version does not automatically certify pass blackouts, reservations, or tomorrow's operation; it links the official rules for checking. Closed resorts are excluded. Inclusion requires an OnTheSnow update no older than one day, positive operating trail/lift counts, and an official daily/tomorrow schedule (or a weekend-only status for a weekend target). Stale official excerpts cannot establish a schedule. Unclear status is excluded conservatively, even if the resort may actually be operating. If no resort qualifies, no Telegram message is sent. Diagnostics remain in workflow logs.

## Run

Install `ski/requirements.txt` and Playwright Chromium, then run `python ski/report.py` for a preview. `python ski/report.py --send` uses `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`. Preview is saved to `ski/output/latest.txt`. Tests: `python -m unittest discover -s tests -p test_ski.py`.

The separate `icecoast.yml` workflow uses the same Telegram secrets as PCV; no changes to the real-estate watcher. Manual runs default to preview, with an explicit send-message checkbox. Scheduled runs send every day. Reports are retained as Actions artifacts for seven days.

The same 4-hour-30-minute OSRM cutoff applies to every resort, with no favorite exceptions.
