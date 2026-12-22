"""Refresh addresses only. Never publish credentials or raw URLs in diagnostics."""
import collections
import concurrent.futures
import functools
import http.client
import ipaddress
import os
import pathlib
import re
import socket
import ssl
import sys
import urllib.parse as url
from dataclasses import dataclass

SOURCES = {
    'sporb': ['ugur2941/b-t-n-kanallar/main/sporb',
              'etumen/listeler/main/kanallar.m3u8',
              'etumen/listeler/main/kanallar_arda.m3u8',
              'etumen/listeler/main/kanallar2.m3u8',
              'etumen/super-kanallar/main/boncuk'],
    'boncuk': ['ugur2941/b-t-n-kanallar/main/boncuk'],
    'belgesel.m3u8': ['ftm2941/listeler/main/belgesel.m3u8',
                      'etumen/super-kanallar/main/belgesel',
                      'etumen/super-kanallar/main/boncuk'],
    'kanallar.m3u8': [],
}
HEADERS = {'#EXTVLCOPT:http-user-agent=': 'User-Agent',
           '#EXTVLCOPT:http-referrer=': 'Referer',
           '#EXT-X-USER-AGENT:': 'User-Agent',
           '#EXT-X-REFERER:': 'Referer', '#EXT-X-ORIGIN:': 'Origin'}
ALIASES = {'ssports1':'ssport', 'ssports2':'ssport2', 'smartspor':'smartspor1',
           'beinsports1max':'beinsportsmax1', 'beinsports2max':'beinsportsmax2',
           'tivibusports':'tivibuspor', **{f'tivibusports{i}':f'tivibuspor{i}' for i in range(1,5)}}

def key(name):
    k = re.sub(r'[\s.,_-]', '', name.lower().replace('ı','i').replace('\u0307',''))
    return ALIASES.get(k, k)

@dataclass
class Entry:
    name: str
    link: str
    headers: dict
    index: int
    info: int

def parse(text):
    lines = text.lstrip('\ufeff').splitlines()
    entries, shared, pending = [], {}, {}
    global_block = True
    name = None
    for i, raw in enumerate(lines):
        line = raw.strip()
        if not line:
            if shared:
                global_block = False
            continue
        if line == '#EXTM3U':
            continue
        if line.startswith('#EXTINF:'):
            if name is not None:
                raise ValueError('Missing channel URL')
            name = line[line.rfind('"')+1:].partition(',')[2].strip()
            info, headers, pending = i, {**shared, **pending}, {}
            global_block = False
            continue
        if line.startswith('#'):
            for tag, label in HEADERS.items():
                if line.startswith(tag):
                    target = headers if name is not None else shared if global_block else pending
                    target[label] = line[len(tag):].strip()
            continue
        if not name or not line.startswith(('https://','http://')):
            raise ValueError('Invalid entry')
        entries.append(Entry(name,line,headers,i,info))
        name = None
    if name is not None or not entries:
        raise ValueError('Incomplete playlist')
    return lines, entries

TLS = ssl.create_default_context()

@functools.lru_cache(maxsize=512)
def address(host):
    try:
        ips = [ipaddress.ip_address(a[4][0]) for a in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)]
    except socket.gaierror:
        return None
    if not ips or any(not ip.is_global or ip.is_multicast or ip.is_reserved for ip in ips):
        raise ValueError('Unsafe destination')
    return str(sorted(ips, key=lambda ip: ip.version)[0])

def fetch(uri, headers, limit):
    for _ in range(4):
        a = url.urlsplit(uri)
        if a.scheme not in ('http','https') or not a.hostname or a.username is not None or '\\' in uri:
            raise ValueError('Invalid URL')
        ip = address(a.hostname)
        if not ip:
            raise socket.gaierror()
        if a.scheme == 'https':
            conn = http.client.HTTPSConnection(a.hostname, a.port, timeout=6, context=TLS)
        else:
            conn = http.client.HTTPConnection(a.hostname, a.port, timeout=6)
        # Pin the checked IP while retaining TLS hostname verification.
        conn._create_connection = lambda dest,*args: socket.create_connection((ip,dest[1]),timeout=6)
        try:
            if any(re.search(r'[\x00-\x1f]',v) for v in headers.values()):
                raise ValueError('Invalid headers')
            conn.request('GET', url.urlunsplit(('','',a.path or '/',a.query,'')), headers=headers)
            with conn.getresponse() as r:
                if r.status in (301,302,303,307,308) and r.getheader('Location'):
                    uri = url.urljoin(uri,r.getheader('Location'))
                    continue
                if r.status not in (200,206):
                    raise RuntimeError('HTTP '+str(r.status))
                data = r.read(min(4096,limit))
                if limit>4096 and (limit==1000000 or data.lstrip(b'\xef\xbb\xbf \n\r').startswith(b'#EXTM3U')):
                    data += r.read(limit-len(data))
                return uri,data
        finally:
            conn.close()
    raise RuntimeError('redirect limit')

