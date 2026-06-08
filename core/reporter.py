import csv
import io
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import List


def generate_csv_report(matches: List[dict], output: Path):
    with open(output, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow([
            "Invoice#", "Vendor", "Invoice Date", "Invoice Amount",
            "Match Status", "Confidence", "Method",
            "Bank TX Date", "Bank Description", "Bank Amount",
            "Difference", "Notes",
        ])
        for m in matches:
            inv_id = m.get("invoice_number", "") or m.get("invoice_id", "")
            vendor = m.get("vendor", "")
            inv_amt = m.get("invoice_amount", 0)
            inv_date = m.get("inv_date", "")
            best = m.get("best_match", {}) or {}
            status = best.get("status", "unmatched")
            conf = best.get("confidence", 0)
            method = best.get("method", "")
            tx_date = best.get("tx_date", "")
            tx_desc = best.get("tx_desc", "")
            tx_amt = best.get("tx_amount", 0)
            diff = abs(float(inv_amt or 0) - abs(float(tx_amt or 0)))
            notes = best.get("notes", "")
            w.writerow([
                inv_id, vendor, inv_date, inv_amt,
                status, conf, method,
                tx_date, tx_desc, tx_amt,
                round(diff, 2), notes,
            ])


def generate_pdf_report(matches: List[dict], summary: dict, output: Path):
    try:
        from fpdf import FPDF

        pdf = FPDF()
        pdf.add_page()

        pdf.set_font("Helvetica", "B", 18)
        pdf.cell(0, 12, "Reconciliation Report", new_x="LMARGIN", new_y="NEXT", align="C")
        pdf.ln(5)

        pdf.set_font("Helvetica", "", 11)
        pdf.cell(0, 7, f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)

        # Summary
        pdf.set_font("Helvetica", "B", 14)
        pdf.cell(0, 10, "Summary", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 11)
        for k, v in summary.items():
            label = k.replace("_", " ").title()
            pdf.cell(0, 7, f"{label}: {v}", new_x="LMARGIN", new_y="NEXT")

        pdf.ln(5)
        pdf.set_font("Helvetica", "B", 14)
        pdf.cell(0, 10, "Details", new_x="LMARGIN", new_y="NEXT")

        for m in matches:
            vendor = m.get("vendor", "Unknown")
            inv_num = m.get("invoice_number", "") or f"ID#{m.get('invoice_id', '')}"
            inv_amt = m.get("invoice_amount", 0)
            best = m.get("best_match", {}) or {}
            status = best.get("status", "unmatched")
            conf = best.get("confidence", 0)

            pdf.set_font("Helvetica", "B", 10)
            pdf.cell(0, 6, f"{vendor} - #{inv_num} (${inv_amt})", new_x="LMARGIN", new_y="NEXT")
            pdf.set_font("Helvetica", "", 9)
            pdf.cell(0, 5, f"  Status: {status.upper()} | Confidence: {conf:.0%}", new_x="LMARGIN", new_y="NEXT")
            if best.get("tx_desc"):
                pdf.cell(0, 5, f"  Bank: {best.get('tx_desc', '')} | ${best.get('tx_amount', 0)} | {best.get('tx_date', '')}", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2)

        pdf.output(str(output))
        return True
    except ImportError:
        raise ImportError("Install fpdf2: pip install fpdf2")


def generate_discrepancy_report(unmatched: List[dict], output: Path):
    with open(output, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Type", "Reference", "Description", "Amount", "Date", "Notes"])
        for item in unmatched:
            typ = item.get("type", "Invoice")
            ref = item.get("invoice_number", "") or item.get("id", "")
            desc = item.get("vendor", "") or item.get("description", "")
            amt = item.get("invoice_amount", "") or item.get("amount", "")
            dt = item.get("date", "") or item.get("tx_date", "")
            w.writerow([typ, ref, desc, amt, dt, "UNMATCHED"])
