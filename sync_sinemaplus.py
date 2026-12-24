"""Track the upstream SinemaPlus catalog with metadata-only HTTP HEAD checks."""

import argparse
import concurrent.futures
import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path


SOURCE = "https://raw.githubusercontent.com/falsisdev/anthology/main/providers/M3U/Liste/canli.m3u"
ALLOWED_HOSTS = frozenset(("canliyayin.cine1.com.tr", "saran-live.ercdn.net",
                           "playlist.fasttvcdn.com", "kool.ws"))
MAX_SOURCE_BYTES = 4_000_000
MAX_ENTRIES = 500


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def parse_catalog(text):
    """Keep exact movie-group records; never interpret remote data as code."""
    rows = []
    seen = set()
    pending = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXTINF:"):
            pending = None
            group = re.search(r'group-title="([^"]*)"', line)
            name = re.search(r'tvg-name="([^"]*)"', line)
            if group and group.group(1).endswith("SİNEMA KANALLARI") and name:
                pending = name.group(1).strip()
        elif line and not line.startswith("#") and pending:
            parts = urllib.parse.urlsplit(line)
            if (parts.scheme == "https" and parts.hostname in ALLOWED_HOSTS
                    and not parts.username and not parts.password
                    and parts.port in (None, 443) and not parts.fragment
                    and (pending, line) not in seen):
                seen.add((pending, line))
                rows.append((pending, line, parts.hostname))
                if len(rows) > MAX_ENTRIES:
                    raise ValueError("Cinema catalog exceeded record limit")
            pending = None
    if not rows:
        raise ValueError("No recognized cinema records; preserving previous report")
    return rows


def read_source():
    # A bounded text-only GitHub catalog request, not a media request.
    opener = urllib.request.build_opener(NoRedirect())
    request = urllib.request.Request(SOURCE, headers={"Accept": "text/plain"})
    with opener.open(request, timeout=20) as response:
        if response.status != 200:
            raise ValueError("GitHub catalog unavailable")
        data = response.read(MAX_SOURCE_BYTES + 1)
    if len(data) > MAX_SOURCE_BYTES:
        raise ValueError("GitHub catalog exceeded size limit")
    return data.decode("utf-8-sig")


def check(row, opener=None):
    name, address, host = row
    opener = opener or urllib.request.build_opener(NoRedirect())
    request = urllib.request.Request(address, method="HEAD")
    status, content_type = "network_error", ""
    try:
        with opener.open(request, timeout=6) as response:
            status = str(response.status)
            content_type = response.headers.get_content_type()
            # HTTP response body is deliberately not read.
    except urllib.error.HTTPError as error:
        status = str(error.code)
        error.close()
    except (urllib.error.URLError, OSError, TimeoutError):
        pass
    return {"name": name, "source_host": host,
            "http_head_status": status, "content_type": content_type,
            "playback_verified": False}


def build_report(rows, probe=check):
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(probe, rows))
    digest = hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()
    return {"catalog": "SinemaPlus", "source": SOURCE,
            "source_digest": digest, "method": "HEAD (no redirects, no media body)",
            "total": len(results),
            "http_status_counts": dict(sorted(Counter(x["http_head_status"] for x in results).items())),
            "playback_verified": 0, "channels": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("sinemaplus-status.json"))
    args = parser.parse_args()
    report = build_report(parse_catalog(read_source()))
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"SinemaPlus: {report['total']} records; HEAD statuses: {report['http_status_counts']}")
    print("No audio/video playback verification; no live playlist changed.")


if __name__ == "__main__":
    main()
