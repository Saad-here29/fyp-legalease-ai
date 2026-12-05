"""Part D: sample total CPU% and RSS memory of every python.exe process whose command line
contains a marker (e.g. the load test server's port), once a second, to a CSV: time,cpu_pct,rss_mb.
Sums across all matching processes, so multi-worker runs are counted together.

    venv\Scripts\python ..\scripts\dev\sample_process.py <marker> <out_csv> [seconds]
"""

from __future__ import annotations

import sys
import time

import psutil


def main() -> int:
    marker = sys.argv[1]
    out = sys.argv[2]
    seconds = int(sys.argv[3]) if len(sys.argv) > 3 else 999999
    procs = []
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            cmdline = " ".join(p.info["cmdline"] or [])
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        if marker in cmdline and "python" in (p.info["name"] or "").lower():
            procs.append(p)
            p.cpu_percent()        # first call primes the interval counter
    if not procs:
        print(f"no process matched {marker!r}")
        return 1
    with open(out, "w", encoding="utf-8") as f:
        f.write("time,cpu_pct,rss_mb,n_procs\n")
        t0 = time.monotonic()
        while time.monotonic() - t0 < seconds:
            time.sleep(1)
            alive = [p for p in procs if p.is_running()]
            cpu = sum(p.cpu_percent() for p in alive)
            rss = sum(p.memory_info().rss for p in alive) / (1024 * 1024)
            f.write(f"{time.monotonic() - t0:.0f},{cpu:.1f},{rss:.1f},{len(alive)}\n")
            f.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
