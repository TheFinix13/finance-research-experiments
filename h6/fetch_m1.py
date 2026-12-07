"""Fetch Dukascopy BID M1 candles for index CFDs, one file per instrument-day, cached raw and resumable.

Source: http://datafeed.dukascopy.com/datafeed/{INST}/{YYYY}/{MM-1:02d}/{DD}/BID_candles_min_1.bi5
Record: >I I I I I f = seconds since 00:00 UTC of the file's day, open, close, low, high (ints), volume.
Polite: a small thread pool and a global back-off. The server answers 429 (or redirects to a 429 on https) when it is
called too fast; on that signal every worker pauses, and the pause grows with repeated hits. A first burst of 32 threads
got this lab's IP rate-limited on 4 Dec 2026, which is why this version exists.
Read-only research fetch. Writes only under the cache directory given on the command line.

usage: NT=3 fetch_m1.py OUTDIR START(YYYY-MM-DD) END(YYYY-MM-DD, exclusive) INST [INST ...]
"""
import datetime as dt
import lzma
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = "http://datafeed.dukascopy.com/datafeed"
_pause_until = 0.0
_pause_len = 1500.0
_lock = threading.Lock()


def _throttle_hit():
    global _pause_until, _pause_len
    with _lock:
        now = time.time()
        if now >= _pause_until:
            _pause_until = now + _pause_len
            print(f"throttle hit; pausing {_pause_len:.0f}s", flush=True)
            _pause_len = min(_pause_len * 2, 1800.0)


def _wait_pause():
    while True:
        d = _pause_until - time.time()
        if d <= 0:
            return
        time.sleep(min(d, 5))


def fetch(url, tries=8):
    global _pause_len
    for k in range(tries):
        _wait_pause()
        try:
            with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
                blob = r.read()
            if blob:
                lzma.decompress(blob)
            with _lock:
                _pause_len = max(1500.0, _pause_len / 1.2)
            return blob
        except HTTPError as e:
            if e.code == 404:
                return b""
            _throttle_hit()
        except Exception:  # noqa: BLE001  (timeouts on the https redirect, corrupt payloads)
            _throttle_hit()
    raise RuntimeError(url)


def one(args):
    out, inst, d = args
    path = out / inst / f"{d.isoformat()}.bi5"
    if path.exists():
        return 0
    blob = fetch(f"{BASE}/{inst}/{d.year}/{d.month - 1:02d}/{d.day:02d}/BID_candles_min_1.bi5")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(blob)
    tmp.rename(path)
    time.sleep(float(os.environ.get("GAP", "0.5")))
    return 1


def main():
    out = Path(sys.argv[1])
    start, end = dt.date.fromisoformat(sys.argv[2]), dt.date.fromisoformat(sys.argv[3])
    insts = sys.argv[4:]
    days = [start + dt.timedelta(i) for i in range((end - start).days)]
    days = [d for d in days if d.weekday() < 5]
    jobs = [(out, i, d) for i in insts for d in days]
    done = 0
    t0 = time.time()
    with ThreadPoolExecutor(int(os.environ.get("NT", "3"))) as ex:
        for n, r in enumerate(ex.map(one, jobs), 1):
            done += r
            if n % 100 == 0:
                print(f"{n}/{len(jobs)} fetched_new={done} elapsed={time.time() - t0:.0f}s", flush=True)
    print(f"DONE {len(jobs)} jobs new={done} elapsed={time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
