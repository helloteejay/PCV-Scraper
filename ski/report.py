"""Next-day Indy ski briefing. No model or paid API required."""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent
ET = ZoneInfo('America/New_York')
HEADERS = {'User-Agent': 'IceCoast personal ski briefing (official report reader)'}

def get(url, **kwargs):
    for attempt in range(3):
        response = requests.get(url, timeout=40, headers=HEADERS, **kwargs)
        if response.status_code not in (429, 500, 502, 503, 504) or attempt == 2:
            response.raise_for_status()
            return response
        time.sleep(2 ** attempt)

def straight_miles(a, b):
    lat1, lat2 = map(math.radians, (a[0], b[0]))
    dlat, dlon = lat2-lat1, math.radians(b[1]-a[1])
    return 3959*2*math.asin(min(1, math.sqrt(math.sin(dlat/2)**2+math.cos(lat1)*math.cos(lat2)*math.sin(dlon/2)**2)))

def route(resort, origin):
    coords = f'{origin[1]},{origin[0]};{resort["lon"]},{resort["lat"]}'
    data = get(f'https://router.project-osrm.org/route/v1/driving/{coords}', params={'overview':'false'}).json()
    if data.get('code') != 'Ok' or not data.get('routes'):
        raise ValueError('No driving route')
    trip = data['routes'][0]
    return trip['distance']/1609.344, trip['duration']/3600

def extract_report(html):
    soup = BeautifulSoup(html, 'html.parser')
    for tag in soup(['script','style','nav','header','footer']):
        tag.decompose()
    main = soup.find('main') or soup
    lines = [' '.join(x.split()) for x in main.get_text('\n').splitlines() if x.strip()]
    # Keep source excerpts, not guessed numeric facts. Include neighbors for label/value layouts.
    hits = set()
    pattern = re.compile(r'snow report|last updated|inside scoop|surface|base depth|trails open|open trails|lifts operating|open lifts|closed for|opening day|reopen|snowmaking|conditions outlook|conditions report', re.I)
    for i, line in enumerate(lines):
        if pattern.search(line):
            hits.update(range(max(0,i-1),min(len(lines),i+4)))
    excerpt = ' | '.join(lines[i] for i in sorted(hits))
    return (excerpt[:1100] if excerpt else 'No readable conditions summary found; check the official report.'), lines

def official_report(resort):
    html = get(resort['report']).text
    excerpt, lines = extract_report(html)
    # JS snow reports often have an empty static shell. Render when available.
    if not re.search(r'closed for|\d+\s*/\s*\d+|primary surface|base depth|inside scoop|opening day|reopen', excerpt, re.I):
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page()
                page.goto(resort['report'], wait_until='domcontentloaded', timeout=25000)
                page.wait_for_timeout(3000)
                excerpt, lines = extract_report(page.content())
                browser.close()
        except Exception:
            pass
    if not re.search(r'closed for|\d+\s*/\s*\d+|primary surface|base depth|inside scoop|opening day|reopen', excerpt, re.I):
        return 'Conditions could not be extracted reliably; check official link.'
    dates = re.findall(r'20\d{2}-\d{2}-\d{2}|\d{2}/\d{2}/\d{2}', excerpt)
    stale = []
    for value in dates:
        try:
            published = datetime.strptime(value, '%Y-%m-%d' if '-' in value else '%m/%d/%y').date()
            if (datetime.now(ET).date() - published).days > 2:
                stale.append(value)
        except ValueError:
            pass
    if stale:
        return 'STALE DATE(S) '+', '.join(stale)+' — do not assume current: '+excerpt
    return excerpt

def parse_secondary(text):
    """Read the report summary and terrain fields, excluding reviews/old season dates."""
    updated = re.search(r'Last Updated:\s*([^.]*)', text)
    body = text.split('closing dates.', 1)[-1]
    closed = re.match(r'\s*(Temporarily Closed|Closed|Weekends Only)\b', body, re.I)
    if closed and closed[1].lower() != 'weekends only':
        summary = body.split('Recent Snowfall', 1)[0].strip()[:250]
        return ('Updated '+updated[1]+': ' if updated else 'Date unknown: ')+summary
    # Open reports often have NO standalone "Open" status, and counts occur AFTER
    # Recent Snowfall. The old parser stopped before both fields and missed them.
    terrain = text.split('Lifts & terrain',1)[-1].split('Provide Feedback',1)[0]
    def count(labels):
        match = re.search(rf'(?:{labels})\s+(\d+)\s*(?:/|of)\s*(\d+)',terrain,re.I)
        return (int(match[1]),int(match[2])) if match else None
    trails=count('Runs Open|Trails Open|Open Trails')
    lifts=count('Lifts Open|Open Lifts|Lifts Operating')
    if trails is None or lifts is None:
        return 'Secondary operating status unavailable.'
    state = 'Open' if trails[0] > 0 and lifts[0] > 0 else 'Closed'
    if closed and closed[1].lower() == 'weekends only':
        state='Weekends Only'
    return (('Updated '+updated[1]+': ') if updated else 'Date unknown: ')+f'{state} · Trails Open {trails[0]}/{trails[1]} · Lifts Open {lifts[0]}/{lifts[1]}'

