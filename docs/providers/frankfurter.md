# frankfurter: ECB reference rates

- Interface: `https://api.frankfurter.dev/v2/rates` with `providers=ecb`; no key.
- Used for: `fx_convert`.
- Terms: the Frankfurter API is open source under the MIT licence; the rates
  are the European Central Bank's euro reference rates.
- Result (checked 2026-12-10): **allowed**. Conditions: name the ECB as the
  source and say that conversions between two non-euro currencies are
  calculated from the euro rates.
- Notices in every result: the ECB as source, cross rates calculated,
  reference rates are not trading rates.
- Limits the add-on keeps: 60 calls a minute; answers are reused for an hour
  (the ECB publishes once a working day).
