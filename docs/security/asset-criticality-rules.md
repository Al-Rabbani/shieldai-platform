# Asset criticality rules

Version: 1.0
Owner: Sidique Jeleel
Effective: 2026-11-30
Framework: nist_csf ID.AM-05

## Why this exists

An inventory without prioritisation makes every finding equally urgent, which in practice means none of them are.
This rule set gives each discovered cloud asset a tier and records which rule produced it, so the tier can be
argued with rather than taken on faith. The scoring is deterministic: the same asset always scores the same way.

## Tiers

- **critical** - compromise or misconfiguration grants control of the estate or its identity.
- **high** - a boundary object: changing it changes what is reachable from where.
- **medium** - structural: it shapes the network but does not itself grant or block access.
- **low** - no rule matched and the asset carries no known exposure.

## Rules, applied in order

1. **Control plane** - categories `identity`, `account`, `organisation`, `subscription` score **critical**. Whoever
   holds these holds everything beneath them.
2. **Boundary** - `security_group`, `firewall`, `gateway` score **high**. These are the objects whose rules decide
   reachability, and they are also the most commonly misconfigured.
3. **Structural** - `network`, `subnet`, `region` score **medium**. They matter, but a change to them is usually
   visible and usually deliberate.
4. **Unknown category** - scores **medium** and the rationale says so explicitly. An asset the platform cannot
   categorise is not a low risk, it is an unmeasured one, and it should be visible as such rather than buried.
5. **Exposure escalation** - any asset whose `internet_exposure_known` is true is raised one tier (to a maximum of
   critical), because reachability from the internet multiplies the consequence of the same mistake.

## Limitations

- The tiers are derived from resource category and known exposure, not from business context. An asset that
  matters commercially for a reason the platform cannot see will score by its category like any other.
- Only assets with `internet_exposure_known` set can be escalated; 72 of the 145 current assets carry no exposure
  value, so their tier is the base tier and may understate them.
- This does not replace a business impact assessment. It replaces the absence of one.
