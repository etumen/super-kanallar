"""Read-only History pilot. Do not log stream URLs, tokens, or headers."""
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit
import refresh as r

sources = {
    'Ugur': 'ugur2941/b-t-n-kanallar/main/belgesel',
    'current': 'etumen/listeler/main/belgesel.m3u8',
    'ftm': 'ftm2941/listeler/main/belgesel.m3u8',
    'boncuk': 'etumen/super-kanallar/main/boncuk',
}
groups = {}
rows = []
for name, path in sources.items():
    _, data = r.fetch('https://raw.githubusercontent.com/' + path, {}, 1000000)
    for entry in r.parse(data.decode('utf-8-sig'))[1]:
        if re.fullmatch('History( [abc])?',entry.name,re.I):
            ident = entry.link,tuple(sorted(entry.headers.items()))
            if ident not in groups:
                groups[ident] = []
                rows.append(entry)
            groups[ident].append(name)
try:
    extra = [e for e in r.public_tr() if r.key(e.name)=='history']
    print('Public TR exact matches:',len(extra))
    for e in extra:
        rows.append(e)
        groups[(e.link,tuple(sorted(e.headers.items())))] = ['Public TR']
except Exception:
    print('Public TR unavailable')

if not rows:
    raise RuntimeError('History not found')
print('Unique requests:',len(rows))
def check(entry):
    result = r.status(entry)
    if result=='not media':
        try:
            _, body = r.fetch(entry.link,entry.headers,4096)
            if re.search(br'<(?:html|script|div|body|meta|head)\b',body,re.I):
                return 'HTML, not a media playlist'
        except Exception:
            pass
    return result

def sample():
    r.probe.cache_clear()
    r.address.cache_clear()
    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(check,rows))
    for e,s in zip(rows,results):
        print(','.join(groups[e.link,tuple(sorted(e.headers.items()))]), e.name, s, flush=True)
    return results

a = sample()
time.sleep(45)
b = sample()
print('Both samples passed:',sum(x==y=='OK' for x,y in zip(a,b)))
print('SporB checklist format:',sum(urlsplit(e.link).path.startswith('/checklist/') for e in rows))
