# Pension transition sample

This worked domain demonstrates GovernedGraph in the context of the Dutch pension transition. Annelies is a simulated member of a synthetic pension fund. The example explains official information without calculating entitlements, recommending personal choices or claiming future amounts are guaranteed.

The sample uses synthetic data only, is development-only, and is not an actual fund, production pension service or financial/legal advice. It uses the reusable [GovernedGraph framework](../../src/governedgraph), which never imports or defaults to this sample.

## What to explore

| Component | Purpose |
|---|---|
| [Domain catalogue](data/catalogue) | Approved explanation strategies, templates, vocabulary, expert priors and presenter configuration |
| [Approved content](data/content/approved_content.jsonl) | Example passages; the [public-source register](data/content/public_sources_v1.json) records provenance and review limitations |
| [Synthetic member data](data/synthetic) | Example system-of-record values, decision fixtures and learning inputs |
| [Values API](member_values_api) | Read-only deterministic member-value facade; no model-generated entitlement figures |
| [Design-depth agents](docs/agents-design-depth.md) | Additional domain contracts and production integration seams, not deployed administrator integrations |
| [Deployment composition](deployment.json) and [workloads](infra/workloads.bicep) | Explicit Azure deployment selection for this domain |
| [Evaluation cases](evaluation/datasets) and [sample tests](tests) | Synthetic and adversarial scenarios; checked-in cases do not prove a deployed run passed |

## Follow the member journey

1. Annelies authenticates and asks whether the transition changes her payment.
2. The host screens and routes the question, selects an eligible approved explanation style and requests a grounded draft.
3. The deterministic release gate binds current official values and checks the answer before release.
4. On a subsequent verified contact, recent checked dialogue may provide context; the same authority and release checks still apply.
5. Separate governed feedback loops can reorder approved styles using outcome aggregates or propose owner-reviewed improvements to missing or inadequate explanations.

See [how the framework works](../../README.md#how-it-works), [conversation continuity](../../docs/architecture-conversation-continuity.md) and [gap review](../../docs/architecture-gap-review.md).

## Deploy, demonstrate and verify

- Follow the [Azure deployment guide](../../docs/deploying.md) using authorized private delivery inputs; select the pension domain composition explicitly.
- Use the [demo runbook](docs/demo-runbook.md) for the authenticated synthetic presenter and hosted probes. The [recorded example player](docs/media/offline-player.html) is static media, not an offline runtime.
- See [member authentication](docs/api/member-authentication.md), [member values](docs/api/member-values.openapi.yaml) and [contact-centre handover](docs/api/contact-centre.md) for integration contracts.
- Follow the [evaluation contract](../../docs/evaluation.md) and [validation status](../../docs/validation-status.md). Reported development observations appear in the [root README](../../README.md#results-from-the-synthetic-reference-deployment); they are not acceptance evidence.

There is no supported local application, file-backed runtime or offline agent execution. Do not publish private deployment identifiers, credentials, real member records or raw evaluation receipts.

## Domain references

- [Dutch government — Transition to the new pension system](https://www.rijksoverheid.nl/themas/werk/pensioen/overgang-naar-nieuwe-pensioenstelsel).
- [Dutch government — What changes for me under the new pension system?](https://www.rijksoverheid.nl/documenten/vraag-en-antwoord/pensioen/wat-verandert-er-met-het-nieuwe-pensioenstelsel-voor-mij).

The sample is not a substitute for verified scheme-specific information. An authorized content owner must verify applicable sources before approving material for a real fund.
