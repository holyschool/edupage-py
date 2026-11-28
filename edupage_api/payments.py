"""Payments and school finances.

EduPage publishes payment notifications on the timeline. This module reads the
``payments``, ``h_financie`` and canteen-credit (``strava_kredit``) events and
turns them into :class:`Payment` objects.

Nothing in this module changes data on EduPage.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from edupage_api.homework import parse_datetime
from edupage_api.module import Module, ModuleHelper
from edupage_api.timeline import EventType, TimelineEvent, TimelineEvents

#: Timeline ``typ`` values that describe a payment or a finance notification.
PAYMENT_TYPES: frozenset[str] = frozenset(
    {
        "payments",
        "payment",
        "finance",
        "financie",
        "h_financie",
        "strava_kredit",
        "kredit",
    }
)

_PAYMENT_EVENT_TYPES: frozenset[EventType | None] = frozenset(
    {
        EventType.PAYMENTS_PUBLISHED,
        EventType.H_FINANCES,
        EventType.FOOD_CREDIT,
    }
)

_AMOUNT = re.compile(r"-?\d+(?:[.,]\d+)?")
_CURRENCY_SYMBOLS = {
    "€": "EUR",
    "eur": "EUR",
    "$": "USD",
    "usd": "USD",
    "kč": "CZK",
    "czk": "CZK",
    "£": "GBP",
    "gbp": "GBP",
}


def _as_str(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _as_bool(value) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0

    text = str(value).strip().casefold()
    if text in {
        "1",
        "true",
        "yes",
        "y",
        "paid",
        "zaplatene",
        "zaplatené",
        "uhradene",
        "uhradené",
        "hotovo",
    }:
        return True
    if text in {
        "0",
        "false",
        "no",
        "n",
        "unpaid",
        "nezaplatene",
        "nezaplatené",
        "neuhradene",
        "neuhradené",
        "open",
        "pending",
    }:
        return False
    if any(word in text for word in ("nezaplat", "neuhrad", "unpaid", "not paid", "pending")):
        return False
    if any(word in text for word in ("zaplat", "uhrad", "paid")):
        return True
    return None


def _parse_amount(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)

    text = str(value).strip().replace("\u00a0", " ").replace(" ", "")
    match = _AMOUNT.search(text)
    if not match:
        return None

    try:
        return float(match.group(0).replace(",", "."))
    except ValueError:
        return None


def _parse_currency(value, source: str | None = None) -> str | None:
    for candidate in (value, source):
        text = _as_str(candidate)
        if not text:
            continue
        lowered = text.casefold()
        for symbol, code in _CURRENCY_SYMBOLS.items():
            if symbol in lowered:
                return code

    text = _as_str(value)
    if text and len(text) <= 5 and text.isalpha():
        return text.upper()
    return None


@dataclass
class Payment:
    """One payment or finance notification."""

    payment_id: int | None
    title: str | None
    amount: float | None = None
    currency: str | None = None
    due_date: datetime | None = None
    paid: bool | None = None
    status: str | None = None
    variable_symbol: str | None = None
    description: str | None = None
    timestamp: datetime | None = None
    event_type: EventType | None = None
    raw_type: str | None = None
    author: object | None = None
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def is_paid(self) -> bool:
        return self.paid is True

    @property
    def is_overdue(self) -> bool:
        return bool(
            self.paid is False
            and self.due_date is not None
            and self.due_date.date() < date.today()
        )


class Payments(Module):
    """Read payment and finance notifications from the timeline."""

    @staticmethod
    def _is_payment(event: TimelineEvent) -> bool:
        raw_type = (event.raw_type or "").strip().lower()
        return raw_type in PAYMENT_TYPES or event.event_type in _PAYMENT_EVENT_TYPES

    def _parse_event(self, event: TimelineEvent) -> Payment | None:
        data = event.additional_data if isinstance(event.additional_data, dict) else {}

        title = (
            _as_str(data.get("nazov"))
            or _as_str(data.get("title"))
            or _as_str(data.get("name"))
            or _as_str(data.get("subject"))
            or _as_str(event.text)
        )
        description = (
            _as_str(data.get("popis"))
            or _as_str(data.get("details"))
            or _as_str(data.get("description"))
            or _as_str(data.get("poznamka"))
            or _as_str(data.get("note"))
        )

        amount_raw = (
            data.get("suma")
            if data.get("suma") is not None
            else data.get("amount")
            if data.get("amount") is not None
            else data.get("price")
            if data.get("price") is not None
            else data.get("castka")
            if data.get("castka") is not None
            else data.get("value")
            if data.get("value") is not None
            else data.get("celkom")
            if data.get("celkom") is not None
            else data.get("total")
            if data.get("total") is not None
            else data.get("kredit")
            if data.get("kredit") is not None
            else data.get("credit")
        )
        amount = _parse_amount(amount_raw)
        if amount is None and isinstance(event.text, str):
            lowered = event.text.casefold()
            if any(
                marker in lowered
                for marker in ("€", "eur", "$", "usd", "kč", "czk", "suma", "amount")
            ):
                amount = _parse_amount(event.text)

        currency = _parse_currency(
            data.get("mena") or data.get("currency") or data.get("valuta"),
            _as_str(amount_raw) or _as_str(event.text),
        )

        paid = _as_bool(
            data.get("zaplatene")
            if data.get("zaplatene") is not None
            else data.get("paid")
            if data.get("paid") is not None
            else data.get("uhradene")
            if data.get("uhradene") is not None
            else data.get("ispaid")
            if data.get("ispaid") is not None
            else data.get("paymentstatus")
            if data.get("paymentstatus") is not None
            else data.get("stav")
            if data.get("stav") is not None
            else data.get("status")
        )

        status = _as_str(data.get("stav") or data.get("status"))
        if status is None and paid is not None:
            status = "paid" if paid else "unpaid"

        due_date = (
            parse_datetime(data.get("splatnost"))
            or parse_datetime(data.get("duedate"))
            or parse_datetime(data.get("dueDate"))
            or parse_datetime(data.get("due"))
            or parse_datetime(data.get("datum"))
            or parse_datetime(data.get("date"))
            or event.event_time
        )

        if title is None and description is None and amount is None:
            return None

        return Payment(
            payment_id=event.event_id,
            title=title,
            amount=amount,
            currency=currency,
            due_date=due_date,
            paid=paid,
            status=status,
            variable_symbol=_as_str(
                data.get("vs")
                or data.get("variabilny_symbol")
                or data.get("variablesymbol")
                or data.get("variableSymbol")
                or data.get("symbol")
            ),
            description=description,
            timestamp=event.timestamp,
            event_type=event.event_type,
            raw_type=event.raw_type,
            author=event.author,
            raw={"event": event, "data": data},
        )

    @ModuleHelper.logged_in
    def get_payments(self, date_from: date | None = None) -> list[Payment]:
        """Get payment/finance notifications, newest first.

        Args:
            date_from (Optional[datetime.date]): First day to read. Defaults to
                30 days ago.

        Returns:
            list[Payment]: Payment notifications.
        """

        if date_from is None:
            date_from = date.today() - timedelta(days=30)

        events = TimelineEvents(self.edupage).get_timeline_history(date_from)
        payments = [
            payment
            for payment in (
                self._parse_event(event)
                for event in events
                if self._is_payment(event)
            )
            if payment is not None
        ]

        payments.sort(
            key=lambda payment: payment.timestamp or datetime.min,
            reverse=True,
        )
        return payments

    @ModuleHelper.logged_in
    def get_finances(self, date_from: date | None = None) -> list[Payment]:
        """Alias for :meth:`get_payments`."""

        return self.get_payments(date_from)

    @ModuleHelper.logged_in
    def get_unpaid(self, date_from: date | None = None) -> list[Payment]:
        """Get payments that EduPage reports as not paid."""

        return [
            payment
            for payment in self.get_payments(date_from)
            if payment.paid is False
        ]

    @ModuleHelper.logged_in
    def get_payment(self, payment: Payment | int | str) -> Payment | None:
        """Find one payment by object or timeline id."""

        if isinstance(payment, Payment):
            return payment

        wanted = str(payment)
        for candidate in self.get_payments(date_from=date.today() - timedelta(days=365)):
            if str(candidate.payment_id) == wanted:
                return candidate
        return None