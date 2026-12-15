"""Send a bounded, rate-limited stream of requests to the demo's public address.

Accepted addresses:
  * Learner Lab: the base stack's SiteOrigin, https://<api-id>.execute-api.<region>.amazonaws.com
  * Cloud Architecting sandbox: the stack's SiteOrigin, https://<id>.cloudfront.net
  * Local rehearsal only: http://127.0.0.1:<port> or http://localhost:<port>

Requests go to /index.html, which Caddy serves without touching the database. Several
connections share one fixed schedule, so the rate does not drop when each request takes
longer than the interval (for example from Korea to us-east-1). CloudWatch, not this
script, is the source of truth for the presentation.
"""

import argparse
import http.client
import queue
import re
import statistics
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime

PATH = "/index.html"
USER_AGENT = "yeonieum-academy-demo/2.0"
MAX_BODY = 65536
TIMEOUT_SECONDS = 5
STOP_AFTER_FAILURES = 10
TARGET_PER_TARGET_MINUTE = 120

_API_GATEWAY = re.compile(r"https://([a-z0-9]{10}\.execute-api\.[a-z]{2}(?:-[a-z]+)+-[0-9]\.amazonaws\.com)/?")
_CLOUDFRONT = re.compile(r"https://([a-z0-9]+\.cloudfront\.net)/?")
_LOOPBACK = re.compile(r"http://(127\.0\.0\.1|localhost):([0-9]{2,5})/?")


@dataclass(frozen=True)
class Target:
    kind: str
    host: str
    port: int
    secure: bool

    def connect(self):
        if self.secure:
            return http.client.HTTPSConnection(self.host, self.port, timeout=TIMEOUT_SECONDS)
        return http.client.HTTPConnection(self.host, self.port, timeout=TIMEOUT_SECONDS)


def parse_origin(text):
    """Return the request target for an accepted origin, or None."""
    if match := _API_GATEWAY.fullmatch(text):
        return Target("api-gateway", match[1], 443, True)
    if match := _CLOUDFRONT.fullmatch(text):
        return Target("cloudfront", match[1], 443, True)
    if (match := _LOOPBACK.fullmatch(text)) and 0 < int(match[2]) < 65536:
        return Target("local-rehearsal", match[1], int(match[2]), False)
    return None


def utc_now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def send(connection):
    """Send one request on a kept-alive connection; return (ok, connection to reuse)."""
    try:
        connection.request("GET", PATH, headers={"User-Agent": USER_AGENT})
        response = connection.getresponse()
        body = response.read(MAX_BODY + 1)
        if len(body) > MAX_BODY or response.will_close:
            connection.close()
        return response.status == 200 and len(body) <= MAX_BODY
    except (OSError, http.client.HTTPException):
        connection.close()
        return False


class Window:
    """Counters for one reporting period, shared by the worker threads."""

    def __init__(self):
        self.lock = threading.Lock()
        self.ok = self.failed = self.skipped = 0
        self.latencies = []

    def record(self, ok, seconds):
        with self.lock:
            if ok:
                self.ok += 1
                self.latencies.append(seconds * 1000)
            else:
                self.failed += 1

    def line(self, index):
        with self.lock:
            latency = ""
            if self.latencies:
                ordered = sorted(self.latencies)
                p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
                latency = f" p50_ms={statistics.median(ordered):.0f} p95_ms={p95:.0f}"
            return (
                f"{utc_now()} minute={index} http_200={self.ok} failures={self.failed} not_sent={self.skipped}{latency}"
            )


def run(target, rate, minutes, period=60.0, out=print):
    """Drive the load. ``period`` is one reporting window (60 s outside tests)."""
    workers = min(rate * 3, 30)
    tickets = queue.Queue(maxsize=rate)  # at most one second of backlog, never a burst
    current = [Window()]

    def worker():
        connection = target.connect()
        try:
            while True:
                if tickets.get() is None:
                    return
                window = current[0]
                started = time.monotonic()
                ok = send(connection)
                window.record(ok, time.monotonic() - started)
                if not ok:
                    connection = target.connect()
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(workers)]
    for thread in threads:
        thread.start()
    settle = min(TIMEOUT_SECONDS, period / 2)  # let requests in flight at a boundary land
    failures = 0
    pending = None

    def report():
        nonlocal failures
        index, window, _ = pending
        out(window.line(index), flush=True)
        failures += window.failed
        if window.failed >= STOP_AFTER_FAILURES:
            out(f"{utc_now()} stopping: {window.failed} failures in one period", flush=True)
            return True
        return False

    try:
        interval = 1 / rate
        next_at = time.monotonic()
        for index in range(1, minutes + 1):
            window = current[0]
            until = time.monotonic() + period
            while time.monotonic() < until:
                if pending and time.monotonic() >= pending[2]:
                    if report():
                        return 1
                    pending = None
                try:
                    tickets.put_nowait(object())
                except queue.Full:
                    with window.lock:
                        window.skipped += 1
                next_at += interval
                time.sleep(max(0.0, next_at - time.monotonic()))
            current[0] = Window()
            pending = (index, window, time.monotonic() + settle)
        time.sleep(max(0.0, pending[2] - time.monotonic()))
        if report():
            return 1
        return int(failures > 0)
    finally:
        while True:
            try:
                tickets.get_nowait()
            except queue.Empty:
                break
        for _ in threads:
            tickets.put(None)
        for thread in threads:
            thread.join(TIMEOUT_SECONDS + 1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("origin", help="SiteOrigin output of the stack you are demonstrating")
    parser.add_argument("--minutes", type=int, choices=range(1, 11), default=8, metavar="1-10")
    parser.add_argument(
        "--rate",
        type=int,
        choices=range(1, 11),
        default=4,
        metavar="1-10",
        help="requests per second (default 4, about 240 per minute against one target)",
    )
    args = parser.parse_args(argv)
    target = parse_origin(args.origin)
    if target is None:
        parser.error(
            "use the HTTPS SiteOrigin (execute-api or cloudfront.net) without a path, "
            "or http://127.0.0.1:PORT for a local rehearsal"
        )

    probe = target.connect()
    try:
        if not send(probe):
            parser.exit(1, f"{PATH} did not return HTTP 200. Check /api/health and the ALB targets first.\n")
    finally:
        probe.close()

    per_minute = args.rate * 60
    print(
        f"{utc_now()} start {args.origin} kind={target.kind} rate={args.rate}/s "
        f"(about {per_minute}/min; scaling target {TARGET_PER_TARGET_MINUTE}/min per target) "
        f"minutes={args.minutes}",
        flush=True,
    )
    if target.kind == "local-rehearsal":
        print(f"{utc_now()} local rehearsal: not evidence of AWS scaling", flush=True)
    try:
        return run(target, args.rate, args.minutes)
    except KeyboardInterrupt:
        return 130
    finally:
        print(f"{utc_now()} stopped", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
