"""The tenants on AKS (M7, D47): the overlays, the placeholders, the AKS renders against every rule, KEDA's identity,
the programs piped into pods, and what aks.sh never does with a secret."""

import dataclasses
import email.message
import io
import json
import os
import subprocess
import sys
import urllib.error
from pathlib import Path

import aks_programs
import aks_stack
import build_policy
import check_aks_tenants
import pytest
import render_tenants
import tenant_secrets
import yaml
from test_policy import RULES, violations

ROOT = render_tenants.ROOT
RELEASES = render_tenants.load_releases()
OVERLAYS = render_tenants.load_overlays()
AKS = {name: render_tenants.aks_release(RELEASES[name], overlay) for name, overlay in OVERLAYS.items()}
ACR = "craiplatazureab12c.azurecr.io"
SUMMARY = {
    "tenant_services": True,
    "registry": ACR,
    "client_ids": {"triage": "c-triage", "voice": "c-voice", "meetings": "c-meetings", "keda": "c-keda"},
    "vaults": {
        "triage": "https://kv-tria-ab12c.vault.azure.net/",
        "meetings": "https://kv-meet-ab12c.vault.azure.net/",
    },
    "servicebus": "sb-aiplat-azure-ab12c.servicebus.windows.net",
    "cosmos": {
        "triage": "https://cosmos-triage-aiplat-azure-ab12c.documents.azure.com:443/",
        "meetings": "https://cosmos-meetings-aiplat-azure-ab12c.documents.azure.com:443/",
    },
    "storage": {"triage": "sttriageab12c", "meetings": "stmeetab12c"},
    "openai_endpoint": "https://oai-aiplat-azure-ab12c.openai.azure.com/",
}
STACK = aks_stack.values(SUMMARY, "tenant-guid")
RENDERED = {
    name: render_tenants.AKS_OUT / f"{name}.yaml"
    for name in OVERLAYS
    if (render_tenants.AKS_OUT / f"{name}.yaml").is_file()
}
EXTRA_KINDS = {"SecretProviderClass", "CiliumNetworkPolicy"}


def filled_docs(name: str) -> list[dict]:
    text = aks_stack.fill(RENDERED[name].read_text(encoding="utf-8"), STACK)
    docs = [d for d in yaml.safe_load_all(text) if d]
    for doc in docs:
        doc["metadata"].setdefault("namespace", name)
    return docs


def aks_rules() -> list[build_policy.Rule]:
    """The rules as they run on AKS: platform-allowed-images with the cluster's registry (D45)."""
    out = []
    for rule in RULES:
        if rule.kind == "K8sPlatformAllowedImages":
            rule = dataclasses.replace(rule, constraint=build_policy.with_registry(rule.constraint, f"{ACR}/"))
        out.append(rule)
    return out


# --- the placeholders -------------------------------------------------------------------------------------------


def test_stack_values_from_terraform_s_summary():
    assert set(STACK) == set(aks_stack.PLACEHOLDERS)
    assert STACK["aks-stack-vault-triage"] == "kv-tria-ab12c"
    assert STACK["aks-stack-servicebus-name"] == "sb-aiplat-azure-ab12c"
    assert STACK["aks-stack-openai-host"] == "oai-aiplat-azure-ab12c.openai.azure.com"


def test_a_stack_without_tenants_is_refused():
    with pytest.raises(ValueError, match="tenant_services is off"):
        aks_stack.values({**SUMMARY, "tenant_services": False}, "t")


def test_fill_replaces_whole_tokens_only_and_refuses_strangers():
    text = "a: aks-stack-servicebus-name\nb: aks-stack-servicebus\nc: https://aks-stack-storage-meetings.blob.x/\n"
    assert aks_stack.fill(text, STACK).splitlines() == [
        "a: sb-aiplat-azure-ab12c",
        "b: sb-aiplat-azure-ab12c.servicebus.windows.net",
        "c: https://stmeetab12c.blob.x/",
    ]
    with pytest.raises(ValueError, match="unknown placeholder"):
        aks_stack.fill("x: aks-stack-vault-voice\n", STACK)
    with pytest.raises(ValueError, match="no value for aks-stack-registry"):
        aks_stack.fill("x: aks-stack-registry\n", {**STACK, "aks-stack-registry": ""})


