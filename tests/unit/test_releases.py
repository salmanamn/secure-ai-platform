"""Tenant releases (D22-D35): what the platform applies for a tenant, checked on the committed rendered files.

The rendered file is what `platform.sh tenant` applies, so it is what these tests read: every object against every
Gatekeeper rule (no exemption for a tenant's own chart), and the platform's own promises on top: the tenant's
namespace only, no Secrets or exposed Services, exactly the pinned images, secrets only from the operator, the
scaler through KEDA's namespace, the lab addresses inside the tenant's range, the internet for Jobs only, and the
quota at full scale with its volumes.
"""

import ipaddress
import re
from pathlib import Path
from urllib.parse import urlparse

import build_platform
import check_triage
import pytest
import render_tenants
import tenant_secrets
import yaml
from test_policy import RULES, violations

ROOT = render_tenants.ROOT
RELEASES = render_tenants.load_releases()


def load_rendered(name: str) -> list[dict]:
    """A rendered release as the API server stores it: a chart that names no namespace gets the tenant's
    (`kubectl apply -n <tenant>`, platform.sh)."""
    path = render_tenants.OUT / f"{name}.yaml"
    docs = [d for d in yaml.safe_load_all(path.read_text(encoding="utf-8")) if d] if path.is_file() else []
    for doc in docs:
        doc["metadata"].setdefault("namespace", name)
    return docs


RENDERED = {name: load_rendered(name) for name in RELEASES}
OBJECTS = [(name, obj) for name, docs in RENDERED.items() for obj in docs]
ALLOWED_KINDS = {
    "ConfigMap",
    "Deployment",
    "Service",
    "ScaledObject",
    "NetworkPolicy",
    "PersistentVolumeClaim",  # models volumes (D32)
    "Job",  # the jobs that fill them (D31)
    "HorizontalPodAutoscaler",
}
WORKLOADS = {"Deployment", "Job"}
SECRET_NAME = re.compile(r"(KEY|SECRET|PASSWORD|TOKEN|CONNECTION|STORAGE)$", re.I)
NETPOL_RULE = next(r for r in RULES if r.kind == "K8sPlatformTenantNetworkPolicy")
SPEC = build_platform.load_spec()
IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


def ids(item):
    name, obj = item
    return f"{name}/{obj['kind']}/{obj['metadata']['name']}"


def pod_specs(docs: list[dict]) -> list[dict]:
    return [d["spec"]["template"]["spec"] for d in docs if d["kind"] in WORKLOADS]


def containers(docs: list[dict]) -> list[dict]:
    return [c for spec in pod_specs(docs) for c in spec["containers"] + spec.get("initContainers", [])]


def test_every_release_is_pinned_and_rendered_from_what_it_pins():
    assert RELEASES and set(RELEASES) <= {t["name"] for t in SPEC["tenants"]}
    for name, release in RELEASES.items():
        assert render_tenants.problems(name, release) == []
        lines = (render_tenants.OUT / f"{name}.yaml").read_text(encoding="utf-8").splitlines()
        chart = release["chart"]
        assert lines[1] == f"# chart: {chart['repo']} {chart['path']} at {chart['ref']}"
        refs = render_tenants.image_refs(release)
        assert lines[2 : 2 + len(refs)] == [f"# image: {ref}" for ref in refs]
        assert lines[2 + len(refs)] == f"# helm: {render_tenants.versions()['HELM_VERSION']}"
    assert sorted(p.stem for p in render_tenants.OUT.glob("*.yaml")) == sorted(RELEASES)


def release(**changes) -> dict:
    base = {
        "tenant": "x",
        "chart": {"ref": "a" * 40},
        "images": {
            "app": {"repository": "r", "digest": "sha256:" + "1" * 64, "source": "ghcr", "set": {"i": "digest"}}
        },
    }
    return {**base, **changes}


@pytest.mark.parametrize(
    ("changes", "found"),
    [
        ({"chart": {"ref": "main"}}, "chart.ref must be a full commit id"),
        ({"chart": {"ref": "0" * 40}}, "chart.ref must be a full commit id"),
        ({"images": {}}, "lists every image it runs"),
        ({"images": {"app": {"digest": "latest", "source": "ghcr", "set": {"i": "digest"}}}}, "must be sha256"),
        (
            {"images": {"app": {"digest": render_tenants.UNPINNED, "source": "ghcr", "set": {"i": "digest"}}}},
            "not pinned",
        ),
        ({"images": {"app": {"digest": "sha256:" + "1" * 64, "source": "ghcr", "set": {"i": "tag"}}}}, ".set must map"),
        ({"images": {"app": {"digest": "sha256:" + "1" * 64, "source": "x:ci", "set": {"i": "digest"}}}}, "artifact"),
    ],
)
def test_an_unpinned_or_incomplete_release_is_refused(changes, found):
    assert any(found in p for p in render_tenants.problems("x", release(**changes)))