@functools.lru_cache(maxsize=2048)
def probe(uri, headers):
    try:
        segment = False
        for _ in range(4):
            uri,data = fetch(uri,dict(headers),4096 if segment else 262144)
            if len(data)>=564 and (data[:377:188]==b'GGG' or data[4:8] in (b'ftyp',b'styp',b'moof',b'sidx')):
                return 'OK'
            if segment or not data.decode('utf-8-sig','ignore').strip().startswith('#EXTM3U'):
                return 'not media'
            m3u = data.decode('utf-8-sig')
            if '#EXT-X-KEY:' in m3u and re.search(r'#EXT-X-KEY:METHOD=(?!NONE)',m3u):
                return 'encrypted'
            media = [l.strip() for l in m3u.splitlines() if l.strip() and not l.strip().startswith('#')]
            if not media:
                return 'empty HLS'
            segment = '#EXTINF:' in m3u
            uri = url.urljoin(uri,media[-2] if segment and len(media)>1 else media[0])
        return 'HLS depth'
    except socket.gaierror:
        return 'DNS'
    except ssl.SSLError:
        return 'TLS'
    except TimeoutError:
        return 'timeout'
    except RuntimeError as e:
        return str(e)
    except (ValueError,OSError,http.client.HTTPException,OverflowError):
        return 'invalid or unavailable'

def lookup(rows):
    index = collections.defaultdict(list)
    for row in rows:
        index[key(row.name)].append(row)
    return index

def status(row):
    return probe(row.link,tuple(sorted(row.headers.items())))

def replace(lines, old, new):
    # Place overrides inside this channel, never in the global header block.
    lines[old.index] = new.link
    if old.headers != new.headers:
        for tag,label in list(HEADERS.items())[2:]:
            if label in new.headers and new.headers.get(label)!=old.headers.get(label):
                lines[old.index] = tag + new.headers[label] + '\n' + lines[old.index]

def family_candidates(rows, feeds, check):
    # The same /checklist feed is present in both SporB and kanallar2.
    # Require two distinct working, name-and-path matched anchors before rotation.
    anchors = collections.defaultdict(dict)
    known = {(key(e.name),url.urlsplit(e.link).path) for e in rows}
    for feed in feeds:
        for e in feed:
            a = url.urlsplit(e.link)
            if (a.scheme=='https' and a.hostname and a.hostname.startswith('andro.')
                and a.path.startswith('/checklist/') and not a.query
                and (key(e.name),a.path) in known and len(anchors[a.netloc])<2
                and check(e)=='OK'):
                anchors[a.netloc][a.path] = e
    for host, matches in anchors.items():
        if len(matches)<2:
            continue
        sample = next(iter(matches.values()))
        for row in rows:
            a = url.urlsplit(row.link)
            if (a.hostname and a.hostname.startswith('andro.') and a.netloc!=host and
                re.fullmatch(r'/checklist/[a-zA-Z0-9_.-]+\.m3u8', a.path) and not a.query):
                yield Entry(row.name,'https://'+host+a.path,sample.headers,-1,-1)

def refresh(text, candidates, check=status, eligible=None):
    lines, rows = parse(text)
    sources = [lookup(src) for src in candidates]
    sources.append(lookup(family_candidates(rows,candidates,check)))
    # The primary slot may use a validated, explicitly labelled alternate.
    if any(key(row.name)=='beinsports1' for row in rows):
        alternates = collections.defaultdict(list)
        for row in rows + [item for group in sources for items in group.values() for item in items]:
            if key(row.name) in ('beinsports1a','beinsports1b','beinsports1c'):
                alternates['beinsports1'].append(row)
        sources.append(alternates)
    summary = collections.Counter()
    results = []
    def choose(row):
        before = check(row)
        if before == 'OK' or (eligible is not None and before not in eligible):
            return before,None
        seen = set()
        for group in sources:
            for item in group[key(row.name)]:
                # Same URL with a changed player header can also restore service.
                hdr = {**row.headers,**item.headers}
                ident = (item.link,tuple(sorted(hdr.items())))
                if ident in seen or (item.link==row.link and hdr==row.headers):
                    continue
                seen.add(ident)
                alt = Entry(row.name,item.link,hdr,row.index,row.info)
                if check(alt)=='OK':
                    return before,alt
        return before,None

    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        for row,(reason,new) in zip(rows,pool.map(choose,rows)):
            if new:
                replace(lines,row,new)
            state = 'updated' if new else 'working' if reason=='OK' else 'unresolved'
            summary[state]+=1
            label = re.sub(r'[^\w .,-]','',row.name)[:70]
            results.append(f'| {label} | {reason} | {state} |')
    output = '\n'.join(lines)+'\n' if summary['updated'] else text
    _, updated = parse(output)
    if [e.name for e in updated]!=[e.name for e in rows]:
        raise ValueError('Channel mismatch')
    return output,summary,results

