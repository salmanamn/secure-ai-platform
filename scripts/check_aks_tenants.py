"""The tenants on AKS, end to end (M7, D47): identities, their pods, and each tenant through its real services.

uv run python scripts/check_aks_tenants.py [--context NAME] [--only SECTION] [--evidence FILE]

Needs the tenants' evening applied (`aks.sh stack accounts keys tenant seed`), meeting-summarizer's M02 recording
next to this repo (its make_meeting.py), and your az sign-in. Sections:
- identity   KEDA's operator runs with its workload identity (the token file in its environment); each tenant's
             service account carries its identity's client id
- triage     the http, stub and Mailpit deployments available; the ScaledObject ready on Service Bus; the worker
             at 0; read-only roots; the identity's token file and every host key file in the http pod; then e2e:
             Project 3's E02, E03, E14 submitted through port-forward with a host key read from the pod -> KEDA
             scales the worker -> each triaged by gpt-5.4-mini (with the knowledge base) -> one [HIGH], one [REVIEW],
             no email for E03 in Mailpit's API (port-forward) -> back to 0 (check_triage's e2e, unchanged)
- meetings   the models Job succeeded (Hugging Face by name), the http deployment available, the ScaledObject ready on
             the storage queue, the worker at 0, read-only roots, the token file and the key files; then e2e: M02
             uploaded from inside the http pod (the account refuses the laptop) -> Event Grid -> the queue -> KEDA ->
             Whisper + gpt-5.4-mini -> `summarised` through the status API -> back to 0 (check_meetings' e2e)
- voice      the gateway, stt and tts available and the gateway's token file; then e2e (check_voice's: a spoken
             question, Azure OpenAI's answer, spoken back)
- refused    from the laptop: the meetings account's blob endpoint answers AuthorizationFailure, the storage firewall's
             refusal ("selected networks" with none selected, D40), not a missing permission
Exit 1 on any FAIL; exit 2, nothing written, when the API server isn't answering (D21). Evidence: names of
deployments, ids, stages, counts and timings; no `@`, no key, no account name.
"""

import argparse
import datetime
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import check_meetings
import check_triage
import check_voice
import tenant_check as t

ROOT = Path(__file__).resolve().parents[1]
STACK = Path.home() / ".cache" / "aiplat-aks" / "stack.json"
KEYS = "/run/secrets/functions-keys"
TOKEN_ENV = "AZURE_FEDERATED_TOKEN_FILE"  # noqa: S105 - the variable's name, set by AKS's webhook
MAILPIT_PORT = 18025
EXPECTED_KEY_FILES = {"triage": 7, "meetings": 5}


def exec_in(context: str | None, namespace: str, target: str, *command: str) -> subprocess.CompletedProcess:
    return t.kubectl(context, "-n", namespace, "exec", target, "-c", "functions", "--", *command)


def token_file(context: str | None, namespace: str, target: str, container: str = "functions") -> str:
    """AZURE_FEDERATED_TOKEN_FILE as AKS's workload identity webhook wrote it into a running pod of the deployment,
    when that pod also has the projected token for Entra ID (audience api://AzureADTokenExchange); "" otherwise.
    Read from the pod's spec, not with `kubectl exec printenv`: KEDA's operator image is distroless (no printenv)."""
    name = target.removeprefix("deploy/")
    labels = t.kubectl(context, "-n", namespace, "get", "deploy", name, "-o", "jsonpath={.spec.selector.matchLabels}")
    try:
        selector = ",".join(f"{k}={v}" for k, v in json.loads(labels.stdout or "{}").items())
        if not selector:
            return ""
        running = ("--field-selector=status.phase=Running", "-o", "json")
        out = t.kubectl(context, "-n", namespace, "get", "pods", "-l", selector, *running)
        pods = json.loads(out.stdout or "{}").get("items", [])
    except ValueError:
        return ""
    for pod in pods:
        volumes = pod["spec"].get("volumes", [])
        sources = [s for v in volumes for s in (v.get("projected") or {}).get("sources", [])]
        audiences = {s["serviceAccountToken"].get("audience") for s in sources if "serviceAccountToken" in s}
        for spec in pod["spec"]["containers"]:
            env = {e["name"]: e.get("value", "") for e in spec.get("env", [])}
            if spec["name"] == container and env.get(TOKEN_ENV) and "api://AzureADTokenExchange" in audiences:
                return env[TOKEN_ENV]
    return ""


