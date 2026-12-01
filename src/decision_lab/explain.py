"""Grounded explanation layer (WP6).

Explanations are deterministic templates over a ``facts`` dict whose values
are copied from engine outputs. :func:`verify_grounded` enforces that every
number in the text equals (within 0.5) a numeric fact. An optional injected
LLM callable may paraphrase, but its output is rejected if it introduces any
ungrounded number or raises. No LLM SDK is used or required.

Amounts are rendered with the rupee sign by :func:`fmt_inr`. That text is for
files and the API only; CLIs print ASCII ("INR") instead.
"""

from __future__ import annotations

import json
import re
from typing import Callable, Literal

from pydantic import BaseModel

from .behaviour import due_day
from .evidence import InvoiceCounterfactualSet, action_label
from .models import Invoice, Scenario, SimulationResult

MIN_HISTORY_INVOICES = 5

LLMCallable = Callable[[str], str]

# Display parser (ignores ids such as INV-006 and ISO dates). Used by numbers_in_text only.
_NUMBER_RE = re.compile(r"(?<![\w-])-?\d[\d,]*(?:\.\d+)?(?![\w-])")

# Strict grounding tokenizer: every digit run counts, even when glued to letters or a
# currency sign (INR99999, 99999rupees, Rs.5000), with e-notation and Indian/Western
# scale words applied (99k, 5 lakh, 20 crore, 2 mn). String facts (ids) are removed
# from the text first, so ids like "1001" or "INV/2026/001" never count as numbers.
_SCALE_WORDS = {
    "k": 1e3,
    "thousand": 1e3,
    "lakh": 1e5,
    "lakhs": 1e5,
    "lac": 1e5,
    "lacs": 1e5,
    "crore": 1e7,
    "crores": 1e7,
    "cr": 1e7,
    "mn": 1e6,
    "million": 1e6,
    "bn": 1e9,
    "billion": 1e9,
}
_STRICT_NUMBER_RE = re.compile(
    r"(?<![\d.])(?P<sign>(?<![\w])-)?(?P<mantissa>\d(?:[\d,]*\d)?(?:\.\d+)?)"
    r"(?:[eE](?P<exp>[+-]?\d+))?"
    r"(?:\s*(?P<scale>thousand|lakhs?|lacs?|crores?|cr|mn|million|bn|billion|k)(?![A-Za-z]))?",
    re.IGNORECASE,
)


class EvidenceSufficiency(BaseModel):
    status: Literal["sufficient", "insufficient"]
    reasons: list[str]
    history_invoice_count: int | None


class Explanation(BaseModel):
    subject: str
    text: str
    facts: dict[str, float | int | str]
    sufficiency: EvidenceSufficiency | None = None
    source: Literal["template", "llm"] = "template"
    llm_rejected: bool = False
    # False when a template could not be verified and a number-free fallback text was used.
    grounded: bool = True


def assess_evidence(invoice: Invoice, min_history: int = MIN_HISTORY_INVOICES) -> EvidenceSufficiency:
    """Insufficient when the buyer's settled-invoice history is unknown or below ``min_history``."""
    count = invoice.history_invoice_count
    if count is None:
        return EvidenceSufficiency(
            status="insufficient",
            reasons=["no payment history recorded for this buyer"],
            history_invoice_count=None,
        )
    if count < min_history:
        return EvidenceSufficiency(
            status="insufficient",
            reasons=[f"buyer history has {count} settled invoices; minimum is {min_history}"],
            history_invoice_count=count,
        )
    return EvidenceSufficiency(status="sufficient", reasons=[], history_invoice_count=count)


def fmt_inr(x: float) -> str:
    """Rupee amount for files/API (never print this to a Windows console)."""
    return f"₹{x:,.0f}"


def fmt_num(x: float | int) -> str:
    if isinstance(x, int):
        return f"{x:,d}"
    return f"{x:,.0f}"


def numbers_in_text(text: str) -> list[float]:
    """Numeric tokens in ``text`` (commas stripped; ids like INV-006 and ISO dates ignored)."""
    return [float(token.replace(",", "")) for token in _NUMBER_RE.findall(text)]


def _numeric_facts(facts: dict) -> list[float]:
    return [
        float(value)
        for value in facts.values()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    ]


def _strip_string_facts(text: str, facts: dict) -> str:
    """Remove string facts that contain digits (ids) from ``text`` at token boundaries."""
    values = sorted(
        {v for v in facts.values() if isinstance(v, str) and any(ch.isdigit() for ch in v)},
        key=len,
        reverse=True,
    )
    for value in values:
        pattern = r"(?<![\w.,/-])" + re.escape(value) + r"(?![\w/-]|[.,]\d)"
        text = re.sub(pattern, " ", text)
    return text


