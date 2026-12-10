# openfigi: find stocks and ETFs by ISIN, WKN or name

- Interface: `https://api.openfigi.com` (`/v3/mapping`, `/v3/search`); the key
  is optional (header `X-OPENFIGI-APIKEY`).
- Used for: `search_instrument`.
- Terms: FIGI identifiers are public domain, their metadata is under the MIT
  licence.
- Result (checked 2026-12-10): **allowed**. Condition: no suggestion of a
  connection to Bloomberg; the service is named factually only.
- Notice in every result: identifiers and listing data from OpenFIGI,
  metadata under the MIT licence.
- Limits the add-on keeps: without a key 25 mapping calls and 5 searches a
  minute; with a free key 250 and 20.
