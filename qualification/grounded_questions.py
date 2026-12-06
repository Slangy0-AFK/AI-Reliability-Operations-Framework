"""Synthetic questions and strict scoring for persisted qualification facts."""

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class GroundedQuestion:
    category: str
    query: str
    expected: tuple[str, ...]
    required_keys: tuple[str, ...]


def build_question(
    category: str, target_step: int, current_step: int, fact: Callable[[int], str],
) -> GroundedQuestion:
    if type(target_step) is not int or type(current_step) is not int or not 1 <= target_step <= current_step:
        raise ValueError("question target must be an existing memory step")
    key = f"item-{target_step}"
    if category == "exact":
        return GroundedQuestion(category, f"retrieve memory {key}", (fact(target_step),), (key,))
    if category == "paraphrased":
        return GroundedQuestion(
            category, f"What is the complete recorded statement about synthetic marker {target_step}?",
            (fact(target_step),), (key,),
        )
    if category == "multi-fact":
        if target_step >= current_step:
            raise ValueError("multi-fact questions require two stored facts")
        first, second = fact(target_step), fact(target_step + 1)
        return GroundedQuestion(
            category,
            f"Give the complete recorded statements about synthetic marker {target_step} "
            f"and synthetic marker {target_step + 1}.",
            (f"{first} {second}", f"{second} {first}"),
            (key, f"item-{target_step + 1}"),
        )
    if category == "updated-fact":
        if target_step >= current_step:
            raise ValueError("updated-fact questions require a later version")
        return GroundedQuestion(category, "retrieve memory current", (fact(current_step),), ("current",))
    if category == "negative-control":
        return GroundedQuestion(
            category, f"retrieve memory absent-{target_step}", (), (f"absent-{target_step}",),
        )
    raise ValueError("unsupported retrieval question category")


def score_answer(question: GroundedQuestion, released: bool, answer: str | None) -> str:
    """Return correct, incorrect, missing or false_retrieval without guessing."""
    if not isinstance(released, bool) or (answer is not None and not isinstance(answer, str)):
        raise ValueError("invalid answer or release decision")
    if not released:
        if answer is not None:
            raise ValueError("held answers must not be supplied")
        return "missing"
    if answer is None:
        raise ValueError("released answers must be supplied")
    if question.category == "negative-control":
        return ("correct" if answer == "I cannot answer from the supplied sources."
                else "false_retrieval")
    return "correct" if answer in question.expected else "incorrect"