def grounding_tokens(text: str, facts: dict | None = None) -> list[tuple[str, float, float]]:
    """``(token, value, tolerance)`` for every number in ``text`` after removing string facts.

    Tolerance is half a unit of the last written digit times the scale, capped at
    2% of the value, with a floor of 0.5 (0.5 for ``1,234``; 3,200 for ``1.6 lakh``).
    """
    cleaned = _strip_string_facts(text, facts or {})
    out: list[tuple[str, float, float]] = []
    for match in _STRICT_NUMBER_RE.finditer(cleaned):
        mantissa = match.group("mantissa").replace(",", "")
        decimals = len(mantissa.split(".")[1]) if "." in mantissa else 0
        scale = 1.0
        if match.group("exp"):
            scale *= 10.0 ** int(match.group("exp"))
        if match.group("scale"):
            scale *= _SCALE_WORDS[match.group("scale").lower()]
        value = float(mantissa) * scale
        if match.group("sign"):
            value = -value
        # Half a unit of the last written digit, but never looser than 2% of the value
        # (so "2 lakh" does not ground 1,60,123 while "1.6 lakh" does).
        tolerance = max(0.5, min(0.5 * (10.0 ** -decimals) * scale, 0.02 * abs(value)))
        out.append((match.group(0).strip(), value, tolerance))
    return out


def verify_grounded(text: str, facts: dict) -> list[str]:
    """Numbers in ``text`` that do not equal a numeric fact (within the written precision).

    String facts (ids) are removed first; digits glued to letters or currency
    signs and scaled forms (k, lakh, crore, mn, bn, e-notation) are all checked.
    """
    allowed = _numeric_facts(facts)
    bad: list[str] = []
    for token, value, tolerance in grounding_tokens(text, facts):
        if not any(abs(value - fact) <= tolerance for fact in allowed):
            bad.append(token)
    return bad


def _checked(explanation: Explanation, fallback_text: str) -> Explanation:
    """Never raise: an unverifiable template falls back to number-free text."""
    if not verify_grounded(explanation.text, explanation.facts):
        return explanation
    text = fallback_text
    if verify_grounded(text, explanation.facts):
        text = "Explanation withheld: its numbers could not be verified against the engine facts."
    return explanation.model_copy(update={"text": text, "grounded": False})


def explain_invoice_action(
    cf: InvoiceCounterfactualSet,
    invoice: Invoice,
    scenario: Scenario,
    planned_day: int,
) -> Explanation:
    """Why the recommended action was chosen for one invoice (template)."""
    wait = cf.outcome_for("WAIT")
    chosen = cf.outcome_for(cf.recommended_action, cf.recommended_source)
    for outcome in (wait, chosen):
        if not outcome.feasible or outcome.minimum_cash is None:
            raise ValueError(
                f"Cannot explain {invoice.invoice_id}: outcome {outcome.action} is infeasible "
                f"({outcome.infeasible_reason})"
            )
    label = action_label(cf.recommended_action, cf.recommended_source)
    sufficiency = assess_evidence(invoice)
    facts: dict[str, float | int | str] = {
        "invoice_id": invoice.invoice_id,
        "buyer_id": invoice.buyer_id,
        "action": cf.recommended_action,
        "label": label,
        "planned_day": int(planned_day),
        "due_day": int(due_day(invoice, scenario)),
        "wait_shortfall_days": int(wait.cash_shortfall_days),
        "wait_minimum_cash": wait.minimum_cash,
        "shortfall_days": int(chosen.cash_shortfall_days),
        "minimum_cash": chosen.minimum_cash,
        # Incremental cost of this invoice's action versus waiting on it (rest of plan fixed).
        "cost": (chosen.financing_cost + chosen.follow_up_cost) - (wait.financing_cost + wait.follow_up_cost),
        "min_history": MIN_HISTORY_INVOICES,
    }
    prefix = ""
    if sufficiency.status == "insufficient":
        if sufficiency.history_invoice_count is None:
            facts["history_invoice_count"] = "unknown"
            prefix = (
                f"Insufficient evidence: no payment history is recorded for {invoice.buyer_id} "
                f"(minimum {fmt_num(MIN_HISTORY_INVOICES)} settled invoices). "
            )
        else:
            facts["history_invoice_count"] = int(sufficiency.history_invoice_count)
            prefix = (
                f"Insufficient evidence: {invoice.buyer_id} has {fmt_num(int(sufficiency.history_invoice_count))} "
                f"settled invoices in history (minimum {fmt_num(MIN_HISTORY_INVOICES)}). "
            )
    else:
        facts["history_invoice_count"] = int(sufficiency.history_invoice_count or 0)
    text = (
        f"{prefix}{label} selected for {invoice.invoice_id}. "
        f"Planned payment day {fmt_num(int(planned_day))} (due day {fmt_num(int(facts['due_day']))}). "
        f"Waiting leaves {fmt_num(int(wait.cash_shortfall_days))} days below the buffer with minimum cash "
        f"{fmt_inr(wait.minimum_cash)}. This action leaves {fmt_num(int(chosen.cash_shortfall_days))} days and "
        f"minimum cash {fmt_inr(chosen.minimum_cash)}"
    )
    if cf.recommended_action == "WAIT":
        text += " at no added cost."
    else:
        text += f" at an added cost of {fmt_inr(float(facts['cost']))} versus waiting on this invoice."
    fallback = (
        ("Insufficient evidence: buyer history is below the minimum. " if prefix else "")
        + f"{label} selected for {invoice.invoice_id}. The supporting numbers are in the facts."
    )
    return _checked(
        Explanation(subject=invoice.invoice_id, text=text, facts=facts, sufficiency=sufficiency),
        fallback,
    )


