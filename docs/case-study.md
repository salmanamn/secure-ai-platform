# Case study: secure AI platform

Project 7, the capstone of the Cloud AI Architect portfolio. The architecture is in the
[README](../README.md#reference-architecture); every decision is in [decisions.md](decisions.md), every number below
links to the evidence the scripts wrote.

## The problem

Three earlier projects each ran on Azure on their own: ticket triage (Functions, Service Bus, Cosmos DB vector
search), an Arabic voice assistant (AKS) and a meeting summarizer (Functions, Event Grid). Each had its own way in,
and none had private networking. The capstone asks whether one Kubernetes platform can host all three as tenants
that can't reach or change each other, where no tenant holds a key, every data service is private, and a bad
workload is refused when it is applied, not found later. The same checks had to pass on a laptop cluster and on
AKS ([D1](decisions.md)), and Azure could only be used an evening at a time, created and destroyed by CI.

## What was built

- **Admission:** Gatekeeper 3.23.1 installed from Helm, seven rules that judge workloads and not only pods, every
  case checked three ways: Rego in the unit tests, gator in CI, a live cluster ([D4–D10](decisions.md)).
- **Tenancy:** a namespace per tenant with its quota, limits, the platform's own roles and deny-all network
  policies, generated from one spec ([D15–D19](decisions.md)).
- **Tenants:** each tenant's own chart at a pinned commit and every image by digest, rendered, committed and held to
  every rule with no exemption; KEDA as a platform component ([D22](decisions.md), [D25](decisions.md),
  [D30](decisions.md), [D33](decisions.md), [D34](decisions.md)).
- **Azure as code:** a spoke peered with Project 1's hub; AKS 1.36 with Entra ID, workload identity, Key Vault CSI
  and Cilium; ACR, Service Bus, Cosmos DB, storage and Azure OpenAI behind private endpoints; a vault and an
  identity per tenant. 104 resources in one Terraform composition, gated against the floci-az emulator
  ([D37–D42](decisions.md)).
- **Two AKS evenings:** the platform alone (M6), then the three tenants end to end (M7), each applied and destroyed
  by CI the same night ([D46](decisions.md), [D49](decisions.md)).
- **Detections:** four Sentinel rules for the platform in
  [kql-threat-detection-lab](https://github.com/salmanamn/kql-threat-detection-lab), written after reading what the
  evenings had logged and run on those logs ([D51](decisions.md)).

## Three decisions

1. **Admission fails closed for tenants, never for the cluster** ([D10](decisions.md), [D36](decisions.md),
   [D45](decisions.md)). AKS's Azure Policy add-on runs Gatekeeper fail-open by design, so the platform installs
   Gatekeeper itself, with the webhook's failure policy at `Fail` and two controllers on AKS. Failing closed has a
   price, and the laptop paid it early: a stopped Gatekeeper blocked Helm's own ClusterRole for the Gatekeeper
   upgrade, a deadlock. Since then the webhook sees only the kinds the rules judge, and never `kube-system` or
   `keda`. On AKS, with one controller deleted, 5 of 5 compliant pods were admitted; with none, a tenant's pod was
   refused while `kube-system`, `keda` and a ClusterRole went through ([fail-closed](evidence/m6-fail-closed.txt)).
2. **No tenant holds a key; the network is the second line** ([D40](decisions.md), [D41](decisions.md),
   [D47](decisions.md)). Every data service has local auth and its public endpoint off. Each tenant, and KEDA, signs
   in as its own workload identity with roles at the narrowest scope, and the Functions hosts' keys come from the
   tenant's vault through the CSI driver. The endpoints share one subnet, so the network would let a tenant reach
   another's endpoint: Entra ID and the data roles are what keep it out, and the laptop was refused by the
   meetings account's firewall before any permission was looked at ([refused](evidence/m7-refused-aks.txt)). The
   narrowest scope broke once: Event Grid checks its sender role on the whole storage account, so a role on the
   queue alone failed however long it waited, and it moved to the account ([D48](decisions.md)).
3. **CI applies the exact plan that passed the gate** ([D42](decisions.md), [D48](decisions.md),
   [D50](decisions.md)). Every pull request plans the whole stack against floci-az, then Checkov, 46 Conftest rules
   and 63 broken plans that must each be denied (65 since D48). On Azure, a read-only identity plans, a person
   approves, and the apply identity applies that encrypted plan and nothing else; the laptop never runs Terraform
   against Azure. The gate missed one thing: a plan right after the clean apply still showed two changes, values
   that Azure reads back differently. D50 fixed both, and no evening has followed to prove it.

## Results

| What | Result | Evidence |
|---|---|---|
| Admission on AKS | 67/67 cases, the 13 FQDN cases live for the first time | [m7-admission-aks](evidence/m7-admission-aks.txt) |
| Fail closed on AKS | 11/11 checks, two controllers | [m6-fail-closed](evidence/m6-fail-closed.txt) |
| Tenancy: RBAC, quotas, network, debug | 52/52 checks, the same as on minikube | [m7-tenancy-aks](evidence/m7-tenancy-aks.txt) |
| Workload identity | 4/4: three tenants and KEDA, no Secret | [m7-identity-aks](evidence/m7-identity-aks.txt) |
| Triage end to end | 21/21: gpt-5.4-mini over Cosmos DB vector search, one ticket escalated, one flagged as a prompt injection | [m7-triage-aks](evidence/m7-triage-aks.txt) |
| Meetings end to end | 14/14: blob → Event Grid → queue → KEDA → Whisper → summary | [m7-meetings-aks](evidence/m7-meetings-aks.txt) |
| Voice end to end | 9/9, a spoken question answered and spoken back in 3.38 s | [m7-voice-aks](evidence/m7-voice-aks.txt) |
| Private only | 1/1: the laptop refused by the meetings account | [m7-refused-aks](evidence/m7-refused-aks.txt) |
| Infrastructure | 104 resources planned, 46 of 46 rules pass, 63/63 broken plans denied | [m5-iac-gate](evidence/m5-iac-gate.txt), [m7-deploy](evidence/m7-deploy.txt) |
| Tests that must fail | 60/60 weakened policies, tenancy objects and releases caught | [m7-policy-must-fail](evidence/m7-policy-must-fail.txt) |

## Cost

Read from the bill after each evening, not estimated ([D46](decisions.md), [D49](decisions.md)): **0.9792 USD** for
the platform alone ([m6-cost](evidence/m6-cost.txt)) and **6.3260 USD** for the tenants' two evenings, the stopped
first one included ([m7-cost](evidence/m7-cost.txt)). Service Bus Premium is 3.9160 USD of it, 62 %: it is the tier
with private endpoints, and it bills by the hour from creation, so the evening that stopped paid for it too. At
D36's 0.979 USD an hour it would be about 715 USD a month always on, the first line to argue about in production,
before the cluster. Since 2026-12-08 nothing runs: the lab's Azure footprint was retired with
[secure-landing-zone](https://github.com/salmanamn/secure-landing-zone)'s roots (its D28).

## What I would change

- **Spend one more evening on what is still unproven:** the plan right after an apply must say `0 to change`
  ([D50](decisions.md)), and the four detections must raise live Sentinel incidents ([D51](decisions.md)).
- **Take the operator off the internet.** The API server, the registry and the vaults answer four of the ISP's
  blocks, tens of thousands of addresses, each still needing Entra ID and a role ([D48](decisions.md),
  [D49](decisions.md)). A private cluster reached from a runner or a jump host in the hub
  ([D36](decisions.md)) removes the address question.
- **Real groups for tenant admins.** The RBAC matrix is checked by impersonation; on AKS its group names match
  nobody, and the operator is the only person ([D45](decisions.md), [D47](decisions.md)).
- **Deploy the platform from Git, not from the laptop.** CI applies only the Azure resources; Helm and kubectl run
  from the operator's laptop ([D45](decisions.md)). GitOps would make the cluster's state as reviewable as the
  Terraform.
- **Give it a production shape:** one node in one zone on the Free tier is an evening's platform
  ([D49](decisions.md)). System and user pools across zones, the Standard tier, and an endpoints subnet per tenant
  so the network says what the roles say.