def test_every_placeholder_is_used_somewhere():
    used = " ".join(yaml.safe_dump(o) for o in OVERLAYS.values())
    used += (ROOT / "scripts/aks.sh").read_text(encoding="utf-8")
    assert {p for p in aks_stack.PLACEHOLDERS if p not in used} == set()


# --- the overlays -----------------------------------------------------------------------------------------------


def test_every_release_has_an_aks_overlay_without_problems():
    assert set(OVERLAYS) == set(RELEASES)
    for name, overlay in OVERLAYS.items():
        assert render_tenants.overlay_problems(name, overlay, RELEASES) == [], name


def test_merge_is_deep_for_maps_and_replaces_lists():
    base = {"a": {"b": 1, "c": [1, 2]}, "d": 1}
    assert render_tenants.merge(base, {"a": {"c": [3]}, "e": 2}) == {"a": {"b": 1, "c": [3]}, "d": 1, "e": 2}


def test_aks_releases_drop_the_laptop_s_secrets_and_lab_addresses():
    for name, release in AKS.items():
        assert "secrets" not in release and "lab" not in release and release["target"] == "aks", name
        assert "192.168.58." not in yaml.safe_dump(release["values"]), name  # no laptop lab address


@pytest.mark.parametrize("name", ["triage", "meetings"])
def test_key_files_are_the_functions_the_release_loads(name):
    values = AKS[name]["values"]
    functions = values["functions"]["http"] + values["functions"]["worker"]
    files = values["azure"]["keyVault"]["keyFiles"]
    extra = [f for f in files if f.startswith("host.") and f not in ("host.master", "host.function.default")]
    assert files == tenant_secrets.function_key_names(functions, extra)
    assert set(extra) <= set(RELEASES[name]["secrets"]["functionKeys"].get("extra", []))


def test_the_check_expects_every_key_file_the_release_reads():
    for name, count in check_aks_tenants.EXPECTED_KEY_FILES.items():
        assert len(AKS[name]["values"]["azure"]["keyVault"]["keyFiles"]) == count


def test_vault_names_follow_the_charts_rule():
    assert render_tenants.vault_names(AKS["triage"]["values"])[-1] == "EVENTGRID-TOPIC-KEY"
    assert "functions-meeting-queue-job-default" in render_tenants.vault_names(AKS["meetings"]["values"])
    assert render_tenants.vault_names(AKS["voice"]["values"]) == []  # voice has no vault (D41)


def test_nothing_on_aks_is_a_key_or_a_connection_string():
    for name, release in AKS.items():
        settings = (release["values"].get("settings") or {}) | {}
        assert not [k for k in settings if k.endswith(("KEY", "Connection", "Storage", "CONNECTION"))], name
        assert (release["values"].get("secretSettings") or {}).get("keys", []) in ([], ["EVENTGRID_TOPIC_KEY"])


# --- KEDA's identity --------------------------------------------------------------------------------------------


def test_keda_signs_in_with_its_own_identity_on_aks():
    values = yaml.safe_load((ROOT / "platform/keda/values-aks.yaml").read_text(encoding="utf-8"))
    assert values == {"podIdentity": {"azureWorkload": {"enabled": True}}}  # the ids come from aks.sh, never committed
    auths = list(yaml.safe_load_all((ROOT / "platform/keda/trigger-authentications-aks.yaml").read_text()))
    assert {a["metadata"]["name"]: a["spec"] for a in auths} == {
        "triage-servicebus": {"podIdentity": {"provider": "azure-workload"}},
        "meetings-queue-identity": {"podIdentity": {"provider": "azure-workload"}},
    }
    script = (ROOT / "scripts/platform.sh").read_text(encoding="utf-8")
    assert "PLATFORM_KEDA_CLIENT_ID and PLATFORM_TENANT_ID" in script


# --- the AKS renders, as the cluster gets them --------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(OVERLAYS))
def test_every_aks_release_is_rendered(name):
    assert name in RENDERED, "uv run python scripts/render_tenants.py"
    head = RENDERED[name].read_text(encoding="utf-8").splitlines()[0]
    assert f"from platform/releases/aks/{name}.yaml over platform/releases/{name}.yaml" in head