def secondary_report(resort):
    text = BeautifulSoup(get(resort['secondary']).text, 'html.parser').get_text(' ', strip=True)
    return parse_secondary(text)

def skiable_tomorrow(conditions, supplement, now):
    """Require fresh evidence of actual skiing, honor known tomorrow closures."""
    target = now.date()+timedelta(days=1)
    if re.search(r'Closed|status unavailable', supplement,re.I):
        return False
    stamp=re.search(r'Updated ([A-Za-z]{3}) (\d{1,2})',supplement)
    if not stamp:
        return False
    try:
        published=datetime.strptime(f'{now.year} {stamp[1]} {stamp[2]}','%Y %b %d').date()
        if published > now.date():
            published=published.replace(year=published.year-1)
        if not 0 <= (now.date()-published).days <= 1:
            return False
    except ValueError:
        return False
    for label in ('Trails Open','Lifts Open'):
        match=re.search(rf'{label}\s+(\d+)\s*/\s*\d+',supplement,re.I)
        if not match or int(match[1]) <= 0:
            return False
    if 'Weekends Only' in supplement and target.weekday() < 5:
        return False
    # Only the current report can override fresh operating counts.
    if not re.search(r'STALE|unavailable|could not',conditions,re.I):
        weekday=target.strftime('%A')
        if re.search(rf'closed\s+(?:on\s+)?(?:tomorrow|{weekday})\b|tomorrow[^.|]{{0,35}}closed',conditions,re.I):
            return False
    return True


def forecast(resort, target):
    data = get('https://api.open-meteo.com/v1/forecast', params={
        'latitude':resort['lat'], 'longitude':resort['lon'],
        'daily':'temperature_2m_max,temperature_2m_min,snowfall_sum,rain_sum,wind_speed_10m_max',
        'temperature_unit':'fahrenheit','wind_speed_unit':'mph','precipitation_unit':'inch',
        'timezone':'America/New_York','forecast_days':3}).json()
    units = data.get('daily_units', {})
    data = data['daily']
    i = data['time'].index(target.isoformat())
    vals = [data[k][i] for k in ('temperature_2m_min','temperature_2m_max','snowfall_sum','rain_sum','wind_speed_10m_max')]
    if any(x is None for x in vals):
        raise ValueError('Incomplete forecast')
    low, high, snow, rain, wind = vals
    # Honor the response units rather than assuming snowfall follows rain units.
    snow_inches = snow/2.54 if units.get('snowfall_sum') == 'cm' else snow
    return f'{low:.0f}–{high:.0f}°F; snow {snow_inches:.1f}"; rain {rain:.2f}"; wind up to {wind:.0f} mph'

def chunks(text, limit=3900):
    buf = ''
    for block in text.split('\n\n'):
        if len(block) > limit:
            raise ValueError('Message block exceeds Telegram limit')
        if len(buf)+len(block)+2 > limit:
            yield buf
            buf = ''
        buf += ('\n\n' if buf else '') + block
    if buf:
        yield buf

def send(text):
    token, chat = os.environ.get('TELEGRAM_BOT_TOKEN'), os.environ.get('TELEGRAM_CHAT_ID')
    if not token or not chat:
        raise RuntimeError('Telegram secrets missing; no message sent')
    for chunk in chunks(text):
        # Never print the request URL or response; either may disclose credentials.
        try:
            result = requests.post(f'https://api.telegram.org/bot{token}/sendMessage',
                json={'chat_id':chat,'text':chunk,'disable_web_page_preview':True}, timeout=40)
            if result.status_code != 200 or not result.json().get('ok'):
                raise RuntimeError('Telegram rejected message')
        except requests.RequestException:
            raise RuntimeError('Telegram delivery failed') from None

