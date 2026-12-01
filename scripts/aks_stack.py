"""The stack's names for the tenants' AKS releases (D47): placeholders in, real names out.

uv run python scripts/aks_stack.py write SUMMARY_JSON TENANT_ID OUT_JSON   the placeholder map, from Terraform's
                                                                         `summary` output and the Entra tenant id
uv run python scripts/aks_stack.py fill FILE STACK_JSON                    FILE with every placeholder filled, to stdout

The stack's names are random per apply (vaults, accounts, identities), so committed files can't carry them. The AKS
overlays (platform/releases/aks/) and their renders carry placeholders instead: hostname-safe tokens from a closed
list (Go's URL parser, which a chart may run on an endpoint, refuses `{` in a host). `fill` replaces each token with
its value and refuses a token it doesn't know or an empty value, so nothing half-filled reaches the cluster.
"""

import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

TENANTS = ("triage", "voice", "meetings")
PLACEHOLDERS = (
    "aks-stack-registry",  # the ACR login server
    "aks-stack-tenant-id",  # the Entra tenant
    *(f"aks-stack-client-id-{name}" for name in (*TENANTS, "keda")),  # the workload identities (D41)
    "aks-stack-vault-triage",  # vault names (the host part of the URI before .vault.azure.net)
    "aks-stack-vault-meetings",
    "aks-stack-servicebus",  # the namespace's host name
    "aks-stack-servicebus-name",  # the namespace's name (KEDA's scaler wants it)
    "aks-stack-cosmos-triage",  # Cosmos DB endpoints, https://...:443/
    "aks-stack-cosmos-meetings",
    "aks-stack-storage-triage",  # storage account names
    "aks-stack-storage-meetings",
    "aks-stack-openai-host",  # the Azure OpenAI account's host name
)
TOKEN = re.compile(r"aks-stack-[a-z0-9-]+")


def first_label(host: str) -> str:
    return host.split(".", 1)[0]


def values(summary: dict, tenant_id: str) -> dict[str, str]:
    """Every placeholder's value from Terraform's `summary` (the tenants' evening: tenant_services on)."""
    if not summary.get("tenant_services"):
        raise ValueError("the stack has no tenants' services (tenant_services is off): apply with --tenants")
    found = {
        "aks-stack-registry": summary["registry"],
        "aks-stack-tenant-id": tenant_id,
        **{f"aks-stack-client-id-{name}": summary["client_ids"][name] for name in (*TENANTS, "keda")},
        "aks-stack-vault-triage": first_label(urlparse(summary["vaults"]["triage"]).hostname or ""),
        "aks-stack-vault-meetings": first_label(urlparse(summary["vaults"]["meetings"]).hostname or ""),
        "aks-stack-servicebus": summary["servicebus"],
        "aks-stack-servicebus-name": first_label(summary["servicebus"]),
        "aks-stack-cosmos-triage": summary["cosmos"]["triage"],
        "aks-stack-cosmos-meetings": summary["cosmos"]["meetings"],
        "aks-stack-storage-triage": summary["storage"]["triage"],
        "aks-stack-storage-meetings": summary["storage"]["meetings"],
        "aks-stack-openai-host": urlparse(summary["openai_endpoint"]).hostname or "",
    }
    if empty := sorted(key for key, value in found.items() if not value):
        raise ValueError(f"no value for {', '.join(empty)}")
    if set(found) != set(PLACEHOLDERS):
        raise ValueError("the placeholder list and the values differ")
    return found


def unknown(text: str) -> list[str]:
    """Tokens that look like placeholders but aren't one."""
    return sorted({t for t in TOKEN.findall(text) if t not in PLACEHOLDERS})


def fill(text: str, stack: dict[str, str]) -> str:
    if bad := unknown(text):
        raise ValueError(f"unknown placeholder(s): {', '.join(bad)}")
    missing = sorted({t for t in TOKEN.findall(text) if not stack.get(t)})
    if missing:
        raise ValueError(f"no value for {', '.join(missing)}")
    filled = TOKEN.sub(lambda m: stack[m.group(0)], text)
    if TOKEN.search(filled):
        raise ValueError("a placeholder is left after filling")
    return filled


def main(argv: list[str]) -> int:
    try:
        if len(argv) == 4 and argv[0] == "write":
            summary = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
            Path(argv[3]).write_text(json.dumps(values(summary, argv[2]), indent=2) + "\n", encoding="utf-8")
            print(f"OK   {len(PLACEHOLDERS)} stack values written")
            return 0
        if len(argv) == 3 and argv[0] == "fill":
            stack = json.loads(Path(argv[2]).read_text(encoding="utf-8"))
            sys.stdout.write(fill(Path(argv[1]).read_text(encoding="utf-8"), stack))
            return 0
    except (ValueError, KeyError) as error:
        print(f"FAIL {error}", file=sys.stderr)
        return 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
