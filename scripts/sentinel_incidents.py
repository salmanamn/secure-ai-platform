"""Sentinel incidents the platform's own evenings raise, listed and closed as benign (Project 2's detections, D45).

uv run python scripts/sentinel_incidents.py --since 2026-11-28 [--rules SLZ-001,SLZ-010] [--close "why"]

Lists the open incidents on log-slz-platform created on or after --since whose title starts with one of --rules
(Project 2 names its rules "SLZ-0nn <what>"). With --close, each listed one is closed as Benign Positive /
Suspicious but expected with that comment, through the Sentinel API (the M9 routine of Project 3, as a script).
Read the list first: only incidents you caused (bootstrap changes, applies) belong to --close.

Prints incident numbers, times, severities and titles only (no `@`). Needs az, signed in as yourself.
"""

import argparse
import json
import subprocess
import sys
from collections.abc import Callable

API = "2025-09-01"
WORKSPACE = (
    "/resourceGroups/rg-slz-platform/providers/Microsoft.OperationalInsights/workspaces/log-slz-platform"
    "/providers/Microsoft.SecurityInsights/incidents"
)

Az = Callable[..., str]


def az(*args: str) -> str:
    result = subprocess.run(["az", *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise SystemExit(f"FAIL az {args[0]} {args[1] if len(args) > 1 else ''}: {result.stderr.strip()[-300:]}")
    return result.stdout


def incidents(call: Az, base: str) -> list[dict]:
    url = f"{base}?api-version={API}&$filter=properties/status ne 'Closed'"
    found = []
    while url:
        page = json.loads(call("rest", "--method", "get", "--url", url))
        found += page.get("value", [])
        url = page.get("nextLink")
    return found


def selected(items: list[dict], since: str, rules: list[str]) -> list[dict]:
    keep = [
        i
        for i in items
        if i["properties"]["createdTimeUtc"][:10] >= since
        and any(i["properties"]["title"].startswith(f"{rule} ") for rule in rules)
    ]
    return sorted(keep, key=lambda i: i["properties"]["incidentNumber"])


def describe(incident: dict) -> str:
    p = incident["properties"]
    return f"#{p['incidentNumber']} {p['createdTimeUtc'][:16]}Z {p['severity']:<6} {p['status']:<6} {p['title']}"


def close_body(incident: dict, comment: str) -> dict:
    p = incident["properties"]
    return {
        "etag": incident["etag"],
        "properties": {
            "title": p["title"],
            "severity": p["severity"],
            "status": "Closed",
            "classification": "BenignPositive",
            "classificationReason": "SuspiciousButExpected",
            "classificationComment": comment,
        },
    }


def main(call: Az = az) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--since", required=True, help="YYYY-MM-DD (UTC): incidents created on or after it")
    parser.add_argument("--rules", default="SLZ-001,SLZ-010", help="comma-separated rule ids (title prefixes)")
    parser.add_argument("--close", metavar="COMMENT", help="close every listed incident as benign, with this comment")
    args = parser.parse_args()
    subscription = call("account", "show", "--query", "id", "-o", "tsv").strip()
    base = f"https://management.azure.com/subscriptions/{subscription}{WORKSPACE}"
    items = selected(incidents(call, base), args.since, args.rules.split(","))
    for incident in items:
        print(describe(incident))
    print(f"{len(items)} open incident(s) of {args.rules} since {args.since}")
    if not args.close:
        return 0
    for incident in items:
        body = json.dumps(close_body(incident, args.close))
        url = f"{base}/{incident['name']}?api-version={API}"
        answer = json.loads(call("rest", "--method", "put", "--url", url, "--body", body))
        status = answer["properties"]["status"]
        print(f"{'OK  ' if status == 'Closed' else 'FAIL'} #{incident['properties']['incidentNumber']} {status}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