def read_only(context: str | None, namespace: str, name: str) -> str:
    out = t.kubectl(
        context,
        "-n",
        namespace,
        "get",
        "deploy",
        name,
        "-o",
        "jsonpath={.spec.template.spec.containers[0].securityContext.readOnlyRootFilesystem}",
    )
    return out.stdout.strip() or "not set"


def pod_lines(context: str | None, namespace: str, available: list[str], scaled: str | None) -> list[str]:
    lines = []
    for d in available:  # available/replicas, read as check_voice and check_meetings read it
        seen = t.available(context, namespace, d)
        ready, _, want = seen.partition("/")
        ok = ready == want and ready not in ("", "0")
        lines.append(t.line(ok, f"{namespace} {d} available", "all replicas available", seen))
    if scaled:
        ready = t.scaled_object_ready(context, namespace, scaled)
        lines.append(t.line(ready == "True", f"{namespace} ScaledObject {scaled} ready", "True", ready))
        count = t.replicas(context, namespace, scaled)
        lines.append(t.line(count == 0, f"{namespace} {scaled} idle", "0 replicas", f"{count} replicas"))
    for d in [n for n in available if n.endswith("-http")] + ([scaled] if scaled else []):
        seen = read_only(context, namespace, d)
        lines.append(t.line(seen == "true", f"{namespace} {d} read-only root", "true", seen))
    return lines


def identity_lines(context: str | None, namespace: str) -> list[str]:
    target = f"deploy/{namespace}-http"
    path = token_file(context, namespace, target)
    lines = [t.line(bool(path), f"{namespace} http pod workload identity", "a token file", path or "none")]
    files = exec_in(context, namespace, target, "ls", KEYS).stdout.split()
    keys = [f for f in files if f.startswith(("host.", "functions."))]
    want = EXPECTED_KEY_FILES[namespace]
    lines.append(
        t.line(len(keys) == want, f"{namespace} host key files from the vault", f"{want} files", f"{len(keys)} files")
    )
    return lines


def aks_host_key(namespace: str):
    """The default host key, read from the CSI mount in the http pod (on AKS there is no Secret holding it)."""

    def read(context: str | None) -> str:
        out = exec_in(context, namespace, f"deploy/{namespace}-http", "cat", f"{KEYS}/host.function.default")
        return out.stdout.strip() if out.returncode == 0 else ""

    return read


def check_identity(context: str | None) -> list[str]:
    path = token_file(context, "keda", "deploy/keda-operator", "keda-operator")
    lines = [t.line(bool(path), "keda operator workload identity", "a token file", path or "none")]
    for tenant in ("triage", "voice", "meetings"):
        out = t.kubectl(
            context,
            "-n",
            tenant,
            "get",
            "serviceaccount",
            tenant,
            "-o",
            "jsonpath={.metadata.annotations.azure\\.workload\\.identity/client-id}",
        )
        seen = "annotated" if out.stdout.strip() else "no client id"
        lines.append(t.line(seen == "annotated", f"serviceaccount {tenant}/{tenant}", "annotated", seen))
    return lines


def check_triage_aks(context: str | None) -> list[str]:
    lines = pod_lines(context, "triage", ["triage-http", "triage-lab-eventgrid", "triage-lab-mailpit"], "triage-worker")
    lines += identity_lines(context, "triage")
    with t.port_forward(context, "triage", "svc/triage-lab-mailpit", MAILPIT_PORT, 8025) as listening:
        if not listening:
            return [*lines, t.line(False, "e2e port-forward to Mailpit", "listening", "not listening after 20 s")]
        check_triage.MAILPIT = f"http://127.0.0.1:{MAILPIT_PORT}/api/v1/messages"
        check_triage.host_key = aks_host_key("triage")
        return lines + check_triage.check_e2e(context)


