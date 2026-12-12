"""Validate the bridge's normalized rows; row errors never echo bank content."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Row(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, hide_input_in_errors=True)


class Account(Row):
    account_id: str = Field(pattern=r"^[0-9a-f]{24}$")
    iban: str | None = None
    number: str | None = None
    type: str | None = None
    currency: str | None = None
    balance: float | None = None
    balance_currency: str | None = None
    balance_time: datetime | None = None


class CashTransaction(Row):
    date: date | None
    value_date: date | None
    amount: float
    currency: str
    reference: str | None
    reversal: bool
    text: str | None
    usage: list[str] | None


class Holding(Row):
    isin: str | None
    wkn: str | None
    name: str | None
    quantity: float = Field(ge=0)
    quantity_type: Literal["units", "nominal"]
    price: float | None = Field(default=None, ge=0)
    currency: str | None
    price_type: Literal["money", "percent"]
    price_time: datetime | None
    statement_time: datetime | None


class DepotTransaction(Row):
    isin: str | None
    wkn: str | None
    name: str | None
    reference: str | None
    type: Literal["buy", "sell", "delivery_in", "delivery_out", "dividend"] | None
    date: date | None
    value_date: date | None
    quantity: float | None
    amount: float | None
    currency: str | None
    reversal: bool
    text: str | None
    accrued_interest: float | None
    quantity_type: Literal["units", "nominal"]
    indicator: int


ROW_TYPES = {
    "accounts": Account,
    "transactions": CashTransaction,
    "holdings": Holding,
    "depot_transactions": DepotTransaction,
}
