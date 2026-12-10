"""OpenFIGI, against recorded responses (2026-12-10)."""

from __future__ import annotations

import httpx
import pytest
import respx
from conftest import fixture

from palaia_finance.adapters.base import NotCovered, QuotaExceeded
from palaia_finance.adapters.openfigi import BASE, OpenFigi, isin_valid
from palaia_finance.models import SearchRequest


def _adapter(env=None):
    return OpenFigi(env or {}, httpx.AsyncClient())


def _raw(endpoint, body, asked):
    return {"endpoint": endpoint, "body": body, "asked": asked}


@pytest.mark.parametrize(
    ("value", "ok"),
    [
        ("DE0007164600", True),
        ("IE00B4L5Y983", True),
        ("US0378331005", True),
        ("DE0007164601", False),
        ("DE000716460", False),
    ],
)
def test_isin_check_digit(value, ok):
    assert isin_valid(value) is ok


def test_params_choose_mapping_or_search():
    a = _adapter()
    assert a.search_instrument_params(SearchRequest(query="de0007164600"))["body"] == [
        {"idType": "ID_ISIN", "idValue": "DE0007164600"}
    ]
    assert a.search_instrument_params(SearchRequest(query="716460"))["body"] == [
        {"idType": "ID_WERTPAPIER", "idValue": "716460"}
    ]
    assert a.search_instrument_params(SearchRequest(query="siemens energy")) == {
        "endpoint": "search",
        "body": {"query": "siemens energy"},
    }
    with pytest.raises(NotCovered, match="check digit"):
        a.search_instrument_params(SearchRequest(query="DE0007164601"))


def test_isin_lookup_ranks_known_exchanges_first_and_truncates():
    asked = [{"idType": "ID_ISIN", "idValue": "DE0007164600"}]
    res = _adapter().search_instrument_transform(
        _raw("mapping", fixture("openfigi/isin_sap.json"), asked),
        SearchRequest(query="DE0007164600", limit=5),
    )
    insts = res.data.instruments
    assert [i.exchange for i in insts] == ["XETR", "XFRA", "XSTU", "XMUN", "XDUS"]
    assert all(i.isin == "DE0007164600" and i.symbol == "SAP" and i.type == "stock" for i in insts)
    assert insts[0].extras["openfigi_exch_code"] == "GY"
    assert res.extras["listings_found"] == 263
    assert res.warnings[0].code == "truncated"


def test_etf_on_xetra():
    asked = [{"idType": "ID_ISIN", "idValue": "IE00B4L5Y983", "micCode": "XETR"}]
    res = _adapter().search_instrument_transform(
        _raw("mapping", fixture("openfigi/isin_etf_xetr.json"), asked),
        SearchRequest(query="IE00B4L5Y983"),
    )
    (inst,) = res.data.instruments
    assert (inst.symbol, inst.exchange, inst.type) == ("EUNL", "XETR", "etf")


def test_wkn_lookup_has_no_isin():
    asked = [{"idType": "ID_WERTPAPIER", "idValue": "716460"}]
    res = _adapter().search_instrument_transform(
        _raw("mapping", fixture("openfigi/wkn_sap.json"), asked), SearchRequest(query="716460")
    )
    assert res.data.instruments and all(i.isin is None for i in res.data.instruments)


def test_search_by_name_and_type_filter():
    raw = _raw("search", fixture("openfigi/search_siemens_energy.json"), {"query": "x"})
    res = _adapter().search_instrument_transform(raw, SearchRequest(query="siemens energy"))
    assert res.data.instruments[0].name == "SIEMENS ENERGY AG"
    bonds = _adapter().search_instrument_transform(
        raw, SearchRequest(query="siemens energy", type="bond")
    )
    assert len(bonds.data.instruments) == 4
    assert {i.type for i in bonds.data.instruments} == {"bond"}
    with pytest.raises(NotCovered, match="no listing of type crypto"):
        _adapter().search_instrument_transform(
            raw, SearchRequest(query="siemens energy", type="crypto")
        )


def test_unknown_isin_is_not_covered():
    asked = [{"idType": "ID_ISIN", "idValue": "DE0000000017"}]
    with pytest.raises(NotCovered, match="no listing found"):
        _adapter().search_instrument_transform(
            _raw("mapping", fixture("openfigi/isin_unknown.json"), asked),
            SearchRequest(query="DE0000000017"),
        )


def test_rows_without_ticker_are_dropped_with_a_warning():
    body = [
        {
            "data": [
                {"figi": "BBG1", "ticker": None},
                {"figi": "BBG2", "ticker": "X", "exchCode": "GY"},
            ]
        }
    ]
    res = _adapter().search_instrument_transform(
        _raw("mapping", body, [{"idType": "ID_WERTPAPIER", "idValue": "A1B2C3"}]),
        SearchRequest(query="A1B2C3"),
    )
    assert [i.symbol for i in res.data.instruments] == ["X"]
    assert res.warnings[0].code == "row_dropped"


@pytest.mark.anyio
@respx.mock
async def test_fetch_sends_key_and_json():
    route = respx.post(f"{BASE}/v3/mapping").mock(
        return_value=httpx.Response(200, json=fixture("openfigi/isin_etf_xetr.json"))
    )
    res = await _adapter({"OPENFIGI_API_KEY": "k"}).run(
        "search_instrument", SearchRequest(query="IE00B4L5Y983")
    )
    assert res.data.instruments[0].symbol == "EUNL"
    sent = route.calls[0].request
    assert sent.headers["X-OPENFIGI-APIKEY"] == "k"
    assert sent.headers["Content-Type"] == "application/json"


@pytest.mark.anyio
@respx.mock
async def test_429_is_a_quota_error():
    respx.post(f"{BASE}/v3/search").mock(
        return_value=httpx.Response(429, headers={"retry-after": "42"})
    )
    with pytest.raises(QuotaExceeded, match="Retry in 42 s"):
        await _adapter().run("search_instrument", SearchRequest(query="sap"))


def test_limits_depend_on_the_key():
    assert _adapter().search_limiter.calls == 5
    assert _adapter({"OPENFIGI_API_KEY": "k"}).search_limiter.calls == 20
