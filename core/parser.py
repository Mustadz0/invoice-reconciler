import csv
import io
import json
import os
import re
from datetime import datetime
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import List, Optional, Tuple

from .models import Invoice, BankTransaction


# --- Invoice Parsing ---

def extract_text(file_path: Path) -> str:
    ext = file_path.suffix.lower()
    if ext == ".txt":
        return file_path.read_text("utf-8", errors="replace")
    elif ext == ".pdf":
        return _extract_pdf(file_path)
    elif ext in (".docx", ".doc"):
        return _extract_docx(file_path)
    elif ext in (".png", ".jpg", ".jpeg", ".webp"):
        return _ocr_image(file_path)
    else:
        raise ValueError(f"Unsupported format: {ext}")


def _extract_pdf(path: Path) -> str:
    try:
        import fitz
    except ImportError:
        raise ImportError("Install PyMuPDF: pip install PyMuPDF")
    doc = fitz.open(str(path))
    text = "\n".join(page.get_text() for page in doc)
    doc.close()
    return text.strip()


def _extract_docx(path: Path) -> str:
    try:
        from docx import Document
    except ImportError:
        raise ImportError("Install python-docx: pip install python-docx")
    doc = Document(str(path))
    return "\n".join(p.text for p in doc.paragraphs).strip()


def _ocr_image(path: Path) -> str:
    try:
        import pytesseract
        from PIL import Image
        return pytesseract.image_to_string(Image.open(str(path)))
    except ImportError:
        return f"[OCR requires pytesseract + Tesseract installed] File: {path.name}"


# --- Field Extraction ---

def parse_invoice(text: str, filename: str = "") -> Invoice:
    inv = Invoice(filename=filename, raw_text=text[:5000])
    lines = text.split("\n")

    inv.vendor_name = _extract_vendor(lines)
    inv.invoice_number = _extract_invoice_number(lines)
    inv.date = _extract_date(lines)
    inv.due_date = _extract_due_date(lines)
    inv.total_amount = _extract_total(lines)
    inv.tax_amount = _extract_tax(lines)
    inv.subtotal = _extract_subtotal(lines)
    inv.currency = _extract_currency(text)
    inv.line_items = _extract_line_items(lines)
    inv.parser_confidence = _calculate_confidence(inv)

    return inv


def _extract_vendor(lines: List[str]) -> str:
    candidates = []
    for line in lines[:15]:
        s = line.strip()
        if s and len(s) > 3 and not re.match(r"^\d", s) and "invoice" not in s.lower() and "bill" not in s.lower() and "statement" not in s.lower():
            candidates.append(s)
    return candidates[0][:100] if candidates else ""


def _extract_invoice_number(lines: List[str]) -> str:
    patterns = [
        r"(?:invoice\s*(?:#|no|number|num)?|inv\s*(?:#|no)?)[:\s]+([A-Za-z0-9\-_\/]+)",
        r"(?:reference|ref|order)\s*(?:#|no)?[:\s]+([A-Za-z0-9\-_\/]+)",
    ]
    for line in lines:
        for pat in patterns:
            m = re.search(pat, line, re.IGNORECASE)
            if m:
                val = m.group(1).strip()
                if 3 < len(val) < 30:
                    return val
    return ""


def _extract_date(lines: List[str]) -> str:
    date_patterns = [
        r"(?:date|invoice\s*date|issued|created)[:\s]*(\d{1,2}[\-\/\.]\d{1,2}[\-\/\.]\d{2,4})",
        r"(\d{4}[\-\/\.]\d{1,2}[\-\/\.]\d{1,2})",
        r"(\d{1,2}[\-\/\.]\d{1,2}[\-\/\.]\d{4})",
    ]
    for line in lines:
        for pat in date_patterns:
            m = re.search(pat, line, re.IGNORECASE)
            if m:
                return _normalize_date(m.group(1))
    return ""


def _extract_due_date(lines: List[str]) -> str:
    patterns = [
        r"(?:due\s*date|payment\s*due|due)[:\s]*(\d{1,2}[\-\/\.]\d{1,2}[\-\/\.]\d{2,4})",
    ]
    for line in lines:
        for pat in patterns:
            m = re.search(pat, line, re.IGNORECASE)
            if m:
                return _normalize_date(m.group(1))
    return ""


