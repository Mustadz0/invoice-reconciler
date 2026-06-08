from dataclasses import dataclass, field
from decimal import Decimal
from datetime import datetime
from typing import Optional, List


@dataclass
class Invoice:
    id: Optional[int] = None
    filename: str = ""
    vendor_name: str = ""
    invoice_number: str = ""
    date: Optional[str] = None
    due_date: Optional[str] = None
    total_amount: Decimal = Decimal("0")
    tax_amount: Decimal = Decimal("0")
    subtotal: Decimal = Decimal("0")
    currency: str = "USD"
    line_items: List[str] = field(default_factory=list)
    raw_text: str = ""
    parser_confidence: float = 0.0


@dataclass
class BankTransaction:
    id: Optional[int] = None
    date: str = ""
    description: str = ""
    amount: Decimal = Decimal("0")
    currency: str = "USD"
    reference: str = ""
    raw: dict = field(default_factory=dict)


@dataclass
class MatchResult:
    invoice_id: int
    bank_tx_id: Optional[int]
    invoice_amount: Decimal
    bank_amount: Optional[Decimal]
    confidence: float  # 0.0 - 1.0
    method: str  # "exact", "fuzzy", "ai", "manual"
    status: str  # "matched", "unmatched", "partial"
    notes: str = ""