def test_image_values_are_set_where_the_release_says():
    out = render_tenants.chart_values(
        {
            "images": {
                "a": {
                    "repository": "reg/a",
                    "digest": "sha256:1",
                    "set": {"image.repository": "repository", "image.digest": "digest"},
                },
                "b": {"repository": "reg/b", "digest": "sha256:2", "set": {"images.digests.b": "digest"}},
            },
            "values": {"images": {"registry": "reg"}},
        }
    )
    assert out == {
        "images": {"registry": "reg", "digests": {"b": "sha256:2"}},
        "image": {"repository": "reg/a", "digest": "sha256:1"},
    }


@pytest.mark.parametrize("item", OBJECTS, ids=ids)
def test_rendered_objects_obey_every_platform_rule(item):
    _, obj = item
    for rule in RULES:
        assert violations(rule, obj) == [], rule.directory.name


@pytest.mark.parametrize("item", OBJECTS, ids=ids)
def test_rendered_objects_stay_in_the_tenant_namespace(item):
    name, obj = item
    assert obj["kind"] in ALLOWED_KINDS, (
        f"a tenant release renders no {obj['kind']} (Secrets, RBAC and Pods without an owner are the platform's)"
    )
    assert obj["metadata"]["namespace"] == name


@pytest.mark.parametrize("name", sorted(RENDERED))
def test_services_are_cluster_internal(name):
    services = [d for d in RENDERED[name] if d["kind"] == "Service"]
    assert services and {s["spec"].get("type", "ClusterIP") for s in services} == {"ClusterIP"}


@pytest.mark.parametrize("name", sorted(RENDERED))
def test_every_container_runs_a_pinned_image_and_every_pinned_image_runs(name):
    assert {c["image"] for c in containers(RENDERED[name])} == set(render_tenants.image_refs(RELEASES[name]))


@pytest.mark.parametrize("name", sorted(RENDERED))
def test_no_secret_setting_in_a_configmap(name):
    for config in (d for d in RENDERED[name] if d["kind"] == "ConfigMap"):
        leaked = [k for k in config.get("data", {}) if SECRET_NAME.search(k) and k != "AzureWebJobsSecretStorageType"]
        assert leaked == [], f"{config['metadata']['name']}: {leaked} belong in the operator's Secret (D26)"


def secrets_used(docs: list[dict]) -> dict[str, set[str]]:
    used: dict[str, set[str]] = {}
    for c in containers(docs):
        for env in c.get("env", []):
            if ref := env.get("valueFrom", {}).get("secretKeyRef"):
                used.setdefault(ref["name"], set()).add(ref["key"])
    for spec in pod_specs(docs):
        for volume in spec.get("volumes", []):
            if "secret" in volume:
                used.setdefault(volume["secret"]["secretName"], set())
    return used


@pytest.mark.parametrize("name", sorted(RENDERED))
def test_secrets_used_are_exactly_the_ones_the_operator_creates(name):
    planned = {secret: set(keys) for _, secret, keys in tenant_secrets.plan(RELEASES[name])}
    used = secrets_used(RENDERED[name])
    assert set(used) == set(planned)  # none missing, none made for nothing
    for secret, keys in used.items():
        assert keys <= planned[secret], f"{secret}: {sorted(keys - planned[secret])} are never created"


@pytest.mark.parametrize("name", sorted(n for n in RENDERED if RELEASES[n].get("secrets")))
def test_every_loaded_function_has_its_key_file_and_every_extra_key_is_used(name):
    loaded = {
        env["value"]
        for c in containers(RENDERED[name])
        for env in c.get("env", [])
        if env["name"].startswith("AzureFunctionsJobHost__functions__")
    }
    wanted = RELEASES[name]["secrets"]
    keys = next(
        keys for _, secret, keys in tenant_secrets.plan(RELEASES[name]) if secret == wanted["functionKeys"]["name"]
    )
    assert loaded and {f"functions.{f.lower()}.default" for f in loaded} <= set(keys)
    used = secrets_used(RENDERED[name]).get(wanted["functionKeys"]["name"], set()) | {wanted["keda"]["from"]}
    assert set(wanted["functionKeys"]["extra"]) <= used  # a key the host reads but nothing presents is a key too many


