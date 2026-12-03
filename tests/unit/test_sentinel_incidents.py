"""scripts/sentinel_incidents.py against a fake `az`: which incidents it picks, and what it sends to close them."""

import json
import sys

import pytest
import sentinel_incidents as si


def incident(number, title, created, status="New"):
    return {
        "name": f"guid-{number}",
        "etag": f'"etag-{number}"',
        "properties": {
            "incidentNumber": number,
            "title": title,
            "createdTimeUtc": created,
            "severity": "High",
            "status": status,
        },
    }


PAGES = [
    {
        "value": [
            incident(
                7, "SLZ-010 Federated credential added to or removed from a managed identity", "2026-11-28T20:01:00Z"
            ),
            incident(5, "SLZ-001 Role assignment changed outside CI", "2026-11-28T19:58:00Z"),
        ],
        "nextLink": "page2",
    },
    {
        "value": [
            incident(3, "SLZ-001 Role assignment changed outside CI", "2026-11-20T02:08:00Z"),
            incident(9, "SLZ-009 Keys listed outside CI", "2026-11-29T10:00:00Z"),
            incident(11, "SLZ-0010 lookalike", "2026-11-29T10:00:00Z"),
        ]
    },
]


class FakeAz:
    def __init__(self):
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        if args[0] == "account":
            return "sub-id\n"
        if args[:3] == ("rest", "--method", "get"):
            return json.dumps(PAGES[0] if "page2" not in args[4] else PAGES[1])
        if args[:3] == ("rest", "--method", "post"):
            number = args[4].split("/entities")[0].split("guid-")[-1]
            return json.dumps(
                {
                    "entities": [
                        {"kind": "AzureResource", "properties": {"friendlyName": f"id-aiplat-azure-{number}"}},
                        {"kind": "Account", "properties": {"friendlyName": "someone@example.com"}},
                        {"kind": "Ip", "properties": {}},
                    ]
                }
            )
        if args[:3] == ("rest", "--method", "put"):
            body = json.loads(args[-1])
            return json.dumps({"properties": {"status": body["properties"]["status"]}})
        raise AssertionError(args)


def run(monkeypatch, *argv):
    fake = FakeAz()
    monkeypatch.setattr(sys, "argv", ["sentinel_incidents.py", *argv])
    assert si.main(fake) == 0
    return fake


def test_lists_only_the_rules_and_dates_asked(monkeypatch, capsys):
    fake = run(monkeypatch, "--since", "2026-11-28")
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("#5 2026-11-28T19:58Z High")
    assert out[1].startswith("#7 ")
    assert out[-1] == "2 open incident(s) of SLZ-001,SLZ-010 since 2026-11-28"
    assert not any(c[:3] == ("rest", "--method", "put") for c in fake.calls)  # listing changes nothing
    assert "status ne 'Closed'" in fake.calls[1][4]


def test_close_sends_benign_with_etag(monkeypatch, capsys):
    fake = run(monkeypatch, "--since", "2026-11-28", "--close", "D27 bootstrap apply")
    puts = [c for c in fake.calls if c[:3] == ("rest", "--method", "put")]
    assert [p[4].split("/")[-1].split("?")[0] for p in puts] == ["guid-5", "guid-7"]
    body = json.loads(puts[0][-1])
    assert body["etag"] == '"etag-5"'
    assert body["properties"]["classification"] == "BenignPositive"
    assert body["properties"]["classificationReason"] == "SuspiciousButExpected"
    assert body["properties"]["classificationComment"] == "D27 bootstrap apply"
    assert capsys.readouterr().out.count("Closed") == 2


def test_entities_are_listed_under_each_incident_without_an_at(monkeypatch, capsys):
    fake = run(monkeypatch, "--since", "2026-11-28", "--entities")
    out = capsys.readouterr().out.splitlines()
    assert out[:4] == [out[0], "  AzureResource id-aiplat-azure-5", "  Account (an account name)", "  Ip (no name)"]
    assert out[4].startswith("#7 ") and out[5] == "  AzureResource id-aiplat-azure-7"
    assert "@" not in "\n".join(out)
    posts = [c for c in fake.calls if c[:3] == ("rest", "--method", "post")]
    assert [p[4].split("?")[0].split("/")[-2:] for p in posts] == [["guid-5", "entities"], ["guid-7", "entities"]]
    assert not any(c[:3] == ("rest", "--method", "put") for c in fake.calls)  # listing changes nothing


def test_az_failure_stops(monkeypatch):
    def broken(*args):
        raise SystemExit("FAIL az rest: forbidden")

    monkeypatch.setattr(sys, "argv", ["sentinel_incidents.py", "--since", "2026-11-28"])
    with pytest.raises(SystemExit, match="forbidden"):
        si.main(broken)