def public_tr():
    # Match only explicitly identified Turkish stations; skip restricted entries.
    _, data = fetch('https://iptv-org.github.io/iptv/countries/tr.m3u',{},1000000)
    rows = []
    lines = data.decode('utf-8-sig').splitlines()
    for i,line in enumerate(lines[:-1]):
        if not line.startswith('#EXTINF:') or '[' in line:
            continue
        match = re.search(r'tvg-id="([A-Za-z0-9]+)\.tr@[^"]+"',line)
        link = lines[i+1].strip()
        if not match or not link.startswith('https://'):
            continue
        name = re.sub(r' \(.*','',line.rsplit(',',1)[-1].strip())
        if key(name) == key(match[1]):
            rows.append(Entry(name,link,{},-1,-1))
    return rows

def main(path):
    target = pathlib.Path(path)
    original = target.read_text(encoding='utf-8')
    candidates = []
    primary = None
    generated = pathlib.Path('candidate.m3u')
    if generated.is_file():
        try:
            candidates.append(parse(generated.read_text(encoding='utf-8'))[1])
        except ValueError:
            print('Rejected malformed generated list')
    for source in SOURCES[path]:
        try:
            _,data = fetch('https://raw.githubusercontent.com/'+source,{},1000000)
            if len(data)>=1000000:
                raise ValueError()
            src_lines, rows = parse(data.decode('utf-8-sig'))
            if path in ('boncuk','belgesel.m3u8') and source == SOURCES[path][0]:
                if src_lines[0].strip() != '#EXTM3U' or len(rows)*5 < len(parse(original)[1])*4:
                    raise ValueError('Upstream list incomplete')
                primary = (src_lines,rows)
            candidates.append(rows)
        except (ValueError,OSError,http.client.HTTPException,RuntimeError):
            print('Source unavailable:',source)
    if path in ('boncuk','belgesel.m3u8','sporb'):
        try:
            candidates.append(public_tr())
        except (ValueError,OSError,http.client.HTTPException,RuntimeError):
            print('Public TR fallback unavailable')
    if not any(candidates) and path!='sporb':
        raise RuntimeError('No valid input sources')
    if path=='sporb':
        from sporb_fallback import renew
        output,stats,report = renew(original,candidates)
    else:
        output,stats,report = refresh(original,candidates)
    if primary:
        # Preserve verified additions from the original upstream without dropping local entries.
        existing = {key(row.name) for row in parse(original)[1]}
        raw, rows = primary
        for row in rows:
            if key(row.name) in existing or status(row)!='OK':
                continue
            extra = [raw[row.info]]
            for tag, label in list(HEADERS.items())[2:]:
                if label in row.headers:
                    extra.append(tag+row.headers[label])
            candidate = output.rstrip()+'\n'+'\n'.join(extra+[row.link])+'\n'
            if status(parse(candidate)[1][-1])=='OK':
                output = candidate
                existing.add(key(row.name))
                stats['added']+=1
    title = f"{path}: {stats['working']} working, {stats['updated']} updated, {stats['added']} added, {stats['unresolved']} unresolved"
    print(title)
    if stats['unresolved']:
        print('::warning::'+title)
    if 'GITHUB_STEP_SUMMARY' in os.environ:
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a',encoding='utf8') as f:
            print('## '+title,'','| Channel | Original | Result |','|---|---|---|',*report,sep='\n',file=f)
    if path=='kanallar.m3u8' and not stats['updated'] and not stats['working']:
        print('::warning::No usable generated media; keeping existing list.')
    if original!=output:
        target.write_text(output,encoding='utf8',newline='\n')

if __name__=='__main__':
    main(sys.argv[1])