@pytest.mark.parametrize("name", sorted(RENDERED))
def test_the_scaler_authenticates_through_keda_s_namespace(name):
    auths = {
        a["metadata"]["name"]: a
        for a in yaml.safe_load_all((ROOT / "platform/keda/trigger-authentications.yaml").read_text(encoding="utf-8"))
    }
    for scaled in (d for d in RENDERED[name] if d["kind"] == "ScaledObject"):
        for trigger in scaled["spec"]["triggers"]:
            ref = trigger["authenticationRef"]
            assert ref["kind"] == "ClusterTriggerAuthentication" and ref["name"] in auths
            assert auths[ref["name"]]["metadata"]["labels"]["platform.lab/tenant"] == name
            (target,) = auths[ref["name"]]["spec"]["secretTargetRef"]
            keda = RELEASES[name]["secrets"]["keda"]  # the Secret tenant_secrets.py writes in keda
            assert (target["name"], target["key"]) == (keda["name"], keda["key"])


@pytest.mark.parametrize("name", sorted(n for n in RELEASES if RELEASES[n].get("lab")))
def test_lab_addresses_are_the_tenant_s_range_and_the_settings_use_them(name):
    release = RELEASES[name]
    allowed = NETPOL_RULE.constraint["spec"]["parameters"]["egressCIDRs"][name]
    egress = [e["cidr"] for e in release["values"]["network"]["egress"]]
    assert set(egress) <= set(allowed)
    ranges = [ipaddress.ip_network(c) for c in egress]
    for address in release["lab"].values():
        assert any(ipaddress.ip_address(address) in r for r in ranges), address
    settings = release["values"]["settings"]
    assert urlparse(settings["COSMOS_ENDPOINT"]).hostname == release["lab"]["cosmos"]
    written = {str(v) for v in tenant_secrets.lab_settings(release["lab"]).values()}
    addresses = set(IPV4.findall(" ".join(written | {str(v) for v in settings.values()})))
    assert addresses <= set(release["lab"].values()), sorted(addresses - set(release["lab"].values()))


def selects(selector: dict, labels: dict) -> bool:
    """A NetworkPolicy podSelector against a pod's labels (matchLabels and In/NotIn expressions)."""
    if any(labels.get(k) != v for k, v in selector.get("matchLabels", {}).items()):
        return False
    for e in selector.get("matchExpressions", []):
        value = labels.get(e["key"])
        if (e["operator"] == "In" and value not in e["values"]) or (e["operator"] == "NotIn" and value in e["values"]):
            return False
    return True


@pytest.mark.parametrize("name", sorted(RENDERED))
def test_only_jobs_reach_the_internet(name):
    """D31: a policy that opens 0.0.0.0/0 selects no pod of a Deployment: the services never reach the internet,
    only the download Jobs do, and only tenants the platform lists."""
    internet = [
        p
        for p in RENDERED[name]
        if p["kind"] == "NetworkPolicy"
        and any(
            peer.get("ipBlock", {}).get("cidr") == "0.0.0.0/0"
            for r in p["spec"].get("egress", [])
            for peer in r.get("to", [])
        )
    ]
    listed = NETPOL_RULE.constraint["spec"]["parameters"]["internetEgress"]
    assert not internet or name in listed
    for policy in internet:
        for deployment in (d for d in RENDERED[name] if d["kind"] == "Deployment"):
            labels = deployment["spec"]["template"]["metadata"]["labels"]
            assert not selects(policy["spec"]["podSelector"], labels), (
                policy["metadata"]["name"],
                deployment["metadata"]["name"],
            )


def quantity(text: str) -> float:
    """Kubernetes quantities used here: 100m, 1, 256Mi, 4Gi -> cores or bytes."""
    units = {"m": 1e-3, "Ki": 2**10, "Mi": 2**20, "Gi": 2**30}
    for unit, factor in units.items():
        if text.endswith(unit):
            return float(text[: -len(unit)]) * factor
    return float(text)


def pod_resources(spec: dict) -> dict[str, float]:
    """What a pod counts against a quota: its containers' sum, or its largest init container if that is more."""
    keys = (
        ("requests.cpu", "requests", "cpu"),
        ("requests.memory", "requests", "memory"),
        ("limits.memory", "limits", "memory"),
    )
    pod = {"pods": 1.0}
    for key, kind, resource in keys:
        total = sum(quantity(str(c["resources"][kind][resource])) for c in spec["containers"])
        init = max((quantity(str(c["resources"][kind][resource])) for c in spec.get("initContainers", [])), default=0.0)
        pod[key] = max(total, init)
    return pod


