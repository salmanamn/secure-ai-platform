"""The live checks of M4 (D33, D34), offline: what they probe, what they send, and that evidence carries no `@`."""

import ipaddress
import subprocess

import check_meetings
import check_voice
import pytest
import render_tenants
import tenant_check
from test_policy import RULES

NETPOL = next(r for r in RULES if r.kind == "K8sPlatformTenantNetworkPolicy").constraint["spec"]["parameters"]


class Kubectl:
    """Records kubectl calls and answers each with a fixed result."""

    def __init__(self, answers: dict[str, str]):
        self.answers, self.calls = answers, []

    def __call__(self, context, *args, stdin=None):
        self.calls.append(args)
        for needle, out in self.answers.items():
            if needle in " ".join(args):
                return subprocess.CompletedProcess(args, 0, out, "")
        return subprocess.CompletedProcess(args, 0, "", "")


def test_voice_probes_its_neighbours_and_the_registry(monkeypatch):
    fake = Kubectl({"component=gateway": "pod/gateway-1", "component=stt": "pod/stt-1", "exec": "closed"})
    monkeypatch.setattr(tenant_check, "kubectl", fake)
    lines = check_voice.check_network(None)
    probed = {call[-2] + ":" + call[-1] for call in fake.calls if "exec" in call}
    assert {"192.168.58.90:5000", "1.1.1.1:443", "192.168.58.113:10000", "stt:8000", "tts:8000"} <= probed
    assert sum(line.startswith("FAIL") for line in lines) == 3  # the three that must be open answered closed


def test_meetings_probes_reach_its_range_only():
    lab = render_tenants.load_releases()["meetings"]["lab"]
    ranges = [ipaddress.ip_network(c) for c in NETPOL["egressCIDRs"]["meetings"]]
    assert all(any(ipaddress.ip_address(a) in r for r in ranges) for a in lab.values())
    assert not any(ipaddress.ip_address("192.168.58.101") in r for r in ranges)  # triage's Service Bus: closed


def test_the_turn_is_sent_as_the_gateway_reads_it():
    body, content_type = check_voice.multipart("file", "question.wav", b"RIFF....WAVE", "audio/wav")
    boundary = content_type.split("boundary=")[1]
    assert content_type.startswith("multipart/form-data; boundary=")
    assert body.startswith(f"--{boundary}\r\n".encode()) and body.endswith(f"\r\n--{boundary}--\r\n".encode())
    assert b'name="file"; filename="question.wav"' in body and b"RIFF....WAVE" in body
    assert check_voice.is_wav(b"RIFF\x00\x00\x00\x00WAVEfmt ") and not check_voice.is_wav(b"{}")


def test_the_upload_is_the_tenant_s_own_client(monkeypatch, tmp_path):
    seen = {}

    def fake_run(command, cwd, **kwargs):
        seen.update(command=command, cwd=cwd, env=kwargs["env"])
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(check_meetings.subprocess, "run", fake_run)
    monkeypatch.setenv("RecordingsStorage", "BlobEndpoint=http://192.168.58.113:10000/x")
    check_meetings.upload(tmp_path / "M02.wav", "p7-m02-120000")
    assert seen["command"][:4] == ["uv", "run", "python", "scripts/upload_meeting.py"]
    assert seen["command"][-4:] == ["--id", "p7-m02-120000", "--expect", "M02"]
    assert seen["cwd"] == check_meetings.TENANT_REPO
    assert "RecordingsStorage" not in seen["env"]  # Azurite on the laptop's published port, its default


@pytest.mark.parametrize("text", ["192.168.58.90:5000/voice-stt@sha256:abc", "heard: something@odd", "no at sign"])
def test_evidence_text_has_no_at(text):
    assert "@" not in tenant_check.no_at(text)


def test_a_run_writes_no_evidence_from_a_cluster_that_stopped(monkeypatch, tmp_path):
    answers = iter(["ok", "ok"])
    calls = []

    def fake(context, *args, stdin=None):
        calls.append(args)
        if args[:2] == ("get", "--raw"):
            value = next(answers, "")
            return subprocess.CompletedProcess(args, 0 if value else 1, value, "" if value else "refused")
        return subprocess.CompletedProcess(args, 0, "aiplat", "")

    monkeypatch.setattr(tenant_check, "kubectl", fake)
    evidence = tmp_path / "e.txt"
    sections = {"one": lambda context: [tenant_check.line(True, "a", "b", "b")]}
    assert tenant_check.run(sections, None, None, evidence) == 0 and evidence.read_text().count("OK") == 1
    evidence.unlink()
    answers = iter(["ok"])  # ready at the start, gone at the end
    assert tenant_check.run(sections, None, None, evidence) == 2 and not evidence.exists()


def test_digests_are_read_from_what_the_node_runs(monkeypatch):
    pods = {
        "items": [
            {
                "status": {
                    "containerStatuses": [
                        {"image": "whatever:tag", "imageID": "192.168.58.90:5000/a@sha256:" + "1" * 64}
                    ],
                    "initContainerStatuses": [{"image": "x", "imageID": "192.168.58.90:5000/b@sha256:" + "2" * 64}],
                }
            }
        ]
    }
    import json

    monkeypatch.setattr(tenant_check, "kubectl", Kubectl({"get pods": json.dumps(pods)}))
    refs = ["192.168.58.90:5000/a@sha256:" + "1" * 64]
    lines = tenant_check.digest_lines(None, "voice", refs)
    assert lines[0].startswith("OK   tenant runs 192.168.58.90:5000/a")
    assert lines[1].startswith("FAIL tenant runs no image it didn't pin") and "sha256:22222222222" in lines[1]
    assert not any("@" in line for line in lines)