@pytest.mark.parametrize("name", sorted(RENDERED))
def test_aks_objects_obey_every_rule_once_filled(name):
    rules = aks_rules()
    for obj in filled_docs(name):
        for rule in rules:
            assert violations(rule, obj) == [], f"{obj['kind']}/{obj['metadata']['name']}: {rule.directory.name}"


@pytest.mark.parametrize("name", sorted(RENDERED))
def test_aks_objects_are_only_the_allowed_kinds_in_the_tenant(name):
    allowed = {"ConfigMap", "Deployment", "Service", "ScaledObject", "NetworkPolicy", "PersistentVolumeClaim", "Job"}
    for obj in filled_docs(name):
        assert obj["kind"] in allowed | EXTRA_KINDS, obj["kind"]
        assert obj["metadata"]["namespace"] == name


@pytest.mark.parametrize("name", sorted(RENDERED))
def test_aks_pods_run_the_release_s_images_as_the_tenant_s_account(name):
    docs = filled_docs(name)
    specs = [d["spec"]["template"]["spec"] for d in docs if d["kind"] in ("Deployment", "Job")]
    images = {c["image"] for s in specs for c in s["containers"] + s.get("initContainers", [])}
    wanted = {aks_stack.fill(ref, STACK) for ref in render_tenants.image_refs(AKS[name])}
    assert images == wanted
    accounts = {s.get("serviceAccountName") for s in specs if s.get("serviceAccountName")}
    assert accounts <= {name}
    assert all(s.get("automountServiceAccountToken") is False for s in specs)


@pytest.mark.parametrize("name", sorted(RENDERED))
def test_aks_scalers_use_keda_s_identity(name):
    auths = {
        a["metadata"]["name"]: a
        for a in yaml.safe_load_all((ROOT / "platform/keda/trigger-authentications-aks.yaml").read_text())
    }
    for obj in filled_docs(name):
        if obj["kind"] != "ScaledObject":
            continue
        for trigger in obj["spec"]["triggers"]:
            ref = trigger["authenticationRef"]
            assert ref["kind"] == "ClusterTriggerAuthentication" and ref["name"] in auths
            assert auths[ref["name"]]["metadata"]["labels"]["platform.lab/tenant"] == name
            assert "connection" not in json.dumps(trigger["metadata"]).lower()


@pytest.mark.parametrize("name", sorted(RENDERED))
def test_aks_secrets_come_from_the_tenant_s_vault(name):
    for obj in filled_docs(name):
        if obj["kind"] == "SecretProviderClass":
            params = obj["spec"]["parameters"]
            assert params["keyvaultName"] == STACK[f"aks-stack-vault-{name}"]
            assert params["clientID"] == STACK[f"aks-stack-client-id-{name}"]
            assert params["usePodIdentity"] == "false"


# --- the programs piped into pods ------------------------------------------------------------------------------


def fake_package(tmp_path: Path, files: dict[str, str]) -> dict[str, str]:
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return {**os.environ, "PYTHONPATH": str(tmp_path)}


def test_the_seed_program_indexes_articles_and_tickets(tmp_path):
    repo = tmp_path / "repo"
    (repo / "kb" / "articles").mkdir(parents=True)
    (repo / "kb" / "articles" / "login.md").write_text("# Login\n## Steps\ntext\n")
    (repo / "kb" / "tickets.jsonl").write_text('{"id": "T1"}\n{"id": "T2"}\n')
    env = fake_package(
        tmp_path / "pkg",
        {
            "triage/__init__.py": "",
            "triage/cosmos.py": "def kb_container():\n    return 'kb'\n",
            "triage/ai.py": "class OpenAIEmbedder:\n    model = 'text-embedding-3-small'\n",
            "triage/retrieval.py": (
                "class D:\n    def __init__(s, kind): s.kind = kind\n"
                "def chunk_markdown(name, text): return [D('kb'), D('kb')]\n"
                "def ticket_document(t): return D('ticket')\n"
                "class Retriever:\n    def __init__(s, c, e): assert c == 'kb'\n"
                "    def index(s, docs): return len(docs)\n"
            ),
        },
    )
    program = aks_programs.seed(repo)
    out = subprocess.run([sys.executable, "-"], input=program, capture_output=True, text=True, env=env, check=True)
    assert out.stdout.strip() == "Indexed 4 documents (2 KB chunks, 2 tickets) with text-embedding-3-small"


