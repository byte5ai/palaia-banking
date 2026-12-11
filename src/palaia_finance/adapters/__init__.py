"""The adapters, one module per service. A service is added or removed with
one pull request that carries the result of its terms check (plan 3b, 9.5)."""

from __future__ import annotations

from .alphavantage import AlphaVantage
from .base import Adapter
from .coingecko import CoinGecko
from .coinmarketcap import CoinMarketCap
from .cointracking import CoinTracking
from .eodhd import Eodhd
from .frankfurter import Frankfurter
from .kraken import Kraken
from .massive import Massive
from .openfigi import OpenFigi

#: Every adapter the add-on ships, by service id.
ALL_ADAPTERS: dict[str, type[Adapter]] = {
    cls.name: cls
    for cls in (
        Eodhd,
        Massive,
        AlphaVantage,
        Frankfurter,
        OpenFigi,
        Kraken,
        CoinMarketCap,
        CoinGecko,
        CoinTracking,
    )
}
