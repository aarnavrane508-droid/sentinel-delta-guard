"""Rule-based decision receipts in English, Hindi and Hinglish.

These are deterministic and built only from the decision's computed numbers. An optional LLM
narrator (outside the core) may rephrase them; this module is the always-available fallback.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .types import Decision, ProtectionPlan

LANGS = ("en", "hi", "hinglish")


def _num(d: Decision, check_id: str, key: str, default: Any = None) -> Any:
    for c in d.checks:
        if c.id == check_id:
            return c.numbers.get(key, default)
    return default


def _changes(d: Decision) -> tuple[str, str]:
    r, a = d.requested, d.approved
    size = f"{r.size} → {a.size} contracts" if a.size < r.size else ""
    lev = f"{r.leverage}× → {a.leverage}×" if a.size > 0 and a.leverage < r.leverage else ""
    return size, lev


def _reduce_note(d: Decision) -> str:
    if not d.reduce_size:
        return ""
    held = "long" if d.existing_position > 0 else "short"
    return (f" {d.reduce_size} of these contracts close your existing {abs(d.existing_position)}-contract {held} "
            f"(reduce-only, always allowed).")


def receipt_en(d: Decision) -> str:
    return _receipt_en(d) + _reduce_note(d)


def _receipt_en(d: Decision) -> str:
    side = "long" if d.requested.side == "buy" else "short"
    edge = _num(d, "regime", "edge")
    n = _num(d, "regime", "n_cell")
    reg = d.regime.label
    size, lev = _changes(d)
    prefix = ""
    if d.mode == "observe" and d.computed_action != d.action:
        prefix = f"[Observe mode: Sentinel would {d.computed_action}, original order passed through.] "
    if d.fail_closed:
        return f"Blocked (fail-closed). {d.checks[0].summary} No order was sent."
    if d.reduce_size and d.approved.size == d.reduce_size:
        return (f"Allowed as a position reduction: {d.reduce_size} contracts, sent reduce-only."
                + (" New exposure is blocked." if d.approved.size < d.requested.size else ""))
    if d.action == "BLOCK":
        if d.binding_check.startswith("Duplicate"):
            c = next(c for c in d.checks if c.id == "hygiene")
            return f"Blocked. {c.detail} No order was sent."
        if d.binding_check.startswith("Strategy edge") and edge is not None:
            return (f"Blocked. The market is in a '{reg}' regime. Your strategy has {n} comparable past trades here "
                    f"and its shrunk expected edge is {edge * 100:+.2f}% per trade, so the {side} order was not sent. "
                    f"It is paper-tracked so you can see later what blocking it saved or cost.")
        if d.binding_check.startswith("Live vs backtest"):
            return ("Blocked. Live results have fallen far enough below the backtest that the strategy is paper-only "
                    "until it recovers. No order was sent.")
        return f"Blocked by '{d.binding_check}'. No order was sent."
    if d.action == "RESIZE":
        parts = ", ".join(p for p in (size, lev) if p)
        why = next((c.detail for c in d.checks if c.name == d.binding_check), "")
        extra = " (resize-only mode: a would-be block was kept at minimum size)" if "MODE_RESIZE_ONLY" in d.reason_codes else ""
        return f"{prefix}Resized: {parts}{extra}. Main reason: {d.binding_check.lower()}. {why} The {side} trade still goes through."
    if edge is not None:
        return (f"{prefix}Allowed. Positive expected edge in '{reg}' markets ({edge * 100:+.2f}% per trade over {n} comparable "
                f"trades), and the order fits your risk budget, leverage and Delta's live order book.")
    return f"{prefix}Allowed. The order passed all seven checks."


def receipt_hi(d: Decision) -> str:
    side = "लॉन्ग" if d.requested.side == "buy" else "शॉर्ट"
    edge = _num(d, "regime", "edge")
    size, lev = _changes(d)
    if d.fail_closed:
        return "रोका गया (फ़ेल-क्लोज़्ड)। लाइव डेटा या सिस्टम जाँच विफल रही, इसलिए कोई ऑर्डर नहीं भेजा गया।"
    if d.action == "BLOCK":
        if d.binding_check.startswith("Duplicate"):
            return "रोका गया। यह अलर्ट पहले ही संभाला जा चुका है या बहुत पुराना है। दूसरा ऑर्डर कभी नहीं बनेगा।"
        if edge is not None and d.binding_check.startswith("Strategy edge"):
            return (f"रोका गया। बाज़ार अभी '{d.regime.label}' स्थिति में है। ऐसे बाज़ार में आपकी रणनीति का अनुमानित लाभ "
                    f"{edge * 100:+.2f}% प्रति ट्रेड है, इसलिए {side} ऑर्डर नहीं भेजा गया।")
        return f"रोका गया: '{d.binding_check}' जाँच के कारण। कोई ऑर्डर नहीं भेजा गया।"
    if d.action == "RESIZE":
        parts = ", ".join(p for p in (size, lev) if p)
        return f"आकार घटाया गया: {parts}। मुख्य कारण: {d.binding_check}। {side} ट्रेड फिर भी जाएगा, पर कम जोखिम के साथ।"
    return "अनुमति दी गई। सातों जाँचें पास हुईं: रणनीति का लाभ, जोखिम बजट, लीवरेज और ऑर्डर बुक सब ठीक हैं।"


def receipt_hinglish(d: Decision) -> str:
    side = "long" if d.requested.side == "buy" else "short"
    edge = _num(d, "regime", "edge")
    size, lev = _changes(d)
    if d.fail_closed:
        return "Block kar diya (fail-closed). Live data ya system check fail hua, isliye koi order nahi gaya."
    if d.action == "BLOCK":
        if d.binding_check.startswith("Duplicate"):
            return "Block. Yeh alert pehle hi handle ho chuka hai ya bahut purana hai. Doosra order kabhi nahi banega."
        if edge is not None and d.binding_check.startswith("Strategy edge"):
            return (f"Block kar diya. Market abhi '{d.regime.label}' mein hai, aur aise market mein aapki strategy ka "
                    f"expected edge {edge * 100:+.2f}% per trade hai. Isliye {side} order nahi bheja.")
        return f"Block: '{d.binding_check}' check ki wajah se. Koi order nahi gaya."
    if d.action == "RESIZE":
        parts = ", ".join(p for p in (size, lev) if p)
        return f"Size chhota kiya: {parts}. Main reason: {d.binding_check}. {side} trade jayega, lekin kam risk ke saath."
    return "Allow. Saare 7 checks pass: strategy ka edge, risk budget, leverage aur order book sab theek hai."


def receipt(d: Decision, lang: str = "en") -> str:
    return {"hi": receipt_hi, "hinglish": receipt_hinglish}.get(lang, receipt_en)(d)


def protection_receipt(p: ProtectionPlan, lang: str = "en") -> str:
    side = "long" if p.position_size > 0 else "short"
    if p.action == "NONE":
        return {"hi": "कोई खुली पोज़िशन नहीं है।", "hinglish": "Koi open position nahi hai."}.get(lang, "There is no open position to protect.")
    if p.action == "HOLD":
        return {
            "hi": f"होल्ड। अगले {p.horizon_hours:g} घंटे में 95% VaR ${p.var95_usd:,.2f} है, जो आपके ${p.risk_budget_usd:,.2f} बजट के अंदर है।",
            "hinglish": f"Hold. Agle {p.horizon_hours:g}h ka 95% VaR ${p.var95_usd:,.2f} hai, aapke ${p.risk_budget_usd:,.2f} budget ke andar.",
        }.get(lang, f"Hold. Over the next {p.horizon_hours:g}h a 1-in-20 bad move could cost ${p.var95_usd:,.2f}, "
                    f"within your ${p.risk_budget_usd:,.2f} budget.")
    h = p.hedge
    assert h is not None
    return {
        "hi": f"हेज करें। 95% VaR ${p.var95_usd:,.2f} है, बजट ${p.risk_budget_usd:,.2f} से ज़्यादा। {h.size} कॉन्ट्रैक्ट का "
              f"reduce-only {h.side} ऑर्डर तैयार है; {abs(p.remaining_size)} कॉन्ट्रैक्ट बचेंगे।",
        "hinglish": f"Hedge karo. 95% VaR ${p.var95_usd:,.2f} hai, budget ${p.risk_budget_usd:,.2f} se zyada. {h.size} contracts ka "
                    f"reduce-only {h.side} ready hai; {abs(p.remaining_size)} contracts bachenge.",
    }.get(lang, f"Hedge. A 1-in-20 move over the next {p.horizon_hours:g}h could cost ${p.var95_usd:,.2f}, more than your "
                f"${p.risk_budget_usd:,.2f} budget. Sentinel prepared a reduce-only {h.side} of {h.size} contracts, leaving "
                f"{abs(p.remaining_size)} contracts in your {side} so the worst case fits the budget.")


# --------------------------------------------------------------------------- structured explanation
# Blocks the trader may override after an explicit, logged acknowledgement (the risk is theirs).
OVERRIDABLE_CODES = frozenset({
    "REGIME_EDGE_NEGATIVE", "REGIME_EDGE_WEAK", "REGIME_WARMUP", "REGIME_UNDEFINED", "DRIFT_WARNING", "DRIFT_ALARM",
    "RISK_BUDGET_EXCEEDED", "POSITION_STACKING", "LIQ_DISTANCE_TOO_SMALL", "MARGIN_INSUFFICIENT", "SLIPPAGE_TOO_HIGH",
    "FUNDING_EXPENSIVE", "MODE_RESIZE_ONLY",
})
# Safety blocks that can never be overridden.
NON_OVERRIDABLE = {
    "ALERT_DUPLICATE": "this alert was already handled; a second order is never created",
    "ALERT_STALE": "the alert is too old; its price is no longer valid",
    "DATA_UNAVAILABLE": "live market data is unavailable",
    "DATA_STALE": "live market data is stale",
    "KILL_SWITCH_ACTIVE": "the global kill switch is on",
    "INPUT_INVALID": "the order itself is invalid",
    "GUARD_TIMEOUT": "the guard timed out",
    "PRICE_FAT_FINGER": "the limit price is too far from the market",
    "BRACKET_INVALID": "the stop-loss / take-profit are on the wrong side",
}


def _fix_for(c: Any) -> str | None:
    n = c.numbers or {}
    return {
        "RISK_BUDGET_EXCEEDED": ((f"Reduce size to {n.get('cap')} contracts, set a closer stop-loss, or raise your risk % "
                                  if n.get("cap") else "Even 1 contract is over budget: set a closer stop-loss, raise your risk %, "
                                  "or add equity ")
                                 + f"(a normal adverse move would cost ${n.get('loss_at_stop', 0):,.2f} vs your "
                                 f"${n.get('max_loss', 0):,.2f} limit)."),
        "POSITION_STACKING": (f"You already hold {n.get('existing_same_side')} contracts on this side: "
                              + (f"size ≤ {n.get('cap')}" if n.get("cap") else "close some of that position first")
                              + " to stay inside your risk budget."),
        "LIQ_DISTANCE_TOO_SMALL": f"Use at most {n.get('safe_leverage')}× leverage today.",
        "MARGIN_INSUFFICIENT": f"Size ≤ {n.get('margin_cap')} contracts at a safe leverage, or add margin.",
        "SLIPPAGE_TOO_HIGH": f"Size ≤ {n.get('cap')} contracts for the live book, use a limit order, or raise the slippage limit.",
        "FUNDING_EXPENSIVE": "This side pays heavy funding; consider a shorter hold or smaller size.",
        "REGIME_EDGE_NEGATIVE": "Wait for a market regime where this strategy has a positive track record.",
        "REGIME_EDGE_WEAK": "Edge is uncertain here; Sentinel runs it at reduced size.",
        "REGIME_WARMUP": "Not enough closed trades yet; size is halved until the record builds up.",
        "DRIFT_ALARM": "The strategy is paper-only until live results recover (automatic).",
        "DRIFT_WARNING": "Live results are drifting below the backtest; half size until they recover.",
    }.get(c.reason_code)


def structured(d: Decision) -> dict[str, Any]:
    """Machine- and human-readable explanation built only from computed numbers (no LLM).

    {verdict, headline, sent, failed:[{check, code, value, limit, effect, why}], passed:[...],
     fixes:[...], can_override, override_reason}"""
    failed = [c for c in d.checks if c.status in ("warn", "fail")]
    passed = [c.name for c in d.checks if c.status == "pass"]
    codes = set(d.reason_codes)
    hard = [k for k in codes if k in NON_OVERRIDABLE]
    soft = [k for k in codes if k in OVERRIDABLE_CODES]
    reduced = d.action in ("BLOCK", "RESIZE") or d.approved.size < d.requested.size or (
        d.approved.size and d.approved.leverage < d.requested.leverage)
    if d.fail_closed or hard:
        can, why = False, "Cannot be overridden: " + "; ".join(NON_OVERRIDABLE[k] for k in hard or ["DATA_UNAVAILABLE"]) + "."
    elif not reduced or d.mode in ("observe", "off"):
        can, why = False, "Nothing to override: the order goes through as requested."
    elif not soft:
        can, why = False, "Nothing overridable was triggered."
    else:
        can, why = True, ("You may send the original order after acknowledging the risks below. "
                          "Overrides are logged and tracked.")
    sentences = [x.strip() for x in d.receipt.replace("] ", "]. ").split(". ") if x.strip()]
    head = sentences[0].rstrip(".").rstrip("]") + ("]" if sentences[0].startswith("[") else "") + "."
    if len(head) < 24 and len(sentences) > 1:            # "Blocked." alone says nothing: add the reason
        head = head + " " + sentences[1].rstrip(".") + "."
    return {
        "verdict": d.action, "computed_verdict": d.computed_action, "headline": head,
        "requested": {"size": d.requested.size, "leverage": d.requested.leverage},
        "sent": {"size": d.approved.size if d.action != "BLOCK" else 0, "leverage": d.approved.leverage,
                 "reduce_only_part": d.reduce_size},
        "primary_reason": d.binding_check or None,
        "failed": [{"check": c.name, "code": c.reason_code, "value": c.summary, "limit": c.rule, "effect": c.effect,
                    "why": c.detail} for c in failed],
        "passed": passed,
        "fixes": [f for f in (_fix_for(c) for c in failed) if f],
        "can_override": can, "override_reason": why,
        "override_risks": [f"{c.name}: {c.summary} (limit {c.rule})" for c in failed if c.reason_code in OVERRIDABLE_CODES],
    }
