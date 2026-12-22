#!/usr/bin/env python3
"""Wait until a marker appears in a log object uploaded after this script started.

Usage: S3_BUCKET=<bucket> find-log-line.py <marker> <timeout seconds>
Needs client alias `store` in the environment (scripts/s3-client.sh). Exit 0 when found.
"""
import datetime as dt
import gzip
import json
import os
import subprocess
import sys
import time

marker, timeout = sys.argv[1].encode(), int(sys.argv[2])
root = f"store/{os.environ['S3_BUCKET']}"
start = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=30)
deadline = time.time() + timeout
seen = set()


def rc(*args):
    return subprocess.run(["rc", *args], capture_output=True, stdin=subprocess.DEVNULL)


while time.time() < deadline:
    now = dt.datetime.now(dt.timezone.utc)
    for hour in {f"{t:year=%Y/month=%m/day=%d/hour=%H}" for t in (start, now)}:
        out = rc("--json", "object", "list", "--recursive", f"{root}/{hour}/")
        if out.returncode:
            continue  # no object in this hour yet
        for item in json.loads(out.stdout or b"{}").get("items", []):
            key = item["key"]
            if item.get("is_dir") or key in seen:
                continue
            if dt.datetime.fromisoformat(item["last_modified"].replace("Z", "+00:00")) < start:
                seen.add(key)
                continue
            body = rc("object", "show", f"{root}/{key}")
            if body.returncode:
                continue
            seen.add(key)
            try:
                text = gzip.decompress(body.stdout)
            except gzip.BadGzipFile:
                sys.exit(f"{key} is not gzip")
            if marker in text:
                sys.exit(0)
    time.sleep(10)
sys.exit(1)
