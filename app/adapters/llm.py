"""Explainer port implementations.

The LLM only NARRATES: it receives the decision's computed numbers and is told not to add
facts. Decisions remain deterministic. With no LLM_API_KEY, no `anthropic` package, or any
error, the rule-based receipt is returned and labelled 'rule-based'.
"""
from __future__ import annotations

import json
from typing import Any

from ..observability import log

LANG_NAMES = {"en": "plain English", "hi": "simple Hindi (Devanagari script)",
              "hinglish": "Hinglish (Hindi written in Latin script mixed with English, as Indian traders speak)"}

SYSTEM = (
    "You are Sentinel's explanation layer for a pre-trade risk guard on Delta Exchange. You receive a JSON object of "
    "facts computed by a deterministic engine. Explain them to a retail futures trader. Rules: use ONLY numbers and "
    "facts present in the JSON; never invent prices, probabilities, outcomes or advice; never promise profit; do not "
    "recommend trades. Keep it under 90 words unless answering a question. If the question cannot be answered from the "
    "facts, say what is unknown. Plain text, no markdown headings."
)


class RuleBasedExplainer:
    def explain(self, facts: dict[str, Any], lang: str, question: str | None = None) -> tuple[str, str]:
        base = facts.get("receipts", {}).get(lang) or facts.get("receipt", "")
        if not question:
            return base, "rule-based"
        return _rule_answer(facts, question) or base, "rule-based"


def _rule_answer(facts: dict[str, Any], q: str) -> str:
    """Deterministic answers to the two most common follow-ups."""
    ql = q.lower()
    checks = facts.get("checks", [])
    if "allow" in ql or "what would" in ql or "kya karna" in ql:
        tips = []
        for c in checks:
            n = c.get("numbers", {})
            if c["status"] not in ("warn", "fail"):
                continue
            if c["id"] == "risk" and c["status"] != "pass":
                tips.append(f"reduce size to {n.get('cap')} contracts or raise the risk budget")
            if c["id"] == "liq" and c["status"] != "pass":
                tips.append(f"use at most {n.get('safe_leverage')}x leverage today")
            if c["id"] == "slip" and c["status"] != "pass":
                tips.append(f"keep size at or below {n.get('cap')} contracts for the live book")
            if c["id"] == "regime" and c["status"] == "fail":
                tips.append("wait for a market regime where this strategy has a positive track record")
            if c["id"] == "drift" and c["status"] == "fail":
                tips.append("wait for the strategy's live results to recover (it resumes automatically)")
            if c["id"] == "hygiene" and c["status"] == "fail":
                tips.append("send a fresh alert with a new id")
        return ("To get ALLOW: " + "; ".join(tips) + ".") if tips else "All checks already pass at this size."
    if "why" in ql:
        bad = [f"{c['name']}: {c['summary']}" for c in checks if c["status"] in ("warn", "fail")]
        return ("Because of: " + " | ".join(bad)) if bad else "Nothing constrained this order."
    return ""


class AnthropicExplainer:
    """Narrates with Claude via the official SDK. Falls back to rule-based on any failure."""

    def __init__(self, api_key: str, model: str, timeout_s: float = 12.0) -> None:
        self.fallback = RuleBasedExplainer()
        self.model = model
        self.client: Any = None
        try:
            import anthropic  # optional dependency
            self.client = anthropic.Anthropic(api_key=api_key, timeout=timeout_s, max_retries=1)
        except Exception as e:  # noqa: BLE001
            log.warning(f"LLM disabled: {type(e).__name__}")

    def explain(self, facts: dict[str, Any], lang: str, question: str | None = None) -> tuple[str, str]:
        if self.client is None:
            return self.fallback.explain(facts, lang, question)
        lean = {k: v for k, v in facts.items() if k != "receipts"}
        prompt = (f"Facts (JSON):\n{json.dumps(lean, default=str)[:12000]}\n\nWrite in {LANG_NAMES.get(lang, 'plain English')}. "
                  + (f"Answer this trader question using only the facts: {question[:500]}" if question
                     else "Explain the decision: what happened, the main reason, and what the trader can change."))
        try:
            resp = self.client.beta.messages.create(
                model=self.model, max_tokens=2000, system=SYSTEM,
                output_config={"effort": "low"},
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                messages=[{"role": "user", "content": prompt}],
            )
            if resp.stop_reason == "refusal":
                return self.fallback.explain(facts, lang, question)
            text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()
            return (text, "model-written") if text else self.fallback.explain(facts, lang, question)
        except Exception as e:  # noqa: BLE001 - graceful degradation
            log.warning(f"LLM call failed, using rule-based text: {type(e).__name__}")
            return self.fallback.explain(facts, lang, question)
