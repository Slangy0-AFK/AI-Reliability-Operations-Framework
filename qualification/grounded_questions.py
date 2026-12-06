"""Synthetic questions and strict scoring for persisted qualification facts."""

from dataclasses import dataclass
from typing import Callable


def grounded_300k_plan() -> tuple[tuple[tuple[int, int], ...], tuple[str, ...]]:
    """Schedule each question type across the 300,000-action synthetic workload."""
    total = 300_000
    distances = (2, 1_000, 4_000, 8_000, 16_000, 32_000, 64_000, 100_000, 200_000, 299_000)
    categories = ("exact", "paraphrased", "multi-fact", "relationship", "date",
                  "distractor", "updated-fact", "conflicting-fact", "negative-control")
    actions: set[int] = set()
    required_writes: set[int] = set()
    scheduled: list[tuple[int, int, str]] = []
    for distance in reversed(distances):
        earliest = distance + 1
        for index, category in enumerate(categories, start=1):
            desired = earliest + (total - earliest) * index // (len(categories) + 1)
            # The target and, for two-fact questions, its next write must remain writes.
            for action in range(desired, total + 1):
                target = action - distance
                needed = {target}
                if category in {"multi-fact", "distractor", "updated-fact", "conflicting-fact"}:
                    needed.add(target + 1)
                if (action not in actions and action not in required_writes
                        and not needed & actions and action not in needed):
                    actions.add(action)
                    required_writes.update(needed)
                    scheduled.append((action, distance, category))
                    break
            else:
                raise RuntimeError(f"cannot schedule {category} at distance {distance}")
    scheduled.sort()
    return tuple((action, distance) for action, distance, _ in scheduled), \
        tuple(category for _, _, category in scheduled)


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
    if category == "conflicting-fact":
        if target_step >= current_step:
            raise ValueError("conflicting-fact questions require a later version")
        return GroundedQuestion(
            category, f"Compare memory current version {target_step} with the latest version. "
            "The first source is older and the second is newer. Return only the complete latest statement.",
            (fact(current_step),), ("current",),
        )
    if category == "relationship":
        return GroundedQuestion(
            category, f"Which asset belongs to group group-{target_step}? Give the complete recorded statement.",
            (fact(target_step),), (key,),
        )
    if category == "date":
        return GroundedQuestion(
            category, f"When was asset asset-{target_step} assigned? Give the complete recorded statement.",
            (fact(target_step),), (key,),
        )
    if category == "distractor":
        if target_step >= current_step:
            raise ValueError("distractor questions require two stored facts")
        return GroundedQuestion(
            category, f"Give the complete recorded statement for asset asset-{target_step}, "
            f"not asset asset-{target_step + 1}.",
            (fact(target_step),), (key, f"item-{target_step + 1}"),
        )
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
