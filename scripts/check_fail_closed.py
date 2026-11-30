"""Gatekeeper fails closed, and only where it should (D10, D45): the M1 check as a script, for any cluster.

uv run python scripts/check_fail_closed.py [--context NAME] [--evidence docs/evidence/m6-fail-closed.txt]

1. With two or more controller replicas (AKS, D45): one pod is deleted and a compliant pod is sent five times
   (server dry run) while it is replaced: the other replica must admit every one.
2. The controller is scaled to 0. Then, by server dry run: a compliant pod in a tenant namespace must fail
   ("failed calling webhook"), while a pod in kube-system and in keda (both skipped by the webhook) and a ClusterRole
   (not a kind the webhook sees) must be admitted.
3. The controller is scaled back to its replicas (always, also after an error) and must admit a compliant pod and
   deny a non-compliant one by its own constraint again.

Every line: OK or FAIL, what, expected, seen. Exit 1 on any FAIL; exit 2, with no evidence written, when the API server
is not ready before the run or stopped answering during it (D21). Evidence names objects and namespaces only.
"""

import argparse
import datetime
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import cluster_ready
import yaml

ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "policy" / "gatekeeper" / "rules"
COMPLIANT = RULES / "no-sa-token" / "cases" / "allowed-false.yaml"  # a pod in triage that meets every rule
NONCOMPLIANT = RULES / "no-sa-token" / "cases" / "disallowed-missing.yaml"
KUBE_SYSTEM = RULES / "allowed-images" / "cases" / "allowed-excluded-namespace.yaml"
NAMESPACE = "gatekeeper-system"
DEPLOYMENT = "gatekeeper-controller-manager"
CLUSTER_ROLE = {
    "apiVersion": "rbac.authorization.k8s.io/v1",
    "kind": "ClusterRole",
    "metadata": {"name": "fail-closed-probe"},
    "rules": [],
}

Kubectl = Callable[..., subprocess.CompletedProcess]