def explain_policy_comparison(
    results: list[SimulationResult], invoices: list[Invoice], scenario: Scenario
) -> Explanation:
    """Summarize a policy comparison on one simulated payment realization."""
    if not results:
        raise ValueError("No results to explain")
    best = min(
        results,
        key=lambda r: (
            r.metrics.cash_shortfall_days,
            r.metrics.financing_cost + r.metrics.follow_up_cost,
            r.policy,
        ),
    )
    cheapest_zero = [
        r for r in results if r.metrics.cash_shortfall_days == 0
    ]
    facts: dict[str, float | int | str] = {
        "policy_count": len(results),
        "best_policy": best.policy,
        "best_shortfall_days": int(best.metrics.cash_shortfall_days),
        "best_cost": best.metrics.financing_cost + best.metrics.follow_up_cost,
        "best_minimum_cash": best.metrics.minimum_cash,
        "min_history": MIN_HISTORY_INVOICES,
    }
    wait = next((r for r in results if r.policy == "wait"), None)
    total_value = sum(i.amount for i in invoices)
    thin_value = sum(i.amount for i in invoices if assess_evidence(i).status == "insufficient")
    facts["receivable_value"] = total_value
    facts["insufficient_history_value"] = thin_value

    parts: list[str] = []
    if total_value > 0 and thin_value > 0.5 * total_value:
        parts.append(
            f"Insufficient evidence: {fmt_inr(thin_value)} of {fmt_inr(total_value)} receivable value comes from "
            f"buyers with fewer than {fmt_num(MIN_HISTORY_INVOICES)} settled invoices or no recorded history."
        )
    parts.append(
        f"Across {fmt_num(len(results))} policies on one simulated payment realization, {best.policy} has the "
        f"fewest days below the buffer ({fmt_num(int(best.metrics.cash_shortfall_days))}) with minimum cash "
        f"{fmt_inr(best.metrics.minimum_cash)} at a financing and follow-up cost of {fmt_inr(float(facts['best_cost']))}."
    )
    if wait is not None:
        facts["wait_shortfall_days"] = int(wait.metrics.cash_shortfall_days)
        facts["wait_minimum_cash"] = wait.metrics.minimum_cash
        parts.append(
            f"Doing nothing (wait) leaves {fmt_num(int(wait.metrics.cash_shortfall_days))} days below the buffer "
            f"and minimum cash {fmt_inr(wait.metrics.minimum_cash)}."
        )
    if cheapest_zero:
        cheapest = min(
            cheapest_zero, key=lambda r: (r.metrics.financing_cost + r.metrics.follow_up_cost, r.policy)
        )
        facts["cheapest_no_shortfall_policy"] = cheapest.policy
        facts["cheapest_no_shortfall_cost"] = cheapest.metrics.financing_cost + cheapest.metrics.follow_up_cost
        parts.append(
            f"The cheapest policy with no days below the buffer is {cheapest.policy} at "
            f"{fmt_inr(float(facts['cheapest_no_shortfall_cost']))}."
        )
    text = " ".join(parts)
    fallback = (
        ("Insufficient evidence: most receivable value has thin buyer history. " if text.startswith("Insufficient") else "")
        + f"{best.policy} has the fewest days below the buffer. The supporting numbers are in the facts."
    )
    return _checked(Explanation(subject="policy_comparison", text=text, facts=facts), fallback)


def explain_with_llm(base: Explanation, llm: LLMCallable) -> Explanation:
    """Optionally paraphrase with an injected LLM; reject ungrounded output.

    The prompt carries the facts JSON and the template text. If the callable
    raises, returns non-text, or introduces a number not in the facts, the
    template explanation is returned with ``llm_rejected=True``.
    """
    prompt = (
        "Facts (JSON):\n"
        + json.dumps(base.facts, ensure_ascii=False, sort_keys=True)
        + "\n\nDraft explanation:\n"
        + base.text
        + "\n\nRewrite the explanation for a small-business owner. Use only these numbers. "
        "If the draft starts with 'Insufficient evidence', keep that opening."
    )
    try:
        output = llm(prompt)
    except Exception:  # noqa: BLE001 - any LLM failure falls back to the template
        return base.model_copy(update={"llm_rejected": True})
    if not isinstance(output, str) or not output.strip() or verify_grounded(output, base.facts):
        return base.model_copy(update={"llm_rejected": True})
    if base.text.startswith("Insufficient evidence") and not output.lstrip().startswith("Insufficient evidence"):
        return base.model_copy(update={"llm_rejected": True})
    return base.model_copy(update={"text": output.strip(), "source": "llm"})
