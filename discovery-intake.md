# Discovery intake — tailor the network topology ontology to your real stack

Fill in what you know; leave the rest blank. This turns the generic
enterprise model in `sample-instances.ttl` into your topology.

## 1. First, confirm the word

Your message said "auto discountable". I built the ontology as
**auto-discoverable** — topology pulled automatically from your existing
systems instead of drawn by hand.

- [ ] Yes, auto-discoverable is what I meant
- [ ] No — I meant something else: _______________

## 2. Your stack (the 6 answers that matter most)

| Question | Your answer |
|---|---|
| Graph store preference? (Neptune / Neo4j / GraphDB / undecided) | |
| Network controller? (Meraki / DNA Center / CloudVision / other) | |
| Clouds in use? (AWS / Azure / GCP) | |
| Approx. branches / campuses / DCs / data centers | |
| Equinix metros / cloud interconnects? (e.g. Ashburn, Direct Connect, ExpressRoute) | |
| CMDB? (ServiceNow / other / none) | |

## 3. Three more, if you know them

- SD-WAN vendor / orchestrator: _______________
- ISPs / carriers per site (one or two?): _______________
- **What service graph do your troubleshooting agents use today?**
  (Backstage / ServiceNow CMDB / custom KG / none yet): _______________

## 4. First incident to seed it with

Which real troubleshooting case should the graph prove itself on first?

- [ ] Checkout API can't reach the payment API
- [ ] One ISP down — which branches are affected?
- [ ] Something else: _______________

Send the filled-in answers back and I'll tailor the discovery mappings
in `docs/guide.md` and re-seed `sample-instances.ttl` with your actual
topology.
