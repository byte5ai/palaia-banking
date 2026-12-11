# Test fixtures

Every test runs against fixtures; no test calls a live service.

## Made up

All values in these fixtures are invented. They keep the JSON shape the
adapters read, with round-ish numbers and consistent timestamps; they are not
copies, excerpts or rewrites of a real response.

- `alphavantage/`, `coinmarketcap/`, `coingecko/`, `eodhd/`, `kraken/`,
  `massive/`, `cointracking/getbalance.json`, `cointracking/getgains.json`
- `coingecko/rate_limited.json`, `coingecko/plan_restricted.json`,
  `coingecko/wrong_key.json`: error bodies with CoinGecko's documented error
  codes and invented text, which the adapter must never pass on.
- `massive/not_authorized.json`, `massive/rate_limited.json`,
  `massive/unknown_key.json`: error bodies in Massive's documented shape
  (`status` plus a message); the messages are invented and marked
  `PROVIDER-TEXT`, so a test can check that none reaches the user.
- `alphavantage/error_*.json`, `alphavantage/information_*.json`,
  `alphavantage/note_frequency.json`: Alpha Vantage's HTTP-200 error answers
  (one `Error Message`, `Information` or `Note` field) with invented text
  marked "Made-up test text".
- `cointracking/no_key.json`, `cointracking/sign_incorrect.json`: the short
  error bodies of CoinTracking's API (an error code and a message).
- `indicators/reference.json`: a made-up price series with expected indicator
  values. `indicators/make_reference.py` generates it from the textbook
  definitions; it is independent of `palaia_finance` and must stay so.
  Regenerate with `python3 tests/fixtures/indicators/make_reference.py`.

## Openly licensed

- `openfigi/`: OpenFIGI data (public domain / MIT).
- `frankfurter/`: ECB reference rates, free to reuse.

## Rule

Recorded provider responses do not go into this repo. Most providers' terms
forbid storing or redistributing their data, and the repo is public. A new
adapter gets made-up fixtures in the provider's documented shape; only data
under an open licence may be recorded, and its source and licence go in this
file.