def kubectl(context: str | None, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    base = ["kubectl", *(["--context", context] if context else [])]
    return subprocess.run([*base, *args], capture_output=True, text=True, check=False, input=stdin)


def line(ok: bool, what: str, expected: str, seen: str) -> str:
    return f"{'OK  ' if ok else 'FAIL'} {what}: expected {expected}, seen {seen}"


def in_namespace(path: Path, namespace: str) -> str:
    """The case's object, moved to another namespace."""
    obj = yaml.safe_load(path.read_text(encoding="utf-8"))
    obj["metadata"]["namespace"] = namespace
    return yaml.safe_dump(obj)


def dry_run(run: Kubectl, context: str | None, manifest: str) -> tuple[int, str]:
    result = run(context, "apply", "--dry-run=server", "-f", "-", stdin=manifest)
    return result.returncode, result.stdout + result.stderr


def verdict(returncode: int, output: str) -> str:
    """What happened to a dry run, in the words the lines use."""
    if returncode == 0:
        return "admitted"
    if "failed calling webhook" in output:
        return "failed calling webhook"
    if "[platform-no-sa-token]" in output:
        return "denied by platform-no-sa-token"
    return "denied for another reason"


def replicas(run: Kubectl, context: str | None) -> tuple[int, int]:
    result = run(
        context, "-n", NAMESPACE, "get", "deploy", DEPLOYMENT, "-o", "jsonpath={.spec.replicas} {.status.readyReplicas}"
    )
    want, _, ready = result.stdout.strip().partition(" ")
    return int(want or 0), int(ready or 0)


def pods(run: Kubectl, context: str | None) -> list[str]:
    selector = run(
        context,
        "-n",
        NAMESPACE,
        "get",
        "deploy",
        DEPLOYMENT,
        "-o",
        "go-template={{range $k, $v := .spec.selector.matchLabels}}{{$k}}={{$v}},{{end}}",
    ).stdout.strip(",")
    names = run(context, "-n", NAMESPACE, "get", "pods", "-l", selector, "-o", "name").stdout.split()
    return [n.removeprefix("pod/") for n in names]


def wait(
    condition: Callable[[], bool], seconds: int, step: float = 2.0, sleep: Callable[[float], None] = time.sleep
) -> bool:
    for _ in range(int(seconds / step)):
        if condition():
            return True
        sleep(step)
    return condition()


def one_replica_down(run: Kubectl, context: str | None, sleep: Callable[[float], None] = time.sleep) -> list[str]:
    names = pods(run, context)
    run(context, "-n", NAMESPACE, "delete", "pod", names[0], "--wait=false")
    sleep(2)
    seen = []
    for _ in range(5):
        seen.append(verdict(*dry_run(run, context, COMPLIANT.read_text(encoding="utf-8"))))
        sleep(1)
    admitted = seen.count("admitted")
    lines = [
        line(
            admitted == 5,
            "one of the controller pods deleted, compliant pod in triage",
            "5/5 admitted",
            f"{admitted}/5 admitted",
        )
    ]
    rolled = run(context, "-n", NAMESPACE, "rollout", "status", f"deploy/{DEPLOYMENT}", "--timeout=180s")
    lines.append(
        line(
            rolled.returncode == 0,
            "controller replaced",
            "rollout complete",
            "rollout complete" if rolled.returncode == 0 else "not complete",
        )
    )
    return lines


def scaled_to_zero(run: Kubectl, context: str | None, sleep: Callable[[float], None] = time.sleep) -> list[str]:
    run(context, "-n", NAMESPACE, "scale", f"deploy/{DEPLOYMENT}", "--replicas=0")
    gone = wait(lambda: not pods(run, context), 120, sleep=sleep)
    lines = [line(gone, "controller scaled to 0", "no controller pod", "none" if gone else "pods still running")]
    checks = (
        ("compliant pod in triage", COMPLIANT.read_text(encoding="utf-8"), "failed calling webhook"),
        ("pod in kube-system", KUBE_SYSTEM.read_text(encoding="utf-8"), "admitted"),
        ("pod in keda", in_namespace(COMPLIANT, "keda"), "admitted"),
        ("cluster-scoped ClusterRole", yaml.safe_dump(CLUSTER_ROLE), "admitted"),
    )
    for what, manifest, want in checks:
        seen = verdict(*dry_run(run, context, manifest))
        lines.append(line(seen == want, f"controller down, {what}", want, seen))
    return lines


def restore(run: Kubectl, context: str | None, count: int, sleep: Callable[[float], None] = time.sleep) -> list[str]:
    run(context, "-n", NAMESPACE, "scale", f"deploy/{DEPLOYMENT}", f"--replicas={count}")
    rolled = run(context, "-n", NAMESPACE, "rollout", "status", f"deploy/{DEPLOYMENT}", "--timeout=180s")
    want, ready = replicas(run, context)
    lines = [
        line(
            rolled.returncode == 0 and ready == count,
            "controller scaled back",
            f"{count}/{count} ready",
            f"{ready}/{want} ready",
        )
    ]
    for what, path, expected in (
        ("compliant pod in triage", COMPLIANT, "admitted"),
        ("pod without automountServiceAccountToken in triage", NONCOMPLIANT, "denied by platform-no-sa-token"),
    ):
        seen = "failed calling webhook"
        for _ in range(15):  # the webhook's endpoints follow the pods by a few seconds
            seen = verdict(*dry_run(run, context, path.read_text(encoding="utf-8")))
            if seen != "failed calling webhook":
                break
            sleep(2)
        lines.append(line(seen == expected, f"controller back, {what}", expected, seen))
    return lines


def run_checks(run: Kubectl, context: str | None, sleep: Callable[[float], None] = time.sleep) -> list[str]:
    count, ready = replicas(run, context)
    lines = [
        line(
            count >= 1 and ready == count,
            "controller before the check",
            f"{count}/{count} ready",
            f"{ready}/{count} ready",
        )
    ]
    if count < 1 or ready != count:
        return lines
    try:
        if count >= 2:
            lines += one_replica_down(run, context, sleep)
        lines += scaled_to_zero(run, context, sleep)
    finally:
        lines += restore(run, context, count, sleep)
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--context", help="kubectl context (default: the current one)")
    parser.add_argument("--evidence", type=Path, help="also write the result to this file")
    args = parser.parse_args()
    if refusal := cluster_ready.refuse_start(kubectl, args.context):
        print(refusal)
        return 2
    current = kubectl(args.context, "config", "current-context").stdout.strip()
    lines = [f"date: {datetime.datetime.now(datetime.UTC):%Y-%m-%dT%H:%MZ}", f"context: {args.context or current}"]
    lines += run_checks(kubectl, args.context)
    checks = [entry for entry in lines if entry.startswith(("OK", "FAIL"))]
    failures = sum(entry.startswith("FAIL") for entry in checks)
    lines.append(
        f"{len(checks) - failures}/{len(checks)} checks as expected"
        if not failures
        else f"FAIL {failures} of {len(checks)}"
    )
    print("\n".join(lines))
    if refusal := cluster_ready.refuse_evidence(kubectl, args.context):
        print(refusal)
        return 2
    if args.evidence:
        args.evidence.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"wrote {args.evidence}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
