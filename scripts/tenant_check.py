"""What the live tenant checks share (D33, D34): kubectl, one result line, waiting, a port-forward, a connection
probe from inside a pod, and the run itself (refuse a cluster that isn't answering, write evidence only from one
that still is, D21). check_triage.py (M3) keeps its own copies; the voice and meetings checks use these.
"""

import contextlib
import datetime
import json
import socket
import subprocess
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import cluster_ready

CONNECT = (
    "import socket,sys\n"
    "try:\n socket.create_connection((sys.argv[1], int(sys.argv[2])), timeout=3).close(); print('open')\n"
    "except OSError: print('closed')"
)


def kubectl(context: str | None, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    base = ["kubectl", *(["--context", context] if context else [])]
    return subprocess.run([*base, *args], capture_output=True, text=True, check=False, input=stdin)


def line(ok: bool, what: str, expected: str, seen: str) -> str:
    return f"{'OK  ' if ok else 'FAIL'} {what}: expected {expected}, seen {seen}"


def wait_for(predicate: Callable[[], bool], timeout: float, step: float = 2.0) -> float | None:
    """Seconds until predicate() was true, or None after timeout."""
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        if predicate():
            return time.monotonic() - start
        time.sleep(step)
    return None


def available(context: str | None, namespace: str, name: str) -> str:
    out = kubectl(context, "-n", namespace, "get", "deploy", name, "-o", "json")
    if out.returncode != 0:
        return "missing"
    status = json.loads(out.stdout).get("status", {})
    return f"{status.get('availableReplicas', 0)}/{status.get('replicas', 0)}"


def replicas(context: str | None, namespace: str, name: str) -> int:
    out = kubectl(context, "-n", namespace, "get", "deploy", name, "-o", "jsonpath={.status.replicas}")
    return int(out.stdout or 0) if out.returncode == 0 else -1


def jobs_succeeded(context: str | None, namespace: str, component: str) -> list[tuple[str, int]]:
    """(name, succeeded) for the namespace's Jobs with app.kubernetes.io/component=<component>."""
    out = kubectl(
        context, "-n", namespace, "get", "jobs", "-l", f"app.kubernetes.io/component={component}", "-o", "json"
    )
    if out.returncode != 0:
        return []
    return [(j["metadata"]["name"], j.get("status", {}).get("succeeded", 0)) for j in json.loads(out.stdout)["items"]]


def running_digests(context: str | None, namespace: str) -> set[str]:
    """The digests the node runs for the namespace's running pods (containerStatuses' imageID, init containers too):
    what was pulled, whatever name the runtime reports."""
    out = kubectl(context, "-n", namespace, "get", "pods", "--field-selector=status.phase=Running", "-o", "json")
    found: set[str] = set()
    for pod in json.loads(out.stdout)["items"] if out.returncode == 0 else []:
        for status in pod["status"].get("containerStatuses", []) + pod["status"].get("initContainerStatuses", []):
            if "@sha256:" in status.get("imageID", ""):
                found.add(status["imageID"].rsplit("@", 1)[1])
    return found


def digest_lines(context: str | None, namespace: str, refs: list[str]) -> list[str]:
    """One line per pinned image (the node runs its digest), and one that nothing else runs (D29, D30)."""
    running = running_digests(context, namespace)
    pinned = {ref.split("@")[1]: ref.split("@")[0] for ref in refs}
    lines = [
        line(
            digest in running,
            f"tenant runs {no_at(repository)}",
            f"the pinned {digest[:19]}",
            "running" if digest in running else "not running",
        )
        for digest, repository in sorted(pinned.items(), key=lambda item: item[1])
    ]
    other = sorted(d[:19] for d in running - set(pinned))
    lines.append(line(not other, "tenant runs no image it didn't pin", "none", ", ".join(other) or "none"))
    return lines


def scaled_object_ready(context: str | None, namespace: str, name: str) -> str:
    out = kubectl(context, "-n", namespace, "get", "scaledobject", name, "-o", "json")
    if out.returncode != 0:
        return "missing"
    conditions = {c["type"]: c["status"] for c in json.loads(out.stdout).get("status", {}).get("conditions", [])}
    return conditions.get("Ready", "missing")


def first_pod(context: str | None, namespace: str, component: str) -> str:
    out = kubectl(
        context, "-n", namespace, "get", "pods", "-l", f"app.kubernetes.io/component={component}", "-o", "name"
    )
    return out.stdout.split()[0] if out.stdout.split() else ""


def probe(context: str | None, namespace: str, pod: str, container: str, host: str, port: int) -> str:
    """'open' or 'closed': a TCP connection from inside the pod (its network policies apply), 3 s timeout."""
    seen = kubectl(
        context, "-n", namespace, "exec", pod, "-c", container, "--", "python3", "-c", CONNECT, host, str(port)
    )
    return seen.stdout.strip() or "error"


def service_ip(context: str | None, namespace: str, name: str) -> str:
    return kubectl(context, "-n", namespace, "get", "svc", name, "-o", "jsonpath={.spec.clusterIP}").stdout.strip()


@contextlib.contextmanager
def port_forward(context: str | None, namespace: str, target: str, local: int, remote: int) -> Iterator[bool]:
    """kubectl port-forward for the block (not subject to network policies: it enters the pod's network itself);
    yields whether it listened within 20 s."""
    command = ["kubectl", *(["--context", context] if context else [])]
    command += ["-n", namespace, "port-forward", target, f"{local}:{remote}"]
    forward = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def listening() -> bool:
        try:
            socket.create_connection(("127.0.0.1", local), timeout=1).close()
            return True
        except OSError:
            return False

    try:
        yield wait_for(listening, 20, 0.5) is not None
    finally:
        forward.terminate()
        forward.wait(timeout=10)


def no_at(text: str) -> str:
    """Evidence carries no `@` (the masking check): an image reference is written <repository> <digest>."""
    return text.replace("@", " ")


def run(sections: dict, context: str | None, only: str | None, evidence: Path | None) -> int:
    """Run the sections in order, print and collect their lines, write the evidence (D21). Exit code as main's."""
    if refusal := cluster_ready.refuse_start(kubectl, context):
        print(refusal)
        return 2
    current = kubectl(context, "config", "current-context").stdout.strip()
    lines = [f"date: {datetime.datetime.now(datetime.UTC):%Y-%m-%dT%H:%MZ}", f"context: {context or current}"]
    for name in [only] if only else list(sections):
        try:
            section = sections[name](context)
        except (OSError, ValueError, KeyError) as error:  # an unexpected answer: a FAIL, not a crash
            section = [line(False, f"{name} section", "completed", f"{type(error).__name__}: {str(error)[:120]}")]
        lines += section
        print("\n".join(section), flush=True)
    checks = [entry for entry in lines if entry.startswith(("OK", "FAIL"))]
    failures = sum(entry.startswith("FAIL") for entry in checks)
    summary = (
        f"{len(checks) - failures}/{len(checks)} checks as expected"
        if not failures
        else f"FAIL {failures} of {len(checks)}"
    )
    lines.append(summary)
    print(summary)
    if refusal := cluster_ready.refuse_evidence(kubectl, context):
        print(refusal)
        return 2
    if evidence:
        evidence.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"wrote {evidence}")
    return 1 if failures else 0