def in_pod_upload(context: str | None):
    """check_meetings' upload, from inside the http pod: the program from scripts/aks_programs.py."""

    def upload(recording: Path, meeting_id: str) -> subprocess.CompletedProcess:
        program = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "aks_programs.py"),
                "upload",
                str(check_meetings.TENANT_REPO),
                str(recording),
                meeting_id,
                "M02",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if program.returncode != 0:
            return program
        return t.kubectl(
            context,
            "-n",
            "meetings",
            "exec",
            "-i",
            "deploy/meetings-http",
            "-c",
            "functions",
            "--",
            "python3",
            "-",
            stdin=program.stdout,
        )

    return upload


def check_meetings_aks(context: str | None, recording: Path) -> list[str]:
    lines = pod_lines(context, "meetings", ["meetings-http"], "meetings-worker")
    jobs = t.jobs_succeeded(context, "meetings", "models")
    lines.append(
        t.line(
            any(ok for _, ok in jobs),
            "meetings models Job (Hugging Face by name)",
            "succeeded",
            ", ".join(f"{n} {ok}" for n, ok in jobs) or "no Job",
        )
    )
    lines += identity_lines(context, "meetings")
    check_meetings.host_key = aks_host_key("meetings")
    check_meetings.upload = in_pod_upload(context)
    return lines + check_meetings.check_e2e(context, recording)


def check_voice_aks(context: str | None) -> list[str]:
    lines = pod_lines(context, "voice", ["gateway", "stt", "tts"], None)
    path = token_file(context, "voice", "deploy/gateway", "gateway")
    lines.append(t.line(bool(path), "voice gateway workload identity", "a token file", path or "none"))
    return lines + check_voice.check_e2e(context)


def error_code(url: str) -> str:
    """Azure Storage's x-ms-error-code for an anonymous request, or what stopped it."""
    try:
        with urllib.request.urlopen(url, timeout=10) as response:  # noqa: S310 - https, the stack's own endpoint
            return f"HTTP {response.status}"
    except urllib.error.HTTPError as error:
        code = error.headers.get("x-ms-error-code")
        if not code:  # the firewall answers itself (Microsoft-HTTPAPI): no header, the code in the XML body
            found = re.search(r"<Code>([^<]+)</Code>", error.read().decode("utf-8", "replace"))
            code = found.group(1) if found else None
        return code or f"HTTP {error.code}"
    except OSError as error:
        return type(error).__name__


def check_refused(context: str | None) -> list[str]:
    stack = json.loads(STACK.read_text(encoding="utf-8"))
    account = stack["aks-stack-storage-meetings"]
    seen = error_code(f"https://{account}.blob.core.windows.net/incoming?restype=container&comp=list")
    return [t.line(seen == "AuthorizationFailure", "laptop -> meetings blob endpoint", "AuthorizationFailure", seen)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--context", help="kubectl context (default: the current one)")
    parser.add_argument("--only", choices=["identity", "triage", "meetings", "voice", "refused"])
    parser.add_argument("--evidence", type=Path, help="also write the result to this file")
    parser.add_argument("--recording", type=Path, default=check_meetings.TENANT_REPO / "out" / "meetings" / "M02.wav")
    args = parser.parse_args()
    sections = {
        "identity": check_identity,
        "triage": check_triage_aks,
        "meetings": lambda context: check_meetings_aks(context, args.recording),
        "voice": check_voice_aks,
        "refused": check_refused,
    }
    print(f"# started {datetime.datetime.now(datetime.UTC):%H:%MZ}", flush=True)
    return t.run(sections, args.context, args.only, args.evidence)


if __name__ == "__main__":
    sys.exit(main())
