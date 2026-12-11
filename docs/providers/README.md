# Market data services: terms checks

Admission rule 3b of [the plan](../plan.md): before an adapter ships, the
provider's terms are checked, especially for clauses on AI and machine use,
redistribution, storage and required notices. One page per service holds the
result and its date. The `coverage` tool names the page of every service
(`terms_check`), and each adapter passes the notices listed here on in every
result.

| Service | Key | Result | Checked |
|---|---|---|---|
| [frankfurter](frankfurter.md) | none | allowed, notices | 2026-12-10 |
| [openfigi](openfigi.md) | optional | allowed, notices | 2026-12-10 |
| [kraken](kraken.md) | none | allowed for personal use | 2026-12-10 |
| [eodhd](eodhd.md) | required | allowed for personal use | 2026-12-10 |
| [massive](massive.md) | required | allowed for personal use, conditions; no storage | 2026-12-11 |
| [alphavantage](alphavantage.md) | required | allowed for personal, non-commercial use | 2026-12-11 |
| [coinmarketcap](coinmarketcap.md) | optional | allowed for personal use; keyless without storage | 2026-12-10 |
| [coingecko](coingecko.md) | optional (Demo) | allowed with conditions: attribution, no storage; keyless not for polling | 2026-12-11 |
| [cointracking](cointracking.md) | key and secret | allowed, owner's own data | 2026-12-10 |

Services not yet checked are tracked in byte5ai/palaia-finance#10.
