"""
Defensive answer parsing + confidence-weighted voting.

Design choices that matter for reliability:
- An unparseable / errored / timed-out model ABSTAINS. It never casts a wrong
  vote. A non-answer is strictly better than a confident wrong answer.
- Votes are weighted by (model_weight * confidence). This lets two confident
  models outweigh three unsure ones.
- Ties fall through a deterministic ladder so the result is reproducible.
"""
import re
from dataclasses import dataclass, field
from typing import Optional

# Matches a standalone option letter in many shapes:
#   "B", "B)", "(b)", "Answer: C", "The answer is D.", "Option A"
_LETTER_RE = re.compile(
    r"""(?ix)
    (?:^|\b|answer\s*[:\-]?\s*|option\s*|is\s+)
    \(?\s*([A-E])\s*\)?
    (?:\b|[.\s)]|$)
    """
)


@dataclass
class ModelResult:
    model_id: str
    weight: float
    raw: str = ""
    answer: Optional[str] = None      # normalized A-E or None (abstain)
    answer_text: str = ""             # full verbatim text of the chosen option
    confidence: float = 0.6           # 0..1
    latency_ms: int = 0
    question_echo: str = ""           # what the model thinks it read
    error: Optional[str] = None


def parse_answer(text: str) -> Optional[str]:
    """Pull the first plausible option letter out of arbitrary model text."""
    if not text:
        return None
    # Prefer an explicit "answer: X" if present.
    m = re.search(r"(?i)answer\s*[:\-]?\s*\(?\s*([A-E])\b", text)
    if m:
        return m.group(1).upper()
    m = _LETTER_RE.search(text.strip())
    if m:
        return m.group(1).upper()
    # Last resort: a single bare letter response.
    s = text.strip()
    if len(s) == 1 and s.upper() in "ABCDE":
        return s.upper()
    return None


@dataclass
class VoteOutcome:
    answer: Optional[str]
    answer_text: str = ""                          # full text of the winning option
    scores: dict = field(default_factory=dict)   # letter -> weighted score
    voters: int = 0                               # models that actually voted
    agreement: float = 0.0                        # winner share of cast weight
    decided_reason: str = ""


def tally(results: list[ModelResult], best_model_id: Optional[str] = None) -> VoteOutcome:
    scores: dict[str, float] = {}
    voters = 0
    for r in results:
        if r.answer is None:
            continue
        voters += 1
        scores[r.answer] = scores.get(r.answer, 0.0) + r.weight * max(0.05, r.confidence)

    if not scores:
        return VoteOutcome(answer=None, decided_reason="no_votes")

    total = sum(scores.values())
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    top_letter, top_score = ranked[0]

    # Tie-break ladder.
    reason = "weighted_majority"
    tied = [l for l, s in ranked if abs(s - top_score) < 1e-9]
    if len(tied) > 1:
        # 1) prefer the answer given by the highest-accuracy (best) model
        if best_model_id:
            for r in results:
                if r.model_id == best_model_id and r.answer in tied:
                    top_letter = r.answer
                    reason = "tie_break_best_model"
                    break
        else:
            reason = "tie_unresolved"

    agreement = scores[top_letter] / total if total else 0.0

    # Pick the full option text to display: prefer the best model's text if it
    # voted for the winner, else the highest-confidence voter for that letter.
    answer_text = ""
    winners = [r for r in results if r.answer == top_letter and r.answer_text]
    if winners:
        best = None
        for r in winners:
            if best_model_id and r.model_id == best_model_id:
                best = r
                break
        if best is None:
            best = max(winners, key=lambda r: r.confidence)
        answer_text = best.answer_text

    return VoteOutcome(
        answer=top_letter,
        answer_text=answer_text,
        scores=scores,
        voters=voters,
        agreement=round(agreement, 3),
        decided_reason=reason,
    )
