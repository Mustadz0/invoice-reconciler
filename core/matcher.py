import json
import re
from datetime import datetime, timedelta
from decimal import Decimal
from difflib import SequenceMatcher
from typing import List, Optional, Tuple

from .models import Invoice, BankTransaction, MatchResult


def fuzzy_match_invoice(
    inv: Invoice,
    bank_txs: List[BankTransaction],
    tolerance: float = 0.05,
) -> List[MatchResult]:
    results = []

    for tx in bank_txs:
        method = "exact"
        confidence = 0.0
        amount_diff = abs(float(inv.total_amount) - abs(float(tx.amount)))
        amount_match = amount_diff <= (float(inv.total_amount) * tolerance) or amount_diff < 0.01

        if not amount_match:
            continue

        # Date proximity (if both have dates)
        date_score = 0.0
        if inv.date and tx.date:
            try:
                inv_dt = datetime.strptime(inv.date, "%Y-%m-%d")
                tx_dt = datetime.strptime(tx.date[:10], "%Y-%m-%d")
                days_diff = abs((tx_dt - inv_dt).days)
                if days_diff <= 3:
                    date_score = 1.0
                elif days_diff <= 7:
                    date_score = 0.7
                elif days_diff <= 14:
                    date_score = 0.4
                elif days_diff <= 30:
                    date_score = 0.2
            except ValueError:
                date_score = 0.5
        else:
            date_score = 0.5

        # Vendor name similarity
        name_score = 0.0
        inv_name_words = set(inv.vendor_name.lower().split())
        tx_words = set(tx.description.lower().split())
        if inv_name_words and tx_words:
            intersection = inv_name_words & tx_words
            name_score = len(intersection) / max(len(inv_name_words), 1)

        # Exact amount match
        exact_amt = abs(float(inv.total_amount)) == abs(float(tx.amount))

        if exact_amt and date_score >= 0.7:
            method = "exact"
            confidence = min(0.95 + name_score * 0.05, 1.0)
        elif exact_amt:
            method = "exact"
            confidence = 0.85 + name_score * 0.1
        else:
            method = "fuzzy"
            confidence = (date_score * 0.4 + name_score * 0.3 + (1.0 - amount_diff / max(float(inv.total_amount), 1)) * 0.3)
            confidence = min(confidence, 0.89)

        if inv.invoice_number and inv.invoice_number.lower() in tx.description.lower():
            confidence = min(confidence + 0.1, 1.0)
            method = "exact"

        status = "matched" if confidence >= 0.7 else "partial" if confidence >= 0.4 else "unmatched"

        results.append(MatchResult(
            invoice_id=inv.id or 0,
            bank_tx_id=tx.id or 0,
            invoice_amount=inv.total_amount,
            bank_amount=tx.amount,
            confidence=round(confidence, 4),
            method=method,
            status=status,
            notes=f"Amount diff: ${amount_diff:.2f}, Date proximity: {date_score:.2f}, Name similarity: {name_score:.2f}",
        ))

    results.sort(key=lambda r: r.confidence, reverse=True)

    if not results:
        results.append(MatchResult(
            invoice_id=inv.id or 0,
            bank_tx_id=None,
            invoice_amount=inv.total_amount,
            bank_amount=None,
            confidence=0.0,
            method="none",
            status="unmatched",
            notes="No matching bank transaction found within tolerance",
        ))

    return results


