import unittest
from datetime import date, datetime
from unittest.mock import patch

from edupage_api.lostfound import LostAndFound, LostItem
from edupage_api.timeline import EventType, TimelineEvent


class FakeEdupage:
    def __init__(self):
        self.subdomain = "example"
        self.is_logged_in = True
        self.data = {}

    def get_user_id(self):
        return "Student-832"


def lost_event(event_id=1, data=None, raw_type="lost", event_type=EventType.LOST_AND_FOUND, text="Lost item"):
    return TimelineEvent(
        event_id=event_id,
        timestamp=datetime(2026, 9, 1, 8),
        text=text,
        author="School",
        recipient="Everyone",
        event_type=event_type,
        additional_data=data or {},
        raw_type=raw_type,
    )


class LostAndFoundTests(unittest.TestCase):
    def test_get_items_parses_notice(self):
        events = [
            lost_event(
                data={
                    "nazov": "Blue umbrella",
                    "popis": "Left in the gym",
                    "miesto": "Gym",
                    "najdene": "1",
                    "stav": "found",
                    "datum": "2026-09-05",
                    "kontakt": "office@example.org",
                    "kategoria": "umbrella",
                }
            ),
            lost_event(
                event_id=2,
                raw_type="sprava",
                event_type=EventType.MESSAGE,
                text="Not lost and found",
            ),
        ]

        with patch(
            "edupage_api.lostfound.TimelineEvents.get_timeline_history",
            return_value=events,
        ):
            items = LostAndFound(FakeEdupage()).get_items(date(2026, 9, 1))

        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item.item_id, 1)
        self.assertEqual(item.title, "Blue umbrella")
        self.assertEqual(item.description, "Left in the gym")
        self.assertEqual(item.location, "Gym")
        self.assertEqual(item.date, datetime(2026, 9, 5))
        self.assertTrue(item.found)
        self.assertTrue(item.is_found)
        self.assertEqual(item.contact, "office@example.org")
        self.assertEqual(item.category, "umbrella")

    def test_search_filters_by_text(self):
        events = [
            lost_event(event_id=1, data={"nazov": "Blue umbrella", "miesto": "Gym"}),
            lost_event(event_id=2, data={"nazov": "Red scarf", "miesto": "Hall"}),
        ]

        with patch(
            "edupage_api.lostfound.TimelineEvents.get_timeline_history",
            return_value=events,
        ):
            items = LostAndFound(FakeEdupage()).search(
                "umbrella", date(2026, 9, 1)
            )

        self.assertEqual([item.item_id for item in items], [1])

    def test_status_word_marks_item_as_lost(self):
        events = [lost_event(data={"nazov": "Phone", "stav": "stratené"})]

        with patch(
            "edupage_api.lostfound.TimelineEvents.get_timeline_history",
            return_value=events,
        ):
            items = LostAndFound(FakeEdupage()).get_items(date(2026, 9, 1))

        self.assertFalse(items[0].found)

    def test_item_object_is_returned_as_is(self):
        item = LostItem(item_id=1, title="Test")
        self.assertIs(LostAndFound(FakeEdupage()).get_item(item), item)


if __name__ == "__main__":
    unittest.main()