def test_the_upload_program_writes_the_recording_then_the_manifest(tmp_path):
    repo = tmp_path / "repo"
    (repo / "eval" / "meetings").mkdir(parents=True)
    (repo / "eval" / "meetings" / "M02.json").write_text('{"title": "Weekly", "speakers": ["Lina", "Omar"]}')
    recording = tmp_path / "M02.wav"
    recording.write_bytes(b"RIFF....WAVE")
    log = tmp_path / "calls.json"
    env = fake_package(
        tmp_path / "pkg",
        {
            "azure/__init__.py": "",
            "azure/storage/__init__.py": "",
            "azure/storage/blob.py": "def ContentSettings(t): return t\n",
            "meeting/__init__.py": "",
            "meeting/manifest.py": (
                "MANIFEST_NAME = 'meeting.json'\n"
                "def FileRef(**kw): return kw\n"
                "class Manifest:\n    def __init__(s, **kw): s.kw = kw\n"
                "    def model_dump_json(s, indent=0):\n        import json; return json.dumps(s.kw)\n"
            ),
            "meeting/settings.py": "class S: incoming_container = 'incoming'\ndef load(): return S()\n",
            "meeting/stores.py": (
                f"import json\nCALLS = []\nLOG = {str(log)!r}\n"
                "class C:\n    def upload_blob(s, name, data, overwrite, content_settings):\n"
                "        CALLS.append([name, len(data), overwrite, content_settings])\n"
                "        open(LOG, 'w').write(json.dumps(CALLS))\n"
                "class Svc:\n    def get_container_client(s, n): assert n == 'incoming'; return C()\n"
                "class BlobStore:\n    service = Svc()\n    @classmethod\n    def from_settings(c, s): return c()\n"
            ),
        },
    )
    program = aks_programs.upload(repo, recording, "p7-m02-1", "M02")
    subprocess.run([sys.executable, "-"], input=program, capture_output=True, text=True, env=env, check=True)
    calls = json.loads(log.read_text())
    assert [c[0] for c in calls] == ["p7-m02-1/M02.wav", "p7-m02-1/meeting.json"]  # the manifest last (its D15)
    assert calls[0][1] == 12 and calls[1][2] is False  # the whole recording; the manifest never overwritten


# --- aks.sh and the checks ------------------------------------------------------------------------------------


def test_aks_sh_never_puts_a_secret_on_a_command_line():
    script = (ROOT / "scripts/aks.sh").read_text(encoding="utf-8")
    assert "--value" not in script and "secret show" in script and '--file "$file"' in script
    assert "umask 077" in script and "--password-stdin" in script


def test_error_code_reads_storage_s_header(monkeypatch):
    def refused(url, timeout):
        headers = {"x-ms-error-code": "AuthorizationFailure"}
        raise urllib.error.HTTPError(url, 403, "Forbidden", headers, None)

    monkeypatch.setattr(check_aks_tenants.urllib.request, "urlopen", refused)
    assert check_aks_tenants.error_code("https://example/") == "AuthorizationFailure"


FIREWALL_BODY = (
    b'\xef\xbb\xbf<?xml version="1.0" encoding="utf-8"?><Error><Code>AuthorizationFailure</Code>'
    b"<Message>This request is not authorized to perform this operation."
    b"\nRequestId:00000000-0000-0000-0000-000000000000\nTime:2026-12-03T19:12:00.0000000Z</Message></Error>"
)


def firewall_refusal(body: bytes):
    """The storage firewall's 403 as Azure sent it on 2026-12-03: Microsoft-HTTPAPI, no x-ms-error-code, the code in
    the XML body (with a byte order mark)."""

    def refused(url, timeout):
        headers = email.message.Message()
        headers["Server"] = "Microsoft-HTTPAPI/2.0"
        headers["Content-Type"] = "application/xml"
        raise urllib.error.HTTPError(url, 403, "This request is not authorized.", headers, io.BytesIO(body))

    return refused


def test_error_code_reads_the_firewall_s_body_when_there_is_no_header(monkeypatch):
    monkeypatch.setattr(check_aks_tenants.urllib.request, "urlopen", firewall_refusal(FIREWALL_BODY))
    assert check_aks_tenants.error_code("https://example/") == "AuthorizationFailure"
    monkeypatch.setattr(check_aks_tenants.urllib.request, "urlopen", firewall_refusal(b""))
    assert check_aks_tenants.error_code("https://example/") == "HTTP 403"


