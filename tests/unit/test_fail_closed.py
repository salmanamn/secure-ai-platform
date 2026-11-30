"""scripts/check_fail_closed.py against a fake cluster: what it sends, how it reads the answers, and that it always
scales Gatekeeper back (D10, D45)."""

import subprocess

import check_fail_closed as fc
import yaml


class FakeCluster:
    """A Gatekeeper deployment whose webhook answers while at least one controller pod runs."""

    def __init__(self, count: int, fail_on_scale_zero: bool = False):
        self.count = count
        self.running = count
        self.calls: list[tuple[str, ...]] = []
        self.fail_on_scale_zero = fail_on_scale_zero

    def __call__(self, context, *args, stdin=None):
        self.calls.append(args)
        out, code = "", 0
        if args[:4] == ("-n", fc.NAMESPACE, "get", "deploy") and "jsonpath" in args[-1]:
            out = f"{self.count} {self.running}" if self.running else f"{self.count}"
        elif args[:4] == ("-n", fc.NAMESPACE, "get", "deploy"):
            out = "control-plane=controller-manager,"
        elif args[:4] == ("-n", fc.NAMESPACE, "get", "pods"):
            out = "\n".join(f"pod/gk-{i}" for i in range(self.running))
        elif args[:3] == ("-n", fc.NAMESPACE, "scale"):
            self.count = int(args[-1].split("=")[1])
            self.running = self.count
            if self.count == 0 and self.fail_on_scale_zero:
                raise RuntimeError("connection lost")
        elif args[:3] == ("-n", fc.NAMESPACE, "delete"):
            pass  # the other replica keeps answering; the deployment replaces the pod
        elif args[0] == "apply":
            obj = yaml.safe_load(stdin)
            namespace = obj["metadata"].get("namespace")
            if obj["kind"] == "ClusterRole" or namespace in ("kube-system", "keda"):
                out = "created (server dry run)"
            elif not self.running:
                out, code = 'Internal error: failed calling webhook "validation.gatekeeper.sh"', 1
            elif "automountServiceAccountToken" not in obj["spec"]:
                out, code = "denied the request: [platform-no-sa-token] mounts a token", 1
            else:
                out = "created (server dry run)"
        return subprocess.CompletedProcess(args, code, out, "")


def no_sleep(_seconds: float) -> None:
    return None


def test_two_replicas_every_check_as_expected():
    cluster = FakeCluster(2)
    lines = fc.run_checks(cluster, None, no_sleep)
    assert [entry for entry in lines if entry.startswith("FAIL")] == []
    assert len(lines) == 11  # before, one down (2), scaled to 0 (1 + 4), back (1 + 2)
    assert cluster.count == 2


def test_one_replica_skips_the_rolling_check():
    lines = fc.run_checks(FakeCluster(1), None, no_sleep)
    assert len(lines) == 9  # before, scaled to 0 (1 + 4), back (1 + 2)
    assert not any("one of the controller pods" in entry for entry in lines)


def test_scaled_back_even_when_a_check_breaks():
    cluster = FakeCluster(2, fail_on_scale_zero=True)
    try:
        fc.run_checks(cluster, None, no_sleep)
    except RuntimeError:
        pass
    assert ("-n", fc.NAMESPACE, "scale", f"deploy/{fc.DEPLOYMENT}", "--replicas=2") in cluster.calls
    assert cluster.count == 2


def test_an_open_webhook_is_reported():
    """A webhook that admits with the controller down (fail open) must turn the tenant line red."""

    class FailOpen(FakeCluster):
        def __call__(self, context, *args, stdin=None):
            if args[0] == "apply" and not self.running:
                return subprocess.CompletedProcess(args, 0, "created (server dry run)", "")
            return super().__call__(context, *args, stdin=stdin)

    lines = fc.run_checks(FailOpen(2), None, no_sleep)
    assert any(entry.startswith("FAIL controller down, compliant pod in triage") for entry in lines)


def test_verdicts():
    assert fc.verdict(0, "pod/x created (server dry run)") == "admitted"
    assert fc.verdict(1, 'failed calling webhook "validation.gatekeeper.sh"') == "failed calling webhook"
    assert fc.verdict(1, "[platform-no-sa-token] x") == "denied by platform-no-sa-token"
    assert fc.verdict(1, "forbidden") == "denied for another reason"


def test_the_cases_it_sends_are_the_policys_own():
    assert yaml.safe_load(fc.COMPLIANT.read_text())["metadata"]["namespace"] == "triage"
    assert yaml.safe_load(fc.NONCOMPLIANT.read_text())["metadata"]["namespace"] == "triage"
    assert yaml.safe_load(fc.KUBE_SYSTEM.read_text())["metadata"]["namespace"] == "kube-system"
    assert yaml.safe_load(fc.in_namespace(fc.COMPLIANT, "keda"))["metadata"]["namespace"] == "keda"
