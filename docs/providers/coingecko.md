# coingecko: crypto prices and daily history

The adapter works in two modes: with the owner's free Demo key, or without a
key through CoinGecko's keyless API. Every result says which in
`metadata.extras.coingecko_keyless`, carries `metadata.extras.storage_allowed:
false` in both modes, and `metadata.extras.scheduled_polling_allowed: false`
when keyless. The service is not among the default services: the owner adds
`coingecko` to the services setting, with or without a key.

- Interface: `https://api.coingecko.com/api/v3` (`/search` to find a coin's
  CoinGecko id by symbol, `/simple/price`, `/coins/{id}/market_chart` with
  `interval=daily`), the Demo key in the header `x-cg-demo-api-key`; keyless
  the same URLs without the header
  ([Demo authentication](https://docs.coingecko.com/demo/reference/authentication),
  [Keyless Public API](https://docs.coingecko.com/docs/keyless-public-api),
  checked 2026-12-11).
- Used for: `crypto_quote`, `crypto_history` (daily only), and `indicators`
  on coins.
- Terms: [API Terms of Service](https://www.coingecko.com/en/api_terms),
  "Latest Version: 5 Sept 2025". The keyless API falls under the same terms
  (Keyless Public API page: "Usage of both Coingecko and GeckoTerminal keyless
  endpoints is governed by the Coingecko API Terms of Service").
  - Attribution (4.4): "displaying prominently the message “Powered by
    Coingecko” in a legible font … no smaller than font size 10", and no use
    of the brand that suggests the product is "endorsed, sponsored by or
    howsoever associated with Coingecko" (4.5).
  - Caching and storage (6.1): "We do not encourage caching or storage of
    Data. However, if you must cache or store Data: You should refresh the
    cache at least every 24 hours". Beyond that, no duplicating or storing
    "except as expressly permitted" (6.2).
  - Keyless API: "designed for quick testing"; "not recommended for
    production environments"; "not suitable for production workloads,
    scheduled polling, or high-frequency updates".
  - No clause on AI or machine use.
- Result (checked 2026-12-11): **allowed with conditions**. Every result
  carries the notice "Powered by Coingecko"; nothing is stored (restrictive
  reading, plan 3g), only a short in-memory reuse; keyless use only on the
  owner's explicit choice and only for occasional requests, never for
  scheduled or background polling.
- How the add-on keeps to the keyless condition: `coingecko` is never active
  by default, so it answers only when the owner has added it. The add-on
  cannot tell a tool call that an automation repeats from a single request,
  so keyless results say `scheduled_polling_allowed: false` and the notice
  says the same; an agent setting up a recurring job must use a Demo key or
  another service.
- Notices in every result: "Powered by Coingecko"; CoinGecko data may not be
  stored, keyless not for scheduled polling.
- Plans ([pricing](https://www.coingecko.com/en/api/pricing), checked
  2026-12-11): Demo free, 10,000 call credits a month, 100 calls a minute,
  "Attribution required", data "from 60 sec". Keyless: "~5 calls/min
  (dynamic, varies by server load)", one pool per IP address.
- Data: `/search` sorts coins by market cap; symbols are not unique, so the
  adapter takes the best-ranked coin with exactly the requested symbol and
  says so in a warning when others share it. Daily history is one close
  price per day at 00:00 UTC plus volume, no open, high or low (the OHLC
  endpoint gives 4-day candles beyond 30 days); Demo and keyless history
  reach back 365 days.
- Errors: 429 is reported as the quota; other answers are mapped by HTTP
  status and CoinGecko's documented error codes (10002, 10010, 10011 key;
  10005 plan; 10014 parameter). CoinGecko's own message text is not passed
  on.
- Limits the add-on keeps: 5 calls a minute keyless, 100 with a Demo key;
  prices are reused in memory for 60 seconds (CoinGecko refreshes Demo and
  keyless prices every 60 seconds), a symbol's coin id for one hour.
