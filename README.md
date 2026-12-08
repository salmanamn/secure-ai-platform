# secure-ai-platform

Capstone of the Cloud AI Architect portfolio: one Kubernetes platform that hosts three earlier projects as tenants
([ticket-triage-agent](https://github.com/salmanamn/ticket-triage-agent),
[arabic-voice-assistant](https://github.com/salmanamn/arabic-voice-assistant),
[meeting-summarizer](https://github.com/salmanamn/meeting-summarizer)) on minikube and then on AKS, with one
admission policy, tenant isolation, workload identity, Key Vault CSI and private endpoints. It sits on
[secure-landing-zone](https://github.com/salmanamn/secure-landing-zone)'s hub and CI identities, and
[kql-threat-detection-lab](https://github.com/salmanamn/kql-threat-detection-lab) watches it.

**Status: done (M1–M8).** M8: four detections for the platform, built and proven on its real logs, and this
README as a reference architecture; M7: the three tenants on AKS for one evening, end to end through private
endpoints with workload identity; M6: the platform alone on AKS; M5: the platform as Terraform, gated against
floci-az; M1–M4: the admission policy, tenant isolation and three tenants on a laptop cluster. Nothing runs on Azure
between evenings. The story in one page: [docs/case-study.md](docs/case-study.md). Decisions:
[docs/decisions.md](docs/decisions.md) ([index](docs/decisions-index.md)).

## Reference architecture

```mermaid
flowchart LR
  subgraph GH["GitHub"]
    PR["Pull request"] --> GATE["CI: lint, unit, policy,<br/>iac-static, iac-plan"]
    GATE --> DEP["deploy.yml: plan, approval,<br/>apply the exact plan"]
  end
  OP["Operator's laptop<br/>(ISP ranges only)"]
  subgraph AZ["Azure subscription (secure-landing-zone)"]
    HUB["Hub VNet, private DNS zones"]
    subgraph SPOKE["Spoke VNet"]
      AKS["AKS 1.36: Entra ID + Azure RBAC,<br/>workload identity, Cilium FQDN policies,<br/>Key Vault CSI, Gatekeeper, KEDA<br/>tenants: triage, voice, meetings"]
      PE["Private endpoints"]
    end
    ACR["ACR Premium"]
    KV["Key Vault per tenant"]
    DATA["Service Bus Premium, Cosmos DB,<br/>Storage, Azure OpenAI"]
    EG["Event Grid system topic"]
    LAW["log-slz-platform + Sentinel"]
  end
  DEP -- "OIDC: id-slz-plan, id-slz-apply" --> AZ
  OP -- "Entra ID, Helm" --> AKS
  HUB --- SPOKE
  AKS --> PE
  PE --> ACR
  PE --> KV
  PE --> DATA
  EG -- "managed identity" --> DATA
  AKS -. "audit logs" .-> LAW
  ACR -. "repository events" .-> LAW
  KV -. "audit events" .-> LAW
  LAW --> DET["SLZ-001 to SLZ-014<br/>(kql-threat-detection-lab)"]
```

| Concern | What the platform does | Why, and the alternative it turned down | Decisions |
|---|---|---|---|
| Admission | Gatekeeper from Helm with two controllers, seven rules on workloads (not only pods), failing closed for tenants and never for the cluster | AKS's Azure Policy add-on fails open | D4–D10, D36, D45 |
| Tenancy | one namespace per tenant from one spec: quota, limits, the platform's own roles, deny-all network policies | built-in roles grant Secrets and RBAC | D3, D15–D19 |
| Tenant software | the tenant's own chart at a pinned commit, rendered and committed, every image by digest | trusting a chart's defaults at deploy time | D25, D30 |
| Network | a spoke peered with Project 1's hub; Cilium FQDN egress judged by the admission policy; data services only through private endpoints | public endpoints with IP rules | D18, D31, D37, D40, D47 |
| Identity | one workload identity per tenant and one for KEDA, federated to their service accounts; Entra ID only, local auth off | connection strings and keys in Secrets | D22, D41, D47 |
| Secrets | one Key Vault per tenant, reaching pods through the CSI driver; the operator writes, the tenant reads | Kubernetes Secrets holding keys | D35, D41, D47 |
| Operator access | the API server, ACR and vaults answer the operator's ISP ranges (four /17-or-narrower blocks) and Entra ID | a jump VM in the hub (more cost, more to run) | D36, D48 |
| Delivery | one Terraform composition, gated against floci-az (Checkov, 46 Conftest rules, 65 mutations that must be denied), applied by CI from the exact approved plan, destroyed the same evening | applying from a laptop | D42–D44 |
| Detection | logs to Project 1's workspace; four rules for the platform in Project 2, built on what its evenings logged | rules written from documentation alone | D51 |

What it costs: the platform alone, 0.98 USD for an evening (M6); the tenants' stack, about 6.3 USD for two evenings
(M7, D49), most of it Service Bus Premium, which bills by the hour from creation.

## Admission policy (M1–M4)

| Constraint | What it refuses |
|---|---|
| `platform-tenant-namespace` | a namespace that is not the platform's without owner labels or Pod Security `restricted` (enforce, warn, audit) |
| `platform-allowed-images` | an image outside `ghcr.io/salmanamn/`, `mcr.microsoft.com/` and the platform registry, or without a digest or a tag other than `latest`; from the platform registry, without a digest |
| `platform-container-resources` | a container without CPU and memory requests and a memory limit |
| `platform-no-sa-token` | a pod spec that does not set `automountServiceAccountToken: false` |
| `platform-tenant-network-policy` | a tenant NetworkPolicy that admits other namespaces (KEDA's excepted) or addresses, reaches a namespace other than `kube-system` or a range not listed for that tenant, or has a rule without peers; the internet only for a listed tenant, on its ports, every private range excepted, from pods named by label |
| `platform-tenant-fqdn-policy` | a CiliumNetworkPolicy in a tenant namespace (AKS, M7) that allows anything but egress from pods named by label, to DNS in `kube-system` or to host names listed for that tenant on TCP 443 |
| `platform-tenant-role-binding` | a tenant RoleBinding to anything but the platform's tenant roles, or to users, other tenants' groups or other namespaces' service accounts |

Rules judge Deployments, StatefulSets, DaemonSets, ReplicaSets, Jobs and CronJobs at apply time, not only pods.
Every case in `policy/gatekeeper/rules/*/cases/` is checked by regopy (unit tests), gator (CI) and a live cluster
(`scripts/live_cases.py`); `scripts/policy_must_fail.py` weakens the policy, the tenancy objects and the tenant
releases 54 ways and requires each to be caught.

## Tenancy (M2)

`platform/tenants.yaml` → `scripts/build_platform.py` → `platform/generated/<tenant>.yaml` for `triage`, `voice`,
`meetings`: the namespace, a quota (no LoadBalancer or NodePort Services), per-container limits without defaults,
role bindings for `tenant:<tenant>:admins` and `:readers`, and the baseline network policies (deny all, DNS only).
The roles (`platform/cluster/roles.yaml`) give tenant admins their workloads but no Secrets, no network policies and
no RBAC. `platform/checks/rbac-matrix.yaml` is checked offline (unit tests) and live; `scripts/check_tenancy.py`
also checks quotas and limits, the network baseline with probe pods, and `kubectl debug`.

## Tenants (M3, M4)

A tenant brings its own chart and image; the platform pins both and renders them:
`platform/releases/<tenant>.yaml` (chart at a commit, every image by digest, the operator's Secrets, the platform's values) →
`scripts/render_tenants.py` → `platform/rendered/<tenant>.yaml`, which the unit tests check against every rule
(no exemptions) and `./scripts/platform.sh tenant <name>` applies with the Secrets the operator creates. KEDA is a
platform component and reads Secrets only in its own namespace.

The first tenant is [ticket-triage-agent](https://github.com/salmanamn/ticket-triage-agent): its Functions app as
two deployments of one image, the Service Bus trigger scaled by KEDA from zero, against Project 3's emulators on
minikube's network. `scripts/check_triage.py` sends three tickets through it and checks the scaling, the triage and
the emails ([evidence](docs/evidence/m3-triage.txt)).

[arabic-voice-assistant](https://github.com/salmanamn/arabic-voice-assistant) and
[meeting-summarizer](https://github.com/salmanamn/meeting-summarizer) followed in M4. Images a tenant can't publish
(GPL codecs) come from the platform registry, a registry container on minikube's network holding the tenant's CI
artifact by digest (the laptop's ACR). Their models come from Jobs, the only pods allowed onto the internet (HTTPS,
private ranges excepted), into capped volumes. The meetings job reads its manifest's event from a storage queue
and KEDA scales it from zero on that queue. `scripts/check_voice.py` speaks one turn through the voice pods
([evidence](docs/evidence/m4-voice.txt)); `scripts/check_meetings.py` uploads a meeting and waits for its summary
([evidence](docs/evidence/m4-meetings.txt)).

## Azure (M5)

`infra/` is the platform on Azure, one composition module (`infra/modules/platform`) for two environments:
`infra/envs/local` plans it against floci-az for the gate, `infra/envs/azure` is what CI applies with the CI
identities of [secure-landing-zone](https://github.com/salmanamn/secure-landing-zone) (its D27).

- A spoke VNet peered with that repo's hub; private DNS zones for every endpoint, linked to both.
- AKS 1.36: Entra ID with Azure RBAC and no local accounts, workload identity, Key Vault CSI, Cilium with FQDN
  policies, the API server answering the operator's address only (CI goes through run command). Gatekeeper and
  KEDA are the laptop's Helm installs, not the add-ons: the add-on's Gatekeeper fails open (D36).
- ACR Premium behind a private endpoint, pulled by the kubelet only, in place of the laptop's registry.
- With `tenant_services` (the tenants' evening): Service Bus Premium, Cosmos DB, storage, Event Grid's blob events
  to the meetings queue and one Azure OpenAI account, every one with its public endpoint off and local auth off;
  a vault per tenant with secrets; one workload identity per tenant, federated to its service account.

The gate (`./scripts/iac.sh static` and `gate`, CI's `iac-static` and `iac-plan`): Checkov per environment,
49 policy tests, then the full plan (104 resources) through 46 Conftest rules and 63 mutations that must each be
denied ([evidence](docs/evidence/m5-iac-gate.txt)).

## AKS (M6)

One evening with the platform alone (`tenant_services` off): CI applied the 40 resources from an approved plan and
destroyed them the same night ([runs](docs/evidence/m6-deploy.txt)). The laptop deployed the platform onto the
cluster with the same steps as on minikube (`./scripts/aks.sh platform`: `platform.sh` with `PLATFORM_TARGET=aks`),
over the API server's one authorized address and Entra ID (D45).

- Gatekeeper with two controllers and a disruption budget, the cluster's registry added to
  `platform-allowed-images` (digest only), and AKS's run command namespace (`aks-command`) a platform namespace, so
  CI's path to the API server keeps working under the policy ([platform](docs/evidence/m6-platform.txt)).
- The same 52 cases as on minikube ([admission](docs/evidence/m6-admission.txt)) and the same 52 tenancy checks
  under Azure RBAC and Cilium ([tenancy](docs/evidence/m6-tenancy.txt)).
- The registry: an image by tag refused, by digest pulled by the node through the private endpoint.
- Fail-closed with two controllers: one deleted, admission stays open; none, tenant writes fail while the cluster's
  own namespaces and cluster-scoped objects don't ([fail-closed](docs/evidence/m6-fail-closed.txt)).

## AKS with the tenants (M7)

The tenants' evening (`tenant_services` on, 104 resources), applied and destroyed by CI the same night
([runs](docs/evidence/m7-deploy.txt)), with the platform deployed from the laptop as in M6 (D47–D49):

- **Workload identity everywhere.** One Entra identity per tenant, federated to its service account, plus KEDA's
  own, so KEDA scales from Service Bus and the meetings queue with no Secret
  ([identity](docs/evidence/m7-identity-aks.txt)). The Functions hosts' keys live in each tenant's Key Vault and
  reach the pods through the CSI driver. The hosts run with read-only roots.
- **Private endpoints only.** Service Bus, Cosmos DB, storage and Azure OpenAI have their public side off; the
  meetings account accepts only Event Grid's system topic, by identity, and refuses the laptop
  ([refused](docs/evidence/m7-refused-aks.txt)). Egress is Cilium FQDN policies, judged by the admission policy:
  the 13 FQDN cases ran live on AKS for the first time ([admission](docs/evidence/m7-admission-aks.txt), 67/67).
- **End to end with real models.** Triage: three tickets through gpt-5.4-mini with the knowledge base in Cosmos DB,
  one escalated, one flagged as a possible prompt injection ([triage](docs/evidence/m7-triage-aks.txt)). Meetings:
  a recording uploaded inside the cluster, Event Grid → queue → KEDA → Whisper → summary
  ([meetings](docs/evidence/m7-meetings-aks.txt)). Voice: a spoken question answered by Azure OpenAI and spoken
  back ([voice](docs/evidence/m7-voice-aks.txt)).
- The same 52 tenancy checks ([tenancy](docs/evidence/m7-tenancy-aks.txt)), and the node with everything on it
  ([node](docs/evidence/m7-node-aks.txt)).

## Detections (M8)

[kql-threat-detection-lab](https://github.com/salmanamn/kql-threat-detection-lab) holds the rules (its D16–D18).
Each was written after reading what this platform's evenings had logged, and run on those logs:

| Rule | Fires on | On the real evenings |
|---|---|---|
| SLZ-011 | the registry used from a public address (only the private endpoint is the cluster's) | 14: the operator's pushes and import, Medium |
| SLZ-012 | a Key Vault secret read from a public address (the CSI driver reads through the private endpoint) | 0, out of 346 reads |
| SLZ-013 | a Kubernetes RBAC change by anyone but AKS itself | 71: the operator's Helm and kubectl, 18 of them High |
| SLZ-014 | exec, attach or port-forward into a pod | 3: CI probing its network policy (Project 4) |

The run found two things the documentation hadn't: a registry without a private endpoint is pulled from public
addresses, so SLZ-011 only covers this platform's; and kubectl 1.37's exec is audited as `create`, so AKS's
`kube-audit-admin` category does keep it ([evidence](https://github.com/salmanamn/kql-threat-detection-lab/blob/main/docs/evidence/m8-real-run.txt)).
The rules aren't deployed to Sentinel: that would come with the next evening, and there is no next evening (D51).

## Limits

- **Not proven on Azure:** D50's fix for the two perpetual changes (no plan has followed an apply since), and a live
  Sentinel incident from SLZ-011 to SLZ-014 (D51).
- **One node, one zone** (`Standard_F8as_v6`, AKS Free tier): an evening's platform, not a production one.
- **The operator is one person**, reaching the cluster from an ISP's blocks: tens of thousands of addresses, each
  still needing Entra ID and an RBAC role. No Entra groups for tenant admins yet (D45).
- **The laptop deploys the platform** onto the cluster (Helm, from the API server's authorized ranges); CI applies
  only the Azure resources.

## Run it

```bash
uv sync && uv run pytest
./scripts/install-gator.sh && gator verify policy/gatekeeper/suite.yaml
./scripts/cluster.sh up && ./scripts/platform.sh namespaces && ./scripts/platform.sh gatekeeper && ./scripts/platform.sh policy
./scripts/platform.sh tenants && ./scripts/platform.sh keda && ./scripts/registry.sh up
./scripts/platform.sh tenant triage && ./scripts/platform.sh tenant voice && ./scripts/platform.sh tenant meetings
uv run python scripts/live_cases.py && uv run python scripts/check_tenancy.py && uv run python scripts/check_voice.py
docker compose up -d floci-az && ./scripts/trust-floci-cert.sh && ./scripts/iac.sh static && ./scripts/iac.sh gate
./scripts/ci-deploy.sh apply && ./scripts/aks.sh settings && ./scripts/aks.sh credentials && ./scripts/aks.sh platform
uv run python scripts/live_cases.py --context aks-aiplat-azure && uv run python scripts/check_fail_closed.py --context aks-aiplat-azure
./scripts/ci-deploy.sh apply --tenants && ./scripts/aks.sh settings && ./scripts/aks.sh stack && ./scripts/aks.sh images
./scripts/aks.sh credentials && ./scripts/aks.sh platform && ./scripts/aks.sh accounts && ./scripts/aks.sh keys triage
./scripts/aks.sh tenant triage && ./scripts/aks.sh seed && uv run python scripts/check_aks_tenants.py --only triage
./scripts/ci-deploy.sh destroy && ./scripts/aks.sh forget
```

## Licence

MIT (see `LICENSE`).