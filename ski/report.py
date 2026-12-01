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

def secondary_report(resort):
    text = BeautifulSoup(get(resort['secondary']).text, 'html.parser').get_text(' ', strip=True)
    updated = re.search(r'Last Updated:\s*([^.]*)', text)
    # Drop boilerplate before the actual operating-status section.
    body = text.split("closing dates.", 1)[-1]
    status = re.search(r'(Temporarily Closed|Closed|Open|Weekends Only)\s*[·•]?', body)
    if not status:
        return 'Secondary operating status unavailable.'
    section = body[status.start():].split('Recent Snowfall',1)[0]
    section = section.split('Provide Feedback',1)[0]
    return ('Updated '+updated.group(1)+': ' if updated else 'Date unknown: ')+section[:350].strip()


def skiable_tomorrow(conditions, supplement, now):
    """Fail closed: require fresh status, operating lifts/trails, and a schedule."""
    target = now.date() + timedelta(days=1)
    if re.search(r'closed|projected reopen|temporarily|status unavailable', supplement, re.I):
        return False
    stamp = re.search(r'Updated ([A-Za-z]{3}) (\d{1,2})', supplement)
    if not stamp:
        return False
    try:
        published = datetime.strptime(f'{now.year} {stamp[1]} {stamp[2]}','%Y %b %d').date()
        if published > now.date():
            published = published.replace(year=published.year-1)
        if not 0 <= (now.date()-published).days <= 1:
            return False
    except ValueError:
        return False
    if not re.search(r'\bOpen\b', supplement):
        return False
    # Accept label-before-value and value-before-label layouts, never totals alone.
    def positive(label):
        for pattern in (rf'{label}\s*[:|]?\s*(\d+)(?:\s*/\s*\d+)?',
                        rf'(\d+)(?:\s*/\s*\d+)?\s*{label}'):
            match = re.search(pattern, supplement, re.I)
            if match and int(match[1]) > 0:
                return True
        return False
    if not positive(r'(?:Trails Open|Open Trails)') or not positive(r'(?:Lifts Open|Open Lifts|Lifts Operating)'):
        return False
    # Stale official copy cannot establish tomorrow's operating schedule.
    schedule = conditions if not re.search(r'STALE|unavailable|could not', conditions, re.I) else ''
    if re.search(r'(?:closed|no skiing)\s+tomorrow|tomorrow[^.|]{0,35}closed', schedule, re.I):
        return False
    weekday = target.strftime('%A')
    if re.search(rf'closed\s+(?:on\s+)?{weekday}', schedule, re.I):
        return False
    return bool(re.search(r'open daily|open (?:seven|7) days|open tomorrow|tomorrow[^.|]{0,30}open', schedule, re.I)
                or (target.weekday() >= 5 and 'Weekends Only' in supplement))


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
        'Road estimates: OSRM, no live traffic. Forecast: Open-Meteo at resort base. Only fresh reports with operating lifts/trails and a tomorrow-compatible schedule are included. Confirm Indy access before booking.']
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
        blocks.append(f'{r["name"]} • {round(r["miles"])} mi • {hours}h {minutes:02}m\n{access}\nTomorrow: {weather}\nStatus via OnTheSnow: {supplement}\nOfficial excerpt (publication date unverified): {conditions[:280]}\n{r["report"]}\n{r["secondary"]}')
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
        send(f'⛷ IceCoast • tomorrow {target:%a, %b %d, %Y}\nOne-time preview • Indy • up to 4h 30m from the Upper East Side\n\nNo verified skiable options found in the latest check. Some reports were unavailable, so this is not confirmation that every resort is closed.\n\nFavorites\n• Catamount: 115 mi • 2h 48m — opening not verified.\n• Berkshire East: 190 mi • 4h 16m — reported closed; projected opening Dec 11.\n\nWhen skiing qualifies, you’ll see drive distance/time, operating trails and lifts, tomorrow’s forecast, and report links.\n\nOSRM estimates exclude live traffic. This preview was requested; daily alerts stay quiet when no resort qualifies.')
        print('One-time Telegram preview sent.')
        return
    # Two UTC schedules preserve 10 AM ET through DST. Gate by scheduled event,
    # rather than runner start time, so a delayed Actions job still delivers.
    schedule = os.environ.get('SCHEDULE_CRON')
    if schedule:
        expected = '0 14 * * *' if now.dst() else '0 15 * * *'
        if schedule != expected:
            print('Skipping alternate DST schedule.')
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
    elif not report:
        print('No verified skiable options for tomorrow; no Telegram notification.')

if __name__ == '__main__':
    main()
