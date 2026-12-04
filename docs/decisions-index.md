# Decisions index

Generated from the headings of [decisions.md](decisions.md) by `scripts/decisions_index.py`; don't edit it by
hand. `tests/unit/test_decisions.py` fails when this file and the headings disagree, or when a number is
missing or used twice.

51 decisions (D1–D51): 20 updated by a later one, 2 with a status of
their own (open questions, workarounds); the rest accepted as written.

| # | Decision | Status |
|---|---|---|
| [D1](decisions.md#d1--scope-one-platform-three-tenants) | Scope: one platform, three tenants | accepted |
| [D2](decisions.md#d2--this-repo-holds-the-platform-tenant-code-stays-in-its-repos) | This repo holds the platform; tenant code stays in its repos | accepted |
| [D3](decisions.md#d3--tenancy-one-namespace-per-tenant-labelled-with-its-owner) | Tenancy: one namespace per tenant, labelled with its owner | accepted |
| [D4](decisions.md#d4--rules-judge-the-workload-not-only-the-pod) | Rules judge the workload, not only the pod | accepted |
| [D5](decisions.md#d5--gatekeeper-rules-as-sources-three-checks-of-the-same-cases) | Gatekeeper, rules as sources, three checks of the same cases | accepted; updated by D21, D36 |
| [D6](decisions.md#d6--images-from-the-platforms-registries-with-a-version) | Images: from the platform's registries, with a version | proven on the cluster (M2, `docs/evidence/m2-tenancy.txt`): `kubectl debug --profile=restricted` with a docker.io image is refused by `platform-allowed-images`, with an MCR image admitted |
| [D7](decisions.md#d7--pod-security-is-pod-security-admission-at-restricted-gatekeeper-makes-it-mandatory) | Pod security is Pod Security Admission at "restricted"; Gatekeeper makes it mandatory | accepted |
| [D8](decisions.md#d8--containers-request-cpu-and-memory-and-limit-memory-no-cpu-limit) | Containers request CPU and memory and limit memory; no CPU limit | accepted |
| [D9](decisions.md#d9--pods-mount-no-kubernetes-api-token) | Pods mount no Kubernetes API token | accepted |
| [D10](decisions.md#d10--admission-fails-closed-for-tenants-never-for-the-cluster-itself) | Admission fails closed for tenants, never for the cluster itself | accepted |
| [D11](decisions.md#d11--the-laptop-cluster-minikube-kubernetes-136-calico) | The laptop cluster: minikube, Kubernetes 1.36, Calico | accepted |
| [D12](decisions.md#d12--tool-versions-in-one-file-gator-pinned-by-checksum) | Tool versions in one file; gator pinned by checksum | accepted |
| [D13](decisions.md#d13--a-decisions-index-from-day-one) | A decisions index from day one | accepted |
| [D14](decisions.md#d14--ci-and-branch-protection-from-the-first-milestone) | CI and branch protection from the first milestone | accepted |
| [D15](decisions.md#d15--tenancy-objects-are-generated-from-one-spec) | Tenancy objects are generated from one spec | accepted |
| [D16](decisions.md#d16--the-platforms-own-tenant-roles-not-the-built-in-ones) | The platform's own tenant roles, not the built-in ones | accepted |
| [D17](decisions.md#d17--quotas-and-limits-caps-no-defaults) | Quotas and limits: caps, no defaults | proven on the cluster (M2, `docs/evidence/m2-tenancy.txt`): Kubernetes 1.36 checks both the ResourceQuota and the LimitRange on `kubectl apply --dry-run=server`, so the five admission cases refuse or admit without creating anything; updated by D32 |
| [D18](decisions.md#d18--network-every-tenant-starts-closed-tenant-policies-stay-inside-the-tenant) | Network: every tenant starts closed; tenant policies stay inside the tenant | accepted; updated by D23, D24, D31 |
| [D19](decisions.md#d19--tenant-role-bindings-grant-tenant-roles-to-that-tenant-only) | Tenant role bindings grant tenant roles to that tenant only | accepted |
| [D20](decisions.md#d20--the-live-tenancy-check) | The live tenancy check | accepted; updated by D21 |
| [D21](decisions.md#d21--evidence-only-from-a-cluster-that-answered-before-and-after-the-run-updates-d5-d20) | Evidence only from a cluster that answered before and after the run | accepted; updates D5, D20 |
| [D22](decisions.md#d22--keda-is-a-platform-component-and-reads-no-tenants-secrets) | KEDA is a platform component, and reads no tenant's Secrets | accepted; updated by D36 |
| [D23](decisions.md#d23--tenant-data-services-on-the-laptop-a-range-on-minikubes-network-updates-d18) | Tenant data services on the laptop: a range on minikube's network | accepted; updates D18 |
| [D24](decisions.md#d24--tenant-ingress-from-platform-namespaces-named-exactly-updates-d18) | Tenant ingress from platform namespaces, named exactly | accepted; updates D18 |
| [D25](decisions.md#d25--tenant-releases-the-tenants-own-chart-at-a-pinned-commit-rendered-and-committed) | Tenant releases: the tenant's own chart at a pinned commit, rendered and committed | accepted; updated by D30 |
| [D26](decisions.md#d26--tenant-secrets-are-the-operators-on-the-laptop-emulator-keys-and-random-host-keys) | Tenant Secrets are the operator's: on the laptop, emulator keys and random host keys | accepted; updated by D35 |
| [D27](decisions.md#d27--the-first-tenant-on-the-laptop-ticket-triage) | The first tenant on the laptop: ticket triage | accepted |
| [D28](decisions.md#d28--the-tenant-check) | The tenant check | accepted |
| [D29](decisions.md#d29--the-platform-registry-on-the-laptop-the-stand-in-for-acr-by-digest-only) | The platform registry on the laptop: the stand-in for ACR, by digest only | accepted; updated by D39 |
| [D30](decisions.md#d30--releases-list-every-image-they-run-updates-d25) | Releases list every image they run | accepted; updates D25 |
| [D31](decisions.md#d31--the-internet-for-download-jobs-by-tenant-on-listed-ports-private-ranges-excepted-updates-d18) | The internet for download Jobs, by tenant, on listed ports, private ranges excepted | accepted; updates D18; updated by D47 |
| [D32](decisions.md#d32--volumes-are-counted-and-capped-per-tenant-updates-d17) | Volumes are counted and capped per tenant | accepted; updates D17 |
| [D33](decisions.md#d33--the-second-tenant-the-voice-assistant) | The second tenant: the voice assistant | accepted |
| [D34](decisions.md#d34--the-third-tenant-the-meeting-summarizer) | The third tenant: the meeting summarizer | accepted |
| [D35](decisions.md#d35--the-operators-secrets-come-from-the-releases-secrets-block-updates-d26) | The operator's Secrets come from the release's `secrets` block | accepted; updates D26 |
| [D36](decisions.md#d36--m5s-choices-for-aks-the-laptops-helm-installs-136-a-public-api-server-for-the-operator-service-bus-premium-updates-d5-d22) | M5's choices for AKS: the laptop's Helm installs, 1.36, a public API server for the operator, Service Bus Premium | accepted; updates D5, D22; updated by D45, D48 |
| [D37](decisions.md#d37--the-spoke-one-vnet-peered-with-project-1s-hub-private-dns-for-every-endpoint) | The spoke: one VNet peered with Project 1's hub, private DNS for every endpoint | accepted |
| [D38](decisions.md#d38--the-cluster-project-4s-aks-in-the-spoke) | The cluster: Project 4's AKS in the spoke | accepted; updated by D45, D47, D49 |
| [D39](decisions.md#d39--the-registry-on-aks-acr-premium-behind-a-private-endpoint-updates-d29) | The registry on AKS: ACR Premium behind a private endpoint | accepted; updates D29; updated by D48, D50 |
| [D40](decisions.md#d40--the-tenants-data-services-private-endpoints-entra-id-only) | The tenants' data services: private endpoints, Entra ID only | accepted; updated by D47, D48, D50 |
| [D41](decisions.md#d41--identities-and-vaults-one-identity-per-tenant-one-vault-per-tenant-with-secrets) | Identities and vaults: one identity per tenant, one vault per tenant with secrets | accepted; updated by D47, D48 |
| [D42](decisions.md#d42--infrastructure-as-code-one-composition-module-a-plan-gate-against-floci-az-ci-deploys) | Infrastructure as code: one composition module, a plan gate against floci-az, CI deploys | accepted; updated by D48, D50 |
| [D43](decisions.md#d43--project-1s-bootstrap-this-repos-federated-credentials-and-six-more-assignable-roles) | Project 1's bootstrap: this repo's federated credentials and six more assignable roles | accepted |
| [D44](decisions.md#d44--what-an-evening-costs-and-what-m5-doesnt-prove) | What an evening costs, and what M5 doesn't prove | accepted |
| [D45](decisions.md#d45--m6s-choices-for-the-first-aks-evening-the-laptop-deploys-two-gatekeeper-controllers-no-entra-groups-yet-updates-d36-d38) | M6's choices for the first AKS evening: the laptop deploys, two Gatekeeper controllers, no Entra groups yet | accepted; updates D36, D38; updated by D47 |
| [D46](decisions.md#d46--the-first-aks-evening-the-platform-alone-as-on-the-laptop-m6) | The first AKS evening: the platform alone, as on the laptop (M6) | accepted |
| [D47](decisions.md#d47--m7s-choices-for-the-tenants-evening-and-the-preflight-fqdn-policies-judged-the-endpoints-subnet-the-tenants-accounts-charts-with-an-azure-mode-updates-d31-d38-d40-d41-d45) | M7's choices for the tenants' evening, and the preflight: FQDN policies judged, the endpoints' subnet, the tenants' accounts, charts with an Azure mode | accepted; updates D31, D38, D40, D41, D45; updated by D49 |
| [D48](decisions.md#d48--m7s-first-evening-stopped-the-event-subscriptions-role-scope-the-operators-ranges-ci-deploys-run-lookup-updates-d36-d39-d40-d41-d42) | M7's first evening stopped: the event subscription's role scope, the operator's ranges, ci-deploy's run lookup | accepted; updates D36, D39, D40, D41, D42; updated by D49 |
| [D49](decisions.md#d49--m7s-second-evening-the-three-tenants-on-aks-through-their-private-endpoints-all-green-destroyed-updates-d38-d47-d48) | M7's second evening: the three tenants on AKS through their private endpoints, all green, destroyed | accepted; updates D38, D47, D48; updated by D50 |
| [D50](decisions.md#d50--no-perpetual-diff-acrs-diagnostic-setting-without-a-destination-type-the-vector-containers-deployment-named-by-its-content-updates-d39-d40-d42-d49) | No perpetual diff: ACR's diagnostic setting without a destination type, the vector container's deployment named by its content | accepted; updates D39, D40, D42, D49; updated by D51 |
| [D51](decisions.md#d51--m8-detections-built-on-the-real-evenings-logs-the-readme-as-a-reference-architecture-no-new-azure-updates-d50) | M8: detections built on the real evenings' logs, the README as a reference architecture, no new Azure | accepted; updates D50 |
