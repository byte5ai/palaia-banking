# palaia finance add-on

A [palaia](https://github.com/byte5ai/palaia) add-on for your AI's finances.
This first version brings market data: prices, history and indicators for
stocks, ETFs, currencies and crypto, from market data services you activate
yourself, for every AI app connected to palaia. The portfolio, watchlists and
read-only bank access follow; the plan is in [docs/plan.md](docs/plan.md).

## Tools

All tools only read.

| Tool | What it returns |
|---|---|
| `coverage` | Which services are active, ready or missing a key, what each covers, their limits and notices |
| `search_instrument` | Stocks, ETFs and other securities by name, ISIN, WKN or ticker |
| `quote` | The latest price of a security (by ISIN, or symbol and exchange MIC) |
| `history` | Price bars of a security (1m, 5m, 1h, 1d, 1w, 1mo) |
| `indicators` | SMA, EMA, RSI, MACD, Bollinger bands or ATR, computed from the fetched history of a security or coin |
| `fx_convert` | An amount in another currency, at the ECB reference rate of a day |
| `crypto_quote` | The latest price of a coin |
| `crypto_history` | Price bars of a coin |
| `crypto_portfolio` | Your own CoinTracking portfolio: balances or gains per coin |

Every answer has the same shape: `data` (the result), `provider` (the
service that answered), `warnings` (each with a `code`, for example
`assumption`, `quota`, `not_covered`, `credentials_missing`, `row_dropped`),
`metadata` (time, delay, the services tried, the notices the service
requires) and `error` (set instead of `data` when nothing could answer).
Prices carry their currency and unit; London prices in pence say so.

## Services and settings

The add-on asks the services in the order of the **Market data services**
setting and moves on when one cannot answer. Without any key the add-on
works with `frankfurter, openfigi, kraken, coinmarketcap`.

| Service | Key | Tools | Terms |
|---|---|---|---|
| `frankfurter` | none | `fx_convert` | [ECB reference rates](docs/providers/frankfurter.md) |
| `openfigi` | optional | `search_instrument` | [identifiers](docs/providers/openfigi.md) |
| `kraken` | none | `crypto_quote`, `crypto_history` | [personal use](docs/providers/kraken.md) |
| `eodhd` | EODHD API key | `search_instrument`, `quote`, `history` | [personal use](docs/providers/eodhd.md) |
| `massive` | Massive API key | `search_instrument`, `quote` (previous close), `history` (daily); US only | [personal use, conditions](docs/providers/massive.md) |
| `alphavantage` | Alpha Vantage API key | `search_instrument`, `quote` (end of day), `history` (daily) | [personal, non-commercial use](docs/providers/alphavantage.md) |
| `coinmarketcap` | optional | `crypto_quote` | [personal use](docs/providers/coinmarketcap.md) |
| `coingecko` | optional (free Demo key) | `crypto_quote`, `crypto_history` | [attribution, no storage](docs/providers/coingecko.md) |
| `cointracking` | CoinTracking API key and secret | `crypto_portfolio` | [your own data](docs/providers/cointracking.md) |

`coingecko` is not active by default: add it to the setting if you want it.
Without a key it uses CoinGecko's keyless API, which is only for occasional
requests, not for scheduled polling; a free Demo key lifts that.

To use a keyed service, add its name to the setting and enter its key; the
keys are stored in palaia's secret store. Each service's plan limits are
shown next to its key in palaia's install form, for example EODHD's free plan
of 20 calls a day. `coverage` tells your AI what is missing.

## How it runs

palaia's add-on supervisor runs the image `ghcr.io/byte5ai/palaia-finance`
with a read-only root filesystem as uid 1000, a named volume at `/data`, a
tmpfs at `/tmp`, at most 1 GiB of memory and 512 processes, and internet
access. The MCP server answers on port 8940 at `/mcp` (streamable HTTP),
health on `/healthz`. palaia's catalog entry for the add-on is
[catalog-entry.json](catalog-entry.json). Request URLs are never logged,
since some services take the key as a URL parameter.

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT
