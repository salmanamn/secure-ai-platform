"""The meetings tenant on the laptop cluster, end to end (D34): KEDA's queue, the pods, their network, a meeting.

uv run python scripts/check_meetings.py --recording PATH [--context NAME] [--only SECTION] [--evidence FILE]

Needs: the release applied (`./scripts/platform.sh tenant meetings`), meeting-summarizer's emulators on minikube's
network (its docker-compose.cluster.yml), its stores initialised in database meetings-p7, its Event Grid stub on
the laptop with emulators/eventgrid/cluster.json, and a synthetic recording (its make_meeting.py M02).
Sections:
- keda      the ClusterTriggerAuthentication meetings-queue; KEDA may read Secrets in keda, not in meetings (D22)
- tenant    the models Job succeeded; meetings-http and the lab LLM available; the ScaledObject ready; the worker at
            0 replicas; every running container on the pinned digest from the platform registry (D29)
- network   from a meetings-http pod: Azurite and Cosmos open; the internet, the platform registry, the triage
            range, the voice gateway and the API server closed
- e2e       the recording uploaded with the tenant's own client (manifest last, its D15) -> the stub writes the
            BlobCreated event into `meeting-events` -> KEDA scales the worker from 0 -> Whisper tiny + the fake LLM
            -> the job record `summarised` (GET /api/meetings/<id> through port-forward, with the host key) -> the
            worker back to 0 after the cooldown
Exit 1 on any FAIL; exit 2, nothing written, when the API server isn't answering (D21). Evidence: ids, stages,
counts and timings; no `@`.
"""

import argparse
import base64
import datetime
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import render_tenants
import tenant_check as t

NS = "meetings"
PORT = 17072
TENANT_REPO = Path(os.environ.get("MEETINGS_REPO", Path.home() / "projects" / "meeting-summarizer"))


def check_keda(context: str | None) -> list[str]:
    found = t.kubectl(context, "get", "clustertriggerauthentication", "meetings-queue", "-o", "name")
    seen = "present" if found.returncode == 0 else "missing"
    lines = [t.line(found.returncode == 0, "keda ClusterTriggerAuthentication meetings-queue", "present", seen)]
    for namespace, want in (("keda", "yes"), (NS, "no")):
        out = t.kubectl(
            context,
            "auth",
            "can-i",
            "get",
            "secrets",
            "-n",
            namespace,
            "--as",
            "system:serviceaccount:keda:keda-operator",
        )
        seen = out.stdout.strip() or "error"
        lines.append(t.line(seen == want, f"keda operator get secrets in {namespace}", want, seen))
    return lines


def check_tenant(context: str | None) -> list[str]:
    jobs = t.jobs_succeeded(context, NS, "models")
    seen = ", ".join(f"{n} {s}" for n, s in jobs) or "none"
    lines = [t.line(any(s >= 1 for _, s in jobs), "tenant models Job succeeded", "1 succeeded", seen)]
    for name in ("meetings-http", "meetings-lab-llm"):
        seen = t.available(context, NS, name)
        lines.append(t.line(seen == "1/1", f"tenant {name} available", "1/1", seen))
    ready = t.scaled_object_ready(context, NS, "meetings-worker")
    lines.append(t.line(ready == "True", "tenant ScaledObject meetings-worker ready", "True", ready))
    waited = t.wait_for(lambda: t.replicas(context, NS, "meetings-worker") == 0, 180)
    seen = (
        f"0 after {waited:.0f} s" if waited is not None else f"{t.replicas(context, NS, 'meetings-worker')} after 180 s"
    )
    lines.append(t.line(waited is not None, "tenant worker at zero while the queue is empty", "0 replicas", seen))
    lines += t.digest_lines(context, NS, render_tenants.image_refs(render_tenants.load_releases()[NS]))
    return lines


def check_network(context: str | None) -> list[str]:
    pod = t.first_pod(context, NS, "http")
    if not pod:
        return [t.line(False, "network", "a meetings-http pod", "none")]
    api = t.service_ip(context, "default", "kubernetes")
    voice = t.service_ip(context, "voice", "gateway") or "10.96.0.251"
    flows = [
        ("Azurite blob 192.168.58.113:10000", "192.168.58.113", 10000, "open"),
        ("Azurite queue 192.168.58.113:10001", "192.168.58.113", 10001, "open"),
        ("Cosmos 192.168.58.114:8081", "192.168.58.114", 8081, "open"),
        ("Cosmos explorer 192.168.58.114:1234 (port not listed)", "192.168.58.114", 1234, "closed"),
        ("internet 1.1.1.1:443 (only the models Job may)", "1.1.1.1", 443, "closed"),
        ("platform registry 192.168.58.90:5000", "192.168.58.90", 5000, "closed"),
        ("triage's Service Bus 192.168.58.101:5672", "192.168.58.101", 5672, "closed"),
        ("voice gateway:8080", voice, 8080, "closed"),
        ("kube-api:443", api, 443, "closed"),
    ]
    lines = []
    for label, host, port, want in flows:
        got = t.probe(context, NS, pod, "functions", host, port)
        lines.append(t.line(got == want, f"network meetings-http -> {label}", want, got))
    return lines