def _normalize_date(raw: str) -> str:
    raw = raw.strip().replace("/", "-").replace(".", "-")
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%m-%d-%Y", "%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(raw[:10], fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    parts = raw.split("-")
    if len(parts) == 3:
        if len(parts[2]) == 4:
            return f"{parts[2]}-{parts[1].zfill(2)}-{parts[0].zfill(2)}"
    return raw[:10]


def _extract_total(lines: List[str]) -> Decimal:
    patterns = [
        r"(?:total\s*due|total|amount\s*due|grand\s*total|balance\s*due)[:\s]*\$?([0-9,]+\.?\d{0,2})",
        r"(?:total)[:\s]*([A-Z]{3})?\s*\$?([0-9,]+\.?\d{0,2})",
    ]
    for line in lines:
        for pat in patterns:
            m = re.search(pat, line, re.IGNORECASE)
            if m:
                val = m.group(len(m.groups()))
                try:
                    return Decimal(val.replace(",", ""))
                except (ValueError, AttributeError):
                    continue
    # Fallback: find largest currency amount
    amounts = re.findall(r"\$?([0-9,]+\.\d{2})", "\n".join(lines))
    if amounts:
        try:
            return Decimal(max(amounts, key=lambda x: float(x.replace(",", ""))).replace(",", ""))
        except (ValueError, TypeError):
            pass
    return Decimal("0")


def _extract_tax(lines: List[str]) -> Decimal:
    patterns = [
        r"(?:tax|vat|gst|sales\s*tax)[:\s]*\$?([0-9,]+\.?\d{0,2})",
        r"(?:tax\s*rate)[:\s]*([0-9]+\.?\d*)[%\s]",
    ]
    for line in lines:
        for pat in patterns:
            m = re.search(pat, line, re.IGNORECASE)
            if m:
                try:
                    return Decimal(m.group(1).replace(",", ""))
                except (ValueError, AttributeError):
                    continue
    return Decimal("0")


def _extract_subtotal(lines: List[str]) -> Decimal:
    patterns = [
        r"(?:subtotal|sub\s*total)[:\s]*\$?([0-9,]+\.?\d{0,2})",
    ]
    for line in lines:
        for pat in patterns:
            m = re.search(pat, line, re.IGNORECASE)
            if m:
                try:
                    return Decimal(m.group(1).replace(",", ""))
                except (ValueError, AttributeError):
                    continue
    return Decimal("0")


def _extract_currency(text: str) -> str:
    symbols = {"$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "CA$": "CAD", "A$": "AUD"}
    for sym, code in symbols.items():
        if sym in text:
            return code
    codes = re.findall(r"\b(USD|EUR|GBP|CAD|AUD|JPY|CHF|CNY|SAR|AED)\b", text, re.IGNORECASE)
    if codes:
        return codes[0].upper()
    return "USD"


def _extract_line_items(lines: List[str]) -> List[str]:
    items = []
    in_items = False
    for line in lines:
        s = line.strip()
        if re.search(r"(?:item|description|product|service|qty|quantity)", s, re.IGNORECASE):
            in_items = True
            continue
        if in_items:
            if re.match(r"^\s*(?:total|subtotal|tax|grand)", s, re.IGNORECASE):
                in_items = False
                continue
            if s and len(s) > 5:
                items.append(s[:150])
    return items[:20]


def _calculate_confidence(inv: Invoice) -> float:
    score = 0.0
    if inv.vendor_name:
        score += 0.25
    if inv.invoice_number:
        score += 0.25
    if inv.date:
        score += 0.25
    if inv.total_amount > 0:
        score += 0.25
    return min(score, 1.0)


# --- Bank CSV Parsing ---

def parse_bank_csv(text: str) -> List[BankTransaction]:
    txs = []
    reader = csv.DictReader(StringIO(text))
    headers = reader.fieldnames or []
    hl = [h.lower() for h in headers]

    col_date = _find_col(hl, ["date", "transaction date", "posting date", "posted", "trans date"])
    col_desc = _find_col(hl, ["description", "memo", "narrative", "details", "payee", "name", "merchant"])
    col_amount = _find_col(hl, ["amount", "value", "sum", "transaction amount"])
    col_debit = _find_col(hl, ["debit", "withdrawal", "outflow", "payment"])
    col_credit = _find_col(hl, ["credit", "deposit", "inflow", "receipt"])
    col_ref = _find_col(hl, ["reference", "ref", "transaction id", "id", "check number"])
    col_cur = _find_col(hl, ["currency", "cur"])

    for row in reader:
        date = _safe_get(row, col_date, "")
        desc = _safe_get(row, col_desc, _safe_get(row, col_date, ""))

        amount = Decimal("0")
        if col_amount >= 0:
            amount = _parse_amt(_safe_get(row, col_amount, "0"))
        else:
            debit = _parse_amt(_safe_get(row, col_debit, "0"))
            credit = _parse_amt(_safe_get(row, col_credit, "0"))
            if debit > 0 and credit == 0:
                amount = -debit
            elif credit > 0:
                amount = credit
            elif debit > 0 and credit > 0:
                amount = credit - debit

        if amount == 0:
            continue

        cur = _safe_get(row, col_cur, "USD") if col_cur >= 0 else "USD"
        ref = _safe_get(row, col_ref, "")

        txs.append(BankTransaction(
            date=date,
            description=desc[:200],
            amount=amount,
            currency=cur.upper(),
            reference=ref,
            raw=dict(row),
        ))

    return txs


def _find_col(headers: List[str], candidates: List[str]) -> int:
    for i, h in enumerate(headers):
        for c in candidates:
            if c in h:
                return i
    return -1


def _safe_get(row: dict, idx: int, default: str = "") -> str:
    if idx < 0:
        return default
    keys = list(row.keys())
    if idx < len(keys):
        return row[keys[idx]] or default
    return default


def _parse_amt(val: str) -> Decimal:
    if not val or val.strip() in ("", "-"):
        return Decimal("0")
    cleaned = val.strip().replace(",", "").replace("$", "").replace("€", "").replace("£", "")
    try:
        return Decimal(cleaned)
    except (ValueError, TypeError):
        return Decimal("0")
