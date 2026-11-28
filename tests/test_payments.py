import unittest
from datetime import date, datetime
from unittest.mock import patch

from edupage_api.payments import Payment, Payments
from edupage_api.timeline import EventType, TimelineEvent


class FakeEdupage:
    def __init__(self):
        self.subdomain = "example"
        self.is_logged_in = True
        self.data = {}

    def get_user_id(self):
        return "Student-832"


def payment_event(event_id=1, raw_type="payments", event_type=EventType.PAYMENTS_PUBLISHED, data=None, text="Payment"):
    return TimelineEvent(
        event_id=event_id,
        timestamp=datetime(2026, 9, 1, 8),
        text=text,
        author="School",
        recipient="Parent",
        event_type=event_type,
        additional_data=data or {},
        raw_type=raw_type,
    )


class PaymentTests(unittest.TestCase):
    def test_get_payments_parses_amount_currency_and_state(self):
        events = [
            payment_event(
                data={
                    "nazov": "Trip to Vienna",
                    "suma": "12,50 €",
                    "splatnost": "2026-09-30",
                    "zaplatene": "0",
                    "vs": "123456",
                    "popis": "Bus and museum",
                }
            ),
            payment_event(
                event_id=2,
                raw_type="sprava",
                event_type=EventType.MESSAGE,
                text="Not a payment",
            ),
        ]

        with patch(
            "edupage_api.payments.TimelineEvents.get_timeline_history",
            return_value=events,
        ):
            payments = Payments(FakeEdupage()).get_payments(date(2026, 9, 1))

        self.assertEqual(len(payments), 1)
        payment = payments[0]
        self.assertEqual(payment.payment_id, 1)
        self.assertEqual(payment.title, "Trip to Vienna")
        self.assertEqual(payment.amount, 12.5)
        self.assertEqual(payment.currency, "EUR")
        self.assertEqual(payment.due_date, datetime(2026, 9, 30))
        self.assertFalse(payment.paid)
        self.assertEqual(payment.status, "unpaid")
        self.assertEqual(payment.variable_symbol, "123456")
        self.assertEqual(payment.description, "Bus and museum")
        self.assertTrue(payment.is_overdue)

    def test_paid_status_words_are_understood(self):
        events = [
            payment_event(
                data={"nazov": "Lunch", "suma": "3.50", "stav": "zaplatené"}
            )
        ]

        with patch(
            "edupage_api.payments.TimelineEvents.get_timeline_history",
            return_value=events,
        ):
            payments = Payments(FakeEdupage()).get_payments(date(2026, 9, 1))

        self.assertTrue(payments[0].paid)
        self.assertFalse(payments[0].is_overdue)

    def test_get_unpaid_filters_paid_payments(self):
        events = [
            payment_event(event_id=1, data={"nazov": "A", "suma": "1", "paid": "0"}),
            payment_event(event_id=2, data={"nazov": "B", "suma": "2", "paid": "1"}),
        ]

        with patch(
            "edupage_api.payments.TimelineEvents.get_timeline_history",
            return_value=events,
        ):
            payments = Payments(FakeEdupage()).get_unpaid(date(2026, 9, 1))

        self.assertEqual([payment.payment_id for payment in payments], [1])

    def test_finance_helper_type_is_included(self):
        events = [
            payment_event(
                event_id=3,
                raw_type="h_financie",
                event_type=EventType.H_FINANCES,
                data={"nazov": "Account statement", "suma": "-4.20"},
            )
        ]

        with patch(
            "edupage_api.payments.TimelineEvents.get_timeline_history",
            return_value=events,
        ):
            payments = Payments(FakeEdupage()).get_finances(date(2026, 9, 1))

        self.assertEqual(payments[0].amount, -4.2)

    def test_payment_object_is_returned_as_is(self):
        payment = Payment(payment_id=1, title="Test")
        self.assertIs(Payments(FakeEdupage()).get_payment(payment), payment)


if __name__ == "__main__":
    unittest.main()