def build(now, origin, max_hours, limit):
    target = now.date()+timedelta(days=1)
    resorts = json.loads((ROOT/'resorts.json').read_text())
    candidates, failures = [], []
    # Straight-line distance is only a prefilter; the actual cutoff uses road routing.
    def measure(r):
        try:
            miles, hours = route(r, origin)
            return dict(r, miles=miles, hours=hours), None
        except Exception:
            return None, r['name']
    nearby = [r for r in resorts if straight_miles(origin,(r['lat'],r['lon'])) <= 300]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for resort, failed in pool.map(measure, nearby):
            if failed:
                failures.append(failed)
            elif resort['hours'] <= max_hours:
                candidates.append(resort)
    candidates.sort(key=lambda r:r['hours'])
    blocks = [f'⛷ IceCoast • tomorrow {target:%a, %b %d, %Y}\nIndy • ≤{max_hours:g}h drive • checked {now:%b %d, %I:%M %p} ET',
        'Forecast: Open-Meteo at resort base. Operating terrain is from the latest report; tomorrow’s hours may change.']
    included = 0
    for r in candidates:
        try:
            conditions = official_report(r)
        except Exception:
            conditions = 'Official report unavailable.'
        try:
            supplement = secondary_report(r)
        except Exception:
            supplement = 'Secondary operating status unavailable.'
        if not skiable_tomorrow(conditions, supplement, now):
            print(f'Skipping {r["name"]}: skiing tomorrow not verified.', file=sys.stderr)
            continue
        included += 1
        try:
            weather = forecast(r, target)
        except Exception:
            weather = 'Forecast unavailable.'
        hours, minutes = divmod(round(r['hours']*60),60)
        access = 'Allied: 25% off window rate, up to 2 days' if r.get('allied') else 'Indy partner: check blackout/reservation rules'
        detail = '' if re.search(r'STALE|unavailable|could not', conditions, re.I) else f'\nMountain report: {conditions[:280]}'
        blocks.append(f'{r["name"]} • {round(r["miles"])} mi • {hours}h {minutes:02}m\n{access}\nTomorrow: {weather}\nLatest terrain: {supplement}{detail}\n{r["report"]}\n{r["secondary"]}')
        if included >= limit:
            break
    if not included:
        return ''
    blocks.append('Indy access / reservations: https://www.indyskipass.com/blackout-dates-reservations')
    return '\n\n'.join(blocks)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--send', action='store_true')
    parser.add_argument('--send-preview', action='store_true')
    parser.add_argument('--limit', type=int, default=10)
    args = parser.parse_args()
    now = datetime.now(ET)
    if args.send_preview:
        target = now.date()+timedelta(days=1)
        send(f'⛷ IceCoast • tomorrow {target:%a, %b %d, %Y}\nPreview • Indy • up to 4h 30m\n\nNo verified skiable options found in the latest check.\n\nDaily alerts stay quiet when no resort qualifies.')
        print('One-time Telegram preview sent.')
        return
    # Morning check plus two catch-ups, with local-time/DST gating.
    schedule = os.environ.get('SCHEDULE_CRON')
    if schedule:
        scheduled_hour = int(schedule.split()[1])
        local_hour = (scheduled_hour + int(now.utcoffset().total_seconds()/3600)) % 24
        if local_hour not in (10,11,12):
            print('Skipping alternate DST schedule.')
            return
    sent_file = ROOT/'state'/'sent-date.txt'
    if args.send and schedule and sent_file.exists() and sent_file.read_text().strip() == now.date().isoformat():
        print('Today’s report already delivered; skipping duplicate.')
        return
    # Neighborhood centroid; exact home location stays in a GitHub secret.
    origin = tuple(map(float,os.environ.get('SKI_ORIGIN','40.774,-73.960').split(',')))
    if len(origin)!=2 or not (-90<=origin[0]<=90 and -180<=origin[1]<=180):
        raise ValueError('SKI_ORIGIN must be latitude,longitude')
    report = build(now, origin, float(os.environ.get('SKI_MAX_HOURS','4.5')), args.limit)
    out = ROOT/'output'
    out.mkdir(exist_ok=True)
    (out/'latest.txt').write_text(report)
    print(report)
    if args.send and report:
        send(report)
        sent_file.parent.mkdir(parents=True,exist_ok=True)
        sent_file.write_text(now.date().isoformat())
        print('Telegram report sent successfully.')
    elif not report:
        print('No verified skiable options for tomorrow; no Telegram notification.')

if __name__ == '__main__':
    main()
