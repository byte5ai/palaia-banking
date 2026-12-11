# Changelog

All notable changes to this add-on. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[SemVer](https://semver.org/).

## [0.1.0] - unreleased

### Added

- Market data as read-only MCP tools: `coverage`, `search_instrument`,
  `quote`, `history`, `indicators`, `fx_convert`, `crypto_quote`,
  `crypto_history`, `crypto_portfolio`, with one answer shape (data,
  provider, warnings, metadata, error).
- Services: frankfurter (ECB rates), openfigi, kraken and coinmarketcap
  (keyless public API) without a key; eodhd and cointracking with the owner's
  key, coinmarketcap with a key for its API terms and higher limits. The setting
  `services` chooses them and their order.
- Service coingecko (opt-in, free Demo key optional): `crypto_quote` and daily
  `crypto_history`; every result carries "Powered by Coingecko" and is marked
  as not storable, keyless results also as not for scheduled polling.
- Indicators SMA, EMA, RSI, MACD, Bollinger bands and ATR, checked against
  reference values from an independent implementation of the textbook
  definitions (`tests/fixtures/indicators/make_reference.py`).
- Service massive (formerly Polygon.io) with the owner's key: US stocks and
  ETFs, search, previous close and daily history from the free Stocks Basic
  endpoints.
- Service alphavantage (Alpha Vantage, with the owner's key): stock and ETF
  search, end-of-day quotes and daily history; personal, non-commercial use,
  25 calls a day with a free key.
- Terms check per service in `docs/providers/`.
- Container image for linux/amd64 and linux/arm64 under palaia's add-on
  posture, smoke test, and palaia's catalog entry with its check.