def run_reconciliation(
    invoices: List[dict],
    bank_txs: List[dict],
    tolerance: float = 0.05,
) -> dict:
    bank_models = [
        BankTransaction(
            id=tx["id"],
            date=tx["date"],
            description=tx["description"],
            amount=Decimal(str(tx["amount"])),
            currency=tx["currency"],
            reference=tx.get("reference", ""),
        )
        for tx in bank_txs
    ]

    matched = 0
    unmatched = 0
    partial = 0
    total_match_amt = Decimal("0")
    total_unmatch_amt = Decimal("0")
    all_matches = []
    used_bank_ids = set()

    for inv_row in invoices:
        inv = Invoice(
            id=inv_row["id"],
            vendor_name=inv_row["vendor_name"],
            invoice_number=inv_row["invoice_number"],
            date=inv_row["date"],
            total_amount=Decimal(str(inv_row["total_amount"])),
        )

        available_txs = [tx for tx in bank_models if tx.id not in used_bank_ids]
        matches = fuzzy_match_invoice(inv, available_txs, tolerance)

        if matches and matches[0].status == "matched" and matches[0].bank_tx_id:
            matched += 1
            total_match_amt += inv.total_amount
            used_bank_ids.add(matches[0].bank_tx_id)
        elif matches and matches[0].status == "partial":
            partial += 1
            total_unmatch_amt += inv.total_amount
        else:
            unmatched += 1
            total_unmatch_amt += inv.total_amount

        all_matches.append({
            "invoice_id": inv.id,
            "vendor": inv.vendor_name,
            "invoice_number": inv.invoice_number,
            "invoice_amount": float(inv.total_amount),
            "matches": [
                {
                    "bank_tx_id": m.bank_tx_id,
                    "bank_amount": float(m.bank_amount) if m.bank_amount else None,
                    "confidence": m.confidence,
                    "method": m.method,
                    "status": m.status,
                    "notes": m.notes,
                }
                for m in matches[:3]
            ]
        })

    return {
        "summary": {
            "total_invoices": len(invoices),
            "total_bank_tx": len(bank_txs),
            "matched": matched,
            "unmatched": unmatched,
            "partial": partial,
            "total_matched_amount": float(total_match_amt),
            "total_unmatched_amount": float(total_unmatch_amt),
            "reconciliation_rate": round(matched / max(len(invoices), 1) * 100, 1),
        },
        "details": all_matches,
    }


def ai_enhance_matches(
    matches: List[MatchResult],
    inv: Invoice,
    bank_txs: List[BankTransaction],
    api_key: str,
) -> List[MatchResult]:
    if not api_key:
        return matches

    try:
        from groq import Groq
        client = Groq(api_key=api_key)

        inv_desc = f"Invoice #{inv.invoice_number} from {inv.vendor_name}, amount ${inv.total_amount}, date {inv.date}"
        tx_descs = "\n".join(
            f"TX#{tx.id}: {tx.description} on {tx.date}, ${tx.amount}"
            for tx in bank_txs[:10]
        )

        prompt = f"""You are an accounting reconciliation AI. Given this invoice and bank transactions below, identify which bank transaction matches the invoice. Return ONLY a JSON array of match objects with fields: bank_tx_id, confidence (0.0-1.0), reason.

Invoice: {inv_desc}

Bank Transactions:
{tx_descs}

If no match, return empty array []."""

        resp = client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1,
            max_tokens=500,
        )

        raw = resp.choices[0].message.content.strip()
        if "```" in raw:
            raw = raw.split("```")[1].strip("json\n")
        ai_results = json.loads(raw)

        for ai_match in ai_results:
            tx_id = ai_match.get("bank_tx_id")
            conf = min(float(ai_match.get("confidence", 0)), 1.0)
            existing = [m for m in matches if m.bank_tx_id == tx_id]
            if existing and conf > existing[0].confidence:
                existing[0].confidence = conf
                existing[0].method = "ai"
                existing[0].notes += f" | AI: {ai_match.get('reason', '')}"
            elif not existing and tx_id:
                tx = next((t for t in bank_txs if t.id == tx_id), None)
                if tx and conf >= 0.5:
                    matches.append(MatchResult(
                        invoice_id=inv.id or 0,
                        bank_tx_id=tx_id,
                        invoice_amount=inv.total_amount,
                        bank_amount=tx.amount,
                        confidence=conf,
                        method="ai",
                        status="matched" if conf >= 0.7 else "partial",
                        notes=f"AI match: {ai_match.get('reason', '')}",
                    ))
                    matches.sort(key=lambda r: r.confidence, reverse=True)

    except Exception as e:
        import sys
        print(f"[AI Matcher] Skipped: {e}", file=sys.stderr)

    return matches
