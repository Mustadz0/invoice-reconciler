#!/usr/bin/env python3
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.database import ReconDB
from core.parser import extract_text, parse_invoice, parse_bank_csv
from core.matcher import fuzzy_match_invoice, run_reconciliation
from core.reporter import generate_csv_report, generate_pdf_report, generate_discrepancy_report


def cmd_parse(args):
    db = ReconDB()
    for f in args.files:
        fp = Path(f)
        text = extract_text(fp)
        inv = parse_invoice(text, fp.name)
        inv_id = db.add_invoice(inv)
        print(f"  [{inv_id}] {inv.vendor_name or 'Unknown'} | #{inv.invoice_number or 'N/A'} | ${inv.total_amount} | {inv.parser_confidence:.0%} confidence")
    db.close()


def cmd_import_bank(args):
    db = ReconDB()
    text = Path(args.file).read_text("utf-8", errors="replace")
    txs = parse_bank_csv(text)
    batch = Path(args.file).stem[:20]
    db.add_bank_txs_batch(txs, batch)
    print(f"  Imported {len(txs)} bank transactions from {args.file}")
    db.close()


def cmd_reconcile(args):
    db = ReconDB()
    invoices = [dict(r) for r in db.get_invoices()]
    bank_txs = [dict(r) for r in db.get_bank_txs()]

    result = run_reconciliation(invoices, bank_txs, args.tolerance)
    s = result["summary"]

    print(f"  Reconciliation Results:")
    print(f"    Invoices: {s['total_invoices']} | Bank TXs: {s['total_bank_tx']}")
    print(f"    Matched: {s['matched']} | Partial: {s['partial']} | Unmatched: {s['unmatched']}")
    print(f"    Matched Amount: ${s['total_matched_amount']:.2f}")
    print(f"    Unmatched Amount: ${s['total_unmatched_amount']:.2f}")
    print(f"    Reconciliation Rate: {s['reconciliation_rate']}%")

    # Save run
    db.save_run(
        args.name or "CLI Run",
        s["total_invoices"], s["total_bank_tx"],
        s["matched"], s["unmatched"], s["partial"],
        s["total_matched_amount"], s["total_unmatched_amount"],
    )

    if args.export:
        out = Path(args.export)
        out.mkdir(exist_ok=True)

        # Enrich details with best_match
        for det in result["details"]:
            matches = det.get("matches", [])
            if matches:
                best = matches[0]
                inv = next((dict(r) for r in invoices if r["id"] == det["invoice_id"]), {})
                bank = next((dict(r) for r in bank_txs if r["id"] == best["bank_tx_id"]), {})
                det["best_match"] = {**best, "tx_date": bank.get("date", ""), "tx_desc": bank.get("description", ""), "tx_amount": bank.get("amount", 0)}
                det["vendor"] = inv.get("vendor_name", "")
                det["invoice_number"] = inv.get("invoice_number", "")
                det["inv_date"] = inv.get("date", "")
            else:
                det["best_match"] = {"status": "unmatched", "confidence": 0, "method": "none", "notes": ""}
                det["vendor"] = ""
                det["invoice_number"] = ""
                det["inv_date"] = ""

        csv_path = out / "reconciliation_report.csv"
        generate_csv_report(result["details"], csv_path)
        print(f"    CSV report: {csv_path}")

        # Find unmatched for discrepancy report
        unmatched = []
        for det in result["details"]:
            if det.get("best_match", {}).get("status") in ("unmatched", "partial"):
                inv = next((dict(r) for r in invoices if r["id"] == det["invoice_id"]), {})
                unmatched.append({
                    "type": "Invoice",
                    "id": det["invoice_id"],
                    "invoice_number": inv.get("invoice_number", ""),
                    "vendor": inv.get("vendor_name", ""),
                    "invoice_amount": det["invoice_amount"],
                    "date": inv.get("date", ""),
                })
        # Add unmatched bank txs
        matched_bank_ids = {m.get("best_match", {}).get("bank_tx_id") for m in result["details"] if m.get("best_match", {}).get("bank_tx_id")}
        for tx in bank_txs:
            if tx["id"] not in matched_bank_ids:
                unmatched.append({
                    "type": "Bank TX",
                    "id": tx["id"],
                    "description": tx["description"],
                    "amount": tx["amount"],
                    "date": tx["date"],
                })
        if unmatched:
            disc_path = out / "discrepancy_report.csv"
            generate_discrepancy_report(unmatched, disc_path)
            print(f"    Discrepancy report: {disc_path}")

        try:
            pdf_path = out / "reconciliation_report.pdf"
            generate_pdf_report(result["details"], s, pdf_path)
            print(f"    PDF report: {pdf_path}")
        except ImportError:
            print("    PDF report skipped (install fpdf2)")

    db.close()


def cmd_list(args):
    db = ReconDB()
    if args.type == "invoices":
        for r in db.get_invoices():
            print(f"  [{r['id']}] {r['vendor_name'] or '?'} | #{r['invoice_number'] or 'N/A'} | ${r['total_amount']:.2f} | {r['date'] or ''}")
    elif args.type == "bank":
        for r in db.get_bank_txs():
            print(f"  [{r['id']}] {r['date']} | {r['description'][:60]:60s} | ${r['amount']:.2f}")
    elif args.type == "matches":
        for r in db.get_matches():
            print(f"  [{r['id']}] Inv#{r['invoice_id']} -> Bank#{r['bank_tx_id'] or '?'} | {r['status']:10s} | {r['confidence']:.0%} | {r['method']}")
    elif args.type == "runs":
        for r in db.get_runs():
            print(f"  [{r['id']}] {r['name']} | {r['created_at']} | {r['matched_count']}/{r['total_invoices']} matched | {r['reconciliation_rate'] if 'reconciliation_rate' in r.keys() else '?'}%")
    db.close()


def cmd_delete(args):
    db = ReconDB()
    if args.type == "invoices":
        db.delete_invoice(args.id)
        print(f"  Deleted invoice {args.id}")
    elif args.type == "bank":
        db.delete_bank_txs()
        print("  Deleted all bank transactions")
    db.close()


def main():
    parser = argparse.ArgumentParser(prog="reconciler", description="Invoice Reconciliation Tool")
    sub = parser.add_subparsers(dest="command")

    p_parse = sub.add_parser("parse", help="Parse invoice file(s)")
    p_parse.add_argument("files", nargs="+", help="Invoice file paths (PDF, TXT, DOCX, PNG)")

    p_import = sub.add_parser("import-bank", help="Import bank CSV")
    p_import.add_argument("file", help="CSV file path")

    p_recon = sub.add_parser("reconcile", help="Run reconciliation")
    p_recon.add_argument("--name", default="CLI Run", help="Run name")
    p_recon.add_argument("--tolerance", type=float, default=0.05, help="Amount tolerance (default 0.05)")
    p_recon.add_argument("--export", help="Export directory for reports")

    p_list = sub.add_parser("list", help="List items")
    p_list.add_argument("type", choices=["invoices", "bank", "matches", "runs"])

    p_del = sub.add_parser("delete", help="Delete items")
    p_del.add_argument("type", choices=["invoices", "bank"])
    p_del.add_argument("--id", type=int, default=0, help="Invoice ID to delete")

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        return

    cmds = {
        "parse": cmd_parse,
        "import-bank": cmd_import_bank,
        "reconcile": cmd_reconcile,
        "list": cmd_list,
        "delete": cmd_delete,
    }
    cmds[args.command](args)


if __name__ == "__main__":
    main()
