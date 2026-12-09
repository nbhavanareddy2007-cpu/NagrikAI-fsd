import unittest

from app.utils.date_parser import (
    compute_remind_at_iso,
    is_validated_actionable_deadline,
    parse_document_date,
    resolve_deadline_iso_date,
)


class DocumentDateTests(unittest.TestCase):
    def test_parses_unambiguous_indian_numeric_date(self):
        self.assertEqual(parse_document_date("24/06/2026"), "2026-06-24")

    def test_rejects_ambiguous_numeric_date(self):
        self.assertIsNone(parse_document_date("05/06/2026"))

    def test_rejects_invalid_calendar_date(self):
        self.assertIsNone(parse_document_date("2026-02-30"))

    def test_resolves_month_name_date(self):
        self.assertEqual(parse_document_date("15 June 2026"), "2026-06-15")

    def test_computes_one_day_reminder_in_ist(self):
        self.assertEqual(
            compute_remind_at_iso("2026-06-24", "one_day_before"),
            "2026-06-23T03:30:00Z",
        )

    def test_rejects_invalid_reminder_inputs(self):
        with self.assertRaises(ValueError):
            compute_remind_at_iso("not-a-date", "one_day_before")
        with self.assertRaises(ValueError):
            compute_remind_at_iso("2026-06-24", "invalid-offset")
        with self.assertRaises(ValueError):
            compute_remind_at_iso("2026-06-24", "custom")
        with self.assertRaises(ValueError):
            compute_remind_at_iso("2026-06-24", "custom", "not-a-datetime")


class ActionableDeadlineTests(unittest.TestCase):
    def setUp(self):
        self.deadline = {
            "date_type": "payment_deadline",
            "original_date_text": "24/06/2026",
            "date_text": "24/06/2026",
            "normalized_date": "2026-06-24",
            "surrounding_context": "Payment is due by 24/06/2026.",
            "associated_action": "Payment",
            "is_actionable_deadline": True,
            "is_inferred": False,
            "confidence": "high",
        }

    def test_accepts_grounded_explicit_deadline(self):
        context = self.deadline["surrounding_context"]
        self.assertTrue(is_validated_actionable_deadline(self.deadline, context))
        self.assertEqual(resolve_deadline_iso_date(self.deadline), "2026-06-24")

    def test_rejects_date_of_birth(self):
        birth_date = {
            **self.deadline,
            "date_type": "birth_date",
        }
        self.assertFalse(is_validated_actionable_deadline(birth_date))

    def test_rejects_unconfirmed_or_inferred_deadline(self):
        unconfirmed = {**self.deadline, "is_actionable_deadline": False}
        inferred = {**self.deadline, "is_inferred": True}
        self.assertFalse(is_validated_actionable_deadline(unconfirmed))
        self.assertFalse(is_validated_actionable_deadline(inferred))

    def test_rejects_unquoted_deadline_context(self):
        self.assertFalse(
            is_validated_actionable_deadline(
                self.deadline,
                "The document is dated 24/06/2026.",
            )
        )

    def test_rejects_ambiguous_or_mismatched_normalized_date(self):
        ambiguous = {
            **self.deadline,
            "original_date_text": "05/06/2026",
            "date_text": "05/06/2026",
        }
        mismatched = {**self.deadline, "normalized_date": "2026-06-25"}
        self.assertFalse(is_validated_actionable_deadline(ambiguous))
        self.assertFalse(is_validated_actionable_deadline(mismatched))


if __name__ == "__main__":
    unittest.main()
