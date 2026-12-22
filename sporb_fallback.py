"""Last-resort replacements for existing SporB slots, never a new playlist."""
import collections
import time
import http.client
import json
import re
import subprocess
from urllib.parse import urljoin
import refresh as r

ERRORS = (ValueError, OSError, http.client.HTTPException, RuntimeError,
          OverflowError, subprocess.SubprocessError, RecursionError)
VAVOO = re.compile(r'https://vavoo[.]to/live2/play[0-9]*/[A-Za-z0-9_-]+(?:[.]m3u8)?')
PERMANENT = {'DNS', 'HTTP 404', 'HTTP 410', 'not media', 'empty HLS'}
ALIASES = {'galatasaraytv': 'gstv', 'fenerbahcetv': 'fbtv', 'ssport1': 'ssport',
           'sporsmart': 'smartspor1', 'sporsmart2': 'smartspor2'}


def channel(name):
    value = re.sub(r'(?i)^(?:4K TR:\s*)', '', name.strip())
    value = re.sub(r'\s+\(\d+\)$', '', value)
    value = re.sub(r'(?i)\s+(?:UHD|FHD|HD\+?|SD|4K|720P|1080P|HEVC|H265|50 FPS)$', '', value)
    value = re.sub(r'(?i)(?:-[abc]| alternatif)$', '', value)
    value = re.sub(r'(?i)^EXXEN TV SPOR (\d+)$', r'EXXEN SPORTS \1', value)
    key = r.key(value)
    return ALIASES.get(key, key)


def directory(data):
    if not isinstance(data, list):
        raise ValueError('Invalid directory')
    out = collections.defaultdict(list)
    for item in data:
        if not isinstance(item, dict) or item.get('group') != 'Turkey':
            continue
        name, link = item.get('name'), item.get('url')
        if not isinstance(name, str) or not isinstance(link, str) or not VAVOO.fullmatch(link):
            continue
        if re.search(r'(?i)match time|live during|mac saati|maç saati|maczamani|\bfeed\b', name):
            continue
        key = channel(name)
        if key and link not in out[key]:
            out[key].append(link)
    return out


def load_directory():
    conn = http.client.HTTPSConnection('vavoo.to', timeout=20)
    try:
        conn.request('GET', '/live2/index?countries=all&output=json',
                     headers={'Accept': 'application/json'})
        res = conn.getresponse()
        if res.status != 200:
            raise ValueError('Directory unavailable')
        data = res.read(25000001)
        if len(data) > 25000000:
            raise ValueError('Oversized directory')
        return directory(json.loads(data))
    finally:
        conn.close()


def verify_tracks(sample):
    # ffprobe only sees a bounded local buffer. It cannot open an external playlist.
    if len(sample) < 564 or sample[:377:188] != b'GGG':
        return 'invalid media'
    cmd = ['ffprobe', '-v', 'error', '-protocol_whitelist', 'pipe', '-f', 'mpegts',
           '-show_entries', 'stream=codec_type,codec_name:stream_tags=language:stream_disposition=default',
           '-of', 'json', 'pipe:0']
    p = subprocess.run(cmd, input=sample, capture_output=True, timeout=8)
    if p.returncode:
        return 'unreadable media'
    return check_language(json.loads(p.stdout).get('streams', []))


def check_language(streams):
    if not any(t.get('codec_type') == 'video' and t.get('codec_name') for t in streams):
        return 'no video'
    audio = [t for t in streams if t.get('codec_type') == 'audio' and t.get('codec_name')]
    if not audio:
        return 'no audio'
    defaults = [t for t in audio if t.get('disposition', {}).get('default')] or audio
    if not all(str(t.get('tags', {}).get('language', '')).lower() in ('tr', 'tur', 'tr-tr')
               for t in defaults):
        return 'Turkish audio unconfirmed'
    return 'OK'


def verify_new(row):
    u = row.link
    for _ in range(4):
        u, data = r.fetch(u, row.headers, 1000000)
        if not data.lstrip(b'\xef\xbb\xbf \r\n').startswith(b'#EXTM3U'):
            return verify_tracks(data)
        manifest = data.decode('utf-8-sig')
        if re.search(r'#EXT-X-(?:SESSION-)?KEY:(?!METHOD=NONE(?:,|$))', manifest, re.M):
            return 'encrypted'
        if re.search(r'#EXT-X-MEDIA:.*TYPE=AUDIO', manifest):
            return 'separate audio unconfirmed'
        links = [line.strip() for line in manifest.splitlines()
                 if line.strip() and not line.strip().startswith('#')]
        if not links:
            return 'empty HLS'
        u = urljoin(u, links[-2] if '#EXTINF:' in manifest and len(links) > 1 else links[0])
    return 'HLS depth'



def fallback(text, pending, check=r.status, verify=verify_new, load=load_directory):
    if not pending:
        return text, {}
    try:
        catalog = load()
    except ERRORS:
        print('::warning::Vavoo unavailable; retaining primary results')
        return text, {}
    lines, rows = r.parse(text)
    used = {row.link for row in rows}
    changes, verdicts = {}, {}
    deadline = time.monotonic() + 240
    for i in pending:
        row = rows[i]
        for link in catalog.get(channel(row.name), [])[:8]:
            if time.monotonic() >= deadline:
                break
            if link in used or not VAVOO.fullmatch(link):
                continue
            # Reset inherited player headers on this entry only.
            headers = {k: 'SuperTV' if k == 'User-Agent' else '' for k in row.headers}
            candidate = r.Entry(row.name, link, headers, -1, -1)
            try:
                if link not in verdicts:
                    verdicts[link] = verify(candidate)
                if verdicts[link] != 'OK' or check(candidate) != 'OK':
                    continue
            except ERRORS:
                verdicts[link] = 'unavailable'
                continue
            changes[i] = candidate
            used.add(link)
            break
    print('Vavoo checks:', dict(collections.Counter(verdicts.values())))
    if not changes:
        return text, {}
    output = text.splitlines(keepends=True)
    for i in sorted(changes, reverse=True):
        old, new = rows[i], changes[i]
        reset = [tag + new.headers[label] + '\n' for tag, label in list(r.HEADERS.items())[2:]
                 if label in new.headers and old.headers.get(label) != new.headers[label]]
        output[old.index] = ''.join(reset) + new.link + '\n'
    updated = ''.join(output)
    final = r.parse(updated)[1]
    if len(rows) != len(final):
        raise ValueError('SporB count mismatch')
    for i, actual in enumerate(final):
        expected = changes.get(i, rows[i])
        if (actual.name, actual.link, actual.headers) != (expected.name, expected.link, expected.headers):
            raise ValueError('Unexpected SporB change')
    return updated, changes



def renew(original, candidates):
    rows = r.parse(original)[1]

    def inspect(row):
        first = r.status(row)
        if first in PERMANENT:
            return r.probe.__wrapped__(row.link, tuple(sorted(row.headers.items())))
        return first

    with r.concurrent.futures.ThreadPoolExecutor(5) as pool:
        states = list(pool.map(inspect, rows))
    if 'OK' not in states:
        raise ValueError('No healthy control; refusing mass replacement')
    current = {(row.link, tuple(sorted(row.headers.items()))): state
               for row, state in zip(rows, states)}

    def check(row):
        ident = (row.link, tuple(sorted(row.headers.items())))
        return current[ident] if ident in current else r.status(row)

    output, stats, report = r.refresh(original, candidates, check, eligible=PERMANENT)
    after = r.parse(output)[1]
    pending = []
    for i, (old, new) in enumerate(zip(rows, after)):
        unchanged = (old.link, old.headers) == (new.link, new.headers)
        if states[i] not in PERMANENT and not unchanged:
            raise ValueError('Protected channel modified')
        if unchanged and states[i] in PERMANENT:
            pending.append(i)
    output, changes = fallback(output, pending)
    for i in changes:
        report[i] = report[i].replace('| unresolved |', '| updated (Vavoo) |')
    stats['updated'] += len(changes)
    stats['unresolved'] -= len(changes)
    print('Vavoo pending:', len(pending), 'recovered:', len(changes))
    return output, stats, report