def host_key(context: str | None) -> str:
    out = t.kubectl(
        context, "-n", NS, "get", "secret", "meetings-function-keys", "-o", "jsonpath={.data.host\\.function\\.default}"
    )
    return base64.b64decode(out.stdout).decode() if out.returncode == 0 and out.stdout else ""


def job(key: str, meeting_id: str) -> dict:
    request = urllib.request.Request(
        f"http://127.0.0.1:{PORT}/api/meetings/{meeting_id}", headers={"x-functions-key": key}
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310 - the port-forward
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        return {"stage": f"HTTP {error.code}"}
    except (OSError, ValueError):
        return {"stage": "no answer"}


def upload(recording: Path, meeting_id: str) -> subprocess.CompletedProcess:
    """The tenant's own uploader (its D15: the recording first, meeting.json last), against Azurite's published
    port on the laptop. Its local settings point there by default."""
    command = [
        "uv",
        "run",
        "python",
        "scripts/upload_meeting.py",
        str(recording),
        "--id",
        meeting_id,
        "--expect",
        "M02",
    ]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("RecordingsStorage", "VIRTUAL_ENV"))}
    return subprocess.run(command, cwd=TENANT_REPO, capture_output=True, text=True, check=False, env=env)


def worker_logs(context: str | None) -> str:
    out = t.kubectl(
        context, "-n", NS, "logs", "-l", "app.kubernetes.io/component=worker", "--tail=-1", "--prefix=false"
    )
    return out.stdout


def check_e2e(context: str | None, recording: Path) -> list[str]:
    key = host_key(context)
    if not key:
        return [t.line(False, "e2e", "the host key from meetings-function-keys", "none")]
    if not recording.is_file():
        return [t.line(False, "e2e recording", "a WAV from make_meeting.py M02", f"{recording} missing")]
    with t.port_forward(context, NS, "svc/meetings-http", PORT, 8080) as listening:
        if not listening:
            return [t.line(False, "e2e port-forward to meetings-http", "listening", "not listening after 20 s")]
        meeting_id = f"p7-m02-{datetime.datetime.now():%H%M%S}"
        start = t.replicas(context, NS, "meetings-worker")
        uploaded = upload(recording, meeting_id)
        seen = "uploaded" if uploaded.returncode == 0 else (uploaded.stderr or uploaded.stdout).strip()[-120:]
        lines = [t.line(uploaded.returncode == 0, f"e2e {meeting_id} uploaded, manifest last", "exit 0", t.no_at(seen))]
        if uploaded.returncode != 0:
            return lines
        up = t.wait_for(lambda: t.replicas(context, NS, "meetings-worker") >= 1, 120)
        seen = f"{start} -> 1 after {up:.0f} s" if up is not None else f"{start} after 120 s"
        lines.append(
            t.line(start == 0 and up is not None, "e2e keda scaled the worker up from the queue", "0 -> 1", seen)
        )
        done = t.wait_for(lambda: job(key, meeting_id).get("stage") in ("summarised", "failed"), 900, 5)
        record = job(key, meeting_id)
        logs = worker_logs(context)
        stage = record.get("stage", "none")
        seen = (
            f"{stage} after {done:.0f} s, attempts {record.get('attempts')}"
            if done is not None
            else f"{stage} after 900 s"
        )
        lines.append(t.line(stage == "summarised", f"e2e {meeting_id} job", "summarised", seen))
        summary = record.get("summary") or {}
        counts = {k: len(v) for k, v in summary.items() if isinstance(v, list)}
        lines.append(
            t.line(bool(summary), f"e2e {meeting_id} summary on the record", "a summary", json.dumps(counts) or "none")
        )
        transcribed = f"{meeting_id}: transcribed" in logs
        lines.append(
            t.line(
                transcribed,
                f"e2e {meeting_id} transcribed in the worker by Whisper",
                "its log line",
                "found" if transcribed else "not found",
            )
        )
        down = t.wait_for(lambda: t.replicas(context, NS, "meetings-worker") == 0, 300, 5)
        seen = (
            f"0 after {down:.0f} s" if down is not None else f"{t.replicas(context, NS, 'meetings-worker')} after 300 s"
        )
        lines.append(t.line(down is not None, "e2e keda scaled the worker back to zero", "0 replicas", seen))
        return lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--recording", type=Path, default=TENANT_REPO / "out" / "meetings" / "M02.wav")
    parser.add_argument("--context", help="kubectl context (default: the current one)")
    parser.add_argument("--only", choices=["keda", "tenant", "network", "e2e"], help="run one section")
    parser.add_argument("--evidence", type=Path, help="also write the result to this file")
    args = parser.parse_args()
    sections = {
        "keda": check_keda,
        "tenant": check_tenant,
        "network": check_network,
        "e2e": lambda context: check_e2e(context, args.recording),
    }
    return t.run(sections, args.context, args.only, args.evidence)


if __name__ == "__main__":
    sys.exit(main())