@pytest.mark.parametrize(
    "seen, ok", [("1/1", True), ("2/2", True), ("1/2", False), ("0/0", False), ("0/1", False), ("missing", False)]
)
def test_a_deployment_is_available_when_every_wanted_replica_is_ready(monkeypatch, seen, ok):
    """tenant_check.available() answers "ready/wanted", never "True" (M7's second evening: three FAILs on pods that
    were up). Zero wanted is not available: the always-on deployments run one replica."""
    monkeypatch.setattr(check_aks_tenants.t, "available", lambda context, namespace, name: seen)
    monkeypatch.setattr(check_aks_tenants, "read_only", lambda context, namespace, name: "true")
    lines = check_aks_tenants.pod_lines(None, "voice", ["gateway"], None)
    assert len(lines) == 1
    assert lines[0].startswith("OK   voice gateway available:" if ok else "FAIL voice gateway available:")
    assert lines[0].endswith(f"seen {seen}")


def identity_pod(container: str, audience: str = "api://AzureADTokenExchange", env: bool = True) -> dict:
    """A pod as AKS's workload identity webhook leaves it: the token file's variable and its projected volume."""
    variables = [{"name": "AZURE_FEDERATED_TOKEN_FILE", "value": "/var/run/secrets/azure/tokens/azure-identity-token"}]
    token = {"serviceAccountToken": {"audience": audience, "expirationSeconds": 3600, "path": "azure-identity-token"}}
    return {
        "spec": {
            "containers": [{"name": container, "env": variables if env else []}],
            "volumes": [{"name": "azure-identity-token", "projected": {"sources": [token]}}],
        }
    }


def pod_spec_kubectl(pod: dict, calls: list):
    def fake(context, *args, stdin=None):
        calls.append(args)
        if "ls" in args:
            out = "host.master\nhost.function.default\nfunctions.health.default\n..data\n"
        elif "deploy" in args and "jsonpath={.spec.selector.matchLabels}" in args:
            out = '{"app.kubernetes.io/name":"x"}'
        elif "pods" in args:
            out = json.dumps({"items": [pod]})
        else:
            out = ""
        return subprocess.CompletedProcess(args, 0, out, "")

    return fake


def test_the_token_file_is_read_from_the_pod_spec_never_by_exec(monkeypatch):
    """KEDA's operator image is distroless: no printenv to exec. The webhook's variable and the projected token for
    Entra ID are both in the running pod's spec."""
    calls = []
    monkeypatch.setattr(check_aks_tenants.t, "kubectl", pod_spec_kubectl(identity_pod("keda-operator"), calls))
    seen = check_aks_tenants.token_file(None, "keda", "deploy/keda-operator", "keda-operator")
    assert seen == "/var/run/secrets/azure/tokens/azure-identity-token"
    assert not [c for c in calls if "exec" in c]
    assert ("-n", "keda", "get", "pods", "-l", "app.kubernetes.io/name=x") == calls[1][:6]
    for pod in (identity_pod("keda-operator", audience=""), identity_pod("keda-operator", env=False)):
        monkeypatch.setattr(check_aks_tenants.t, "kubectl", pod_spec_kubectl(pod, []))
        assert check_aks_tenants.token_file(None, "keda", "deploy/keda-operator", "keda-operator") == ""
    monkeypatch.setattr(check_aks_tenants.t, "kubectl", pod_spec_kubectl(identity_pod("other"), []))
    assert check_aks_tenants.token_file(None, "keda", "deploy/keda-operator", "keda-operator") == ""


def test_key_files_are_counted_from_the_pod(monkeypatch):
    fake = pod_spec_kubectl(identity_pod("functions"), [])

    monkeypatch.setattr(check_aks_tenants.t, "kubectl", fake)
    monkeypatch.setitem(check_aks_tenants.EXPECTED_KEY_FILES, "meetings", 3)
    lines = check_aks_tenants.identity_lines(None, "meetings")
    assert [entry.split(":")[0] for entry in lines] == [
        "OK   meetings http pod workload identity",
        "OK   meetings host key files from the vault",
    ]
