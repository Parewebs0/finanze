from infrastructure.categorizer.jev_client import (
    assignments_from_answers,
    choice_question,
    key_hint,
)


def test_key_hint_keeps_only_the_last_four_characters():
    assert key_hint("sk-or-v1-secret-abcd") == "••••abcd"
    assert key_hint("abcd") == "••••"


def test_choice_question_offers_the_analysis_categories():
    question = choice_question("tx-1")
    assert question["type"] == "choice"
    assert "groceries" in question["criteria"]
    assert "uncategorized" in question["criteria"]
    assert "`payments.tx-1`" in question["instructions"]
    # Income is classified by the engine
    assert "salary" not in question["criteria"]
    assert "Outflow only" in question["criteria"]["groceries"]


def test_assignments_ignore_unknown_categories():
    assigned = assignments_from_answers(
        {
            "a": {"type": "choice", "choice": "groceries", "confidence": 0.8},
            "b": {"type": "choice", "choice": "not-a-category", "confidence": 0.9},
            "c": {"type": "noul", "noul": 0.2},
        },
        ["a", "b", "c"],
    )
    assert [(item.id, item.category, item.confidence) for item in assigned] == [
        ("a", "groceries", 0.8)
    ]