@pytest.mark.parametrize("name", sorted(RENDERED))
def test_the_release_fits_the_quota_at_full_scale_with_a_rolling_update(name):
    """Every deployment at its maximum (KEDA's maxReplicaCount for the scaled one), every Job's pod at once, plus the
    largest pod once more (a rolling update starts one new pod before it stops an old one); the volumes in count and
    size: within the tenant's ResourceQuota (D27, D32)."""
    docs = RENDERED[name]
    maximum = {
        s["spec"]["scaleTargetRef"]["name"]: s["spec"]["maxReplicaCount"] for s in docs if s["kind"] == "ScaledObject"
    }
    maximum |= {
        h["spec"]["scaleTargetRef"]["name"]: h["spec"]["maxReplicas"]
        for h in docs
        if h["kind"] == "HorizontalPodAutoscaler"
    }
    (quota,) = [
        o
        for o in build_platform.tenant_objects(next(t for t in SPEC["tenants"] if t["name"] == name), SPEC["limits"])
        if o["kind"] == "ResourceQuota"
    ]
    hard = quota["spec"]["hard"]
    totals = {"requests.cpu": 0.0, "requests.memory": 0.0, "limits.memory": 0.0, "pods": 0.0}
    largest = dict.fromkeys(totals, 0.0)
    for workload in (d for d in docs if d["kind"] in WORKLOADS):
        replicas = (
            1
            if workload["kind"] == "Job"
            else maximum.get(workload["metadata"]["name"], workload["spec"].get("replicas", 1))
        )
        pod = pod_resources(workload["spec"]["template"]["spec"])
        for key in totals:
            totals[key] += replicas * pod[key]
            largest[key] = max(largest[key], pod[key])
    for key, total in totals.items():
        assert total + largest[key] <= quantity(hard[key]), f"{key}: {total + largest[key]} > {hard[key]}"
    claims = [d for d in docs if d["kind"] == "PersistentVolumeClaim"]
    assert len(claims) <= int(hard["persistentvolumeclaims"])
    storage = sum(quantity(c["spec"]["resources"]["requests"]["storage"]) for c in claims)
    assert storage <= quantity(hard["requests.storage"]), f"volumes {storage} > {hard['requests.storage']}"


def test_keda_is_a_platform_namespace_everywhere():
    """D22: keda is exempt from every constraint and from the webhook, and the platform creates it."""
    for rule in RULES:
        match = rule.constraint["spec"].get("match", {})
        params = rule.constraint["spec"].get("parameters", {})
        assert "keda" in match.get("excludedNamespaces", []) + params.get("platformNamespaces", []), rule.directory.name
    values = yaml.safe_load((ROOT / "platform/gatekeeper/values.yaml").read_text(encoding="utf-8"))
    assert "keda" in values["controllerManager"]["exemptNamespaces"]
    assert "keda" in values["postInstall"]["labelNamespace"]["extraNamespaces"]
    namespaces = list(yaml.safe_load_all((ROOT / "platform/cluster/namespaces.yaml").read_text(encoding="utf-8")))
    assert [n["metadata"]["name"] for n in namespaces] == ["keda"]
    labels = namespaces[0]["metadata"]["labels"]
    assert {labels[f"pod-security.kubernetes.io/{m}"] for m in ("enforce", "warn", "audit")} == {"restricted"}


def test_keda_reads_secrets_only_in_its_own_namespace():
    values = yaml.safe_load((ROOT / "platform/keda/values.yaml").read_text(encoding="utf-8"))
    assert values["permissions"]["operator"]["restrict"]["secret"] is True
    assert values["permissions"]["metricServer"]["restrict"]["secret"] is True
    assert values["rbac"]["enabledCustomScaledRefKinds"] is False  # else `get` on "*" in "*" (D22)


# --- the operator's secrets script ------------------------------------------------------------------------------


def test_secret_values_are_kept_unless_rotated():
    wanted = {"fixed": "value", "made-up": tenant_secrets.RANDOM}
    kept = tenant_secrets.resolve(wanted, {"made-up": "old"}, rotate=False)
    assert kept == {"fixed": "value", "made-up": "old"}
    rotated = tenant_secrets.resolve(wanted, {"made-up": "old"}, rotate=True)
    assert rotated["made-up"] != "old" and len(rotated["made-up"]) >= 40


def test_a_secret_setting_without_a_laptop_value_is_refused():
    release = {**RELEASES["triage"], "secrets": {**RELEASES["triage"]["secrets"]}}
    release["secrets"]["settings"] = {"name": "s", "keys": ["SOMETHING_ELSE"]}
    with pytest.raises(SystemExit, match="SOMETHING_ELSE"):
        tenant_secrets.plan(release)


def test_a_release_without_secrets_gets_none():
    assert tenant_secrets.plan(RELEASES["voice"]) == []
    assert tenant_secrets.keda_secret(RELEASES["voice"], {}) is None


@pytest.mark.parametrize(
    ("tenant", "key", "source"),
    [("triage", "apiKey", "triage-function-keys"), ("meetings", "connection", "meetings-settings")],
)
def test_keda_gets_one_value_from_the_secrets_just_written(tenant, key, source):
    wanted = RELEASES[tenant]["secrets"]["keda"]
    written = {source: {wanted["from"]: "the-value", "other": "x"}, "unrelated": {"z": "y"}}
    assert tenant_secrets.keda_secret(RELEASES[tenant], written) == (wanted["name"], {key: "the-value"})
    with pytest.raises(SystemExit, match="in none of the release's Secrets"):
        tenant_secrets.keda_secret(RELEASES[tenant], {"unrelated": {"z": "y"}})


def test_the_meetings_queue_connection_is_azurite_s_queue():
    connection = tenant_secrets.lab_settings(RELEASES["meetings"]["lab"])["RecordingsStorage"]
    assert "QueueEndpoint=http://192.168.58.113:10001/devstoreaccount1;" in connection


def test_secret_manifests_carry_values_only_base64_encoded():
    text = tenant_secrets.manifest("triage", "triage-settings", {"COSMOS_KEY": "plain-value"}, "triage")
    assert "plain-value" not in text and '"platform.lab/managed": "true"' in text


# --- the live check's log reading ------------------------------------------------------------------------------


def test_the_check_reads_the_worker_s_log_line():
    log = (
        "info: Function.triage_ticket.User[0]\n"
        "      Triaged M3-E02-120000: category=cards priority=high floor=False injection=False sources=3 "
        "latency_ms=812 attempt=1\n"
    )
    (m,) = check_triage.TRIAGED.finditer(log)
    assert (m["id"], m["category"], m["priority"]) == ("M3-E02-120000", "cards", "high")


def test_the_check_s_cases_cover_both_emails_and_no_email():
    wanted = {case: email for case, (_, _, email) in check_triage.CASES.items()}
    assert wanted == {"E02": "[HIGH]", "E03": None, "E14": "[REVIEW]"}


def test_rendered_file_names_match_releases():
    assert {Path(p).stem for p in render_tenants.OUT.glob("*.yaml")} == set(RELEASES)


def test_pinning_writes_the_commit_quoted_and_each_digest():
    import pin_release

    text = (ROOT / "platform/releases/voice.yaml").read_text(encoding="utf-8")
    ref = "1" * 40
    digests = {n: "sha256:" + c * 64 for n, c in zip(sorted(RELEASES["voice"]["images"]), "abcd", strict=True)}
    out = yaml.safe_load(pin_release.pinned(text, ref, digests))
    assert out["chart"]["ref"] == ref  # a string, not a number
    assert {n: e["digest"] for n, e in out["images"].items()} == digests
    assert pin_release.pinned(text, ref, digests).count("sha256:") == 4
    with pytest.raises(SystemExit):
        pin_release.pinned("chart:\n  ref: main\n", ref, digests)
    with pytest.raises(SystemExit, match="no `    digest:` line"):
        pin_release.pinned(text, ref, {"voice-other": "sha256:" + "e" * 64})


def test_the_registry_digest_is_the_registry_s_own_answer():
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    import pin_release

    seen = {}
    digest = "sha256:" + "9" * 64

    class Registry(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_HEAD(self):
            seen.update(path=self.path, accept=self.headers["Accept"])
            self.send_response(200)
            self.send_header("Docker-Content-Digest", digest)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Registry)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        got = pin_release.registry_digest(f"127.0.0.1:{server.server_port}", "voice-stt", "sha-0cb095210b7d")
    finally:
        server.shutdown()
    assert got == digest and seen["path"] == "/v2/voice-stt/manifests/sha-0cb095210b7d"
    assert "application/vnd.oci.image.index.v1+json" in seen["accept"]  # an index is answered with its own digest


def test_a_render_with_another_helm_version_is_refused(monkeypatch):
    monkeypatch.setattr(render_tenants, "helm_version", lambda: "v4.0.0")
    with pytest.raises(SystemExit, match="renders are made with helm"):
        render_tenants.render(RELEASES["triage"])
