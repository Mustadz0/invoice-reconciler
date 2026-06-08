#!/usr/bin/env python3
import json
import os
import tempfile
import webbrowser
from decimal import Decimal
from pathlib import Path
from threading import Timer
from typing import Optional

import uvicorn
from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from core.database import ReconDB, DB_PATH
from core.parser import extract_text, parse_invoice, parse_bank_csv
from core.matcher import fuzzy_match_invoice, run_reconciliation
from core.reporter import generate_csv_report, generate_pdf_report, generate_discrepancy_report

app = FastAPI(title="Invoice Reconciler")

GROQ_KEY = os.getenv("GROQ_API_KEY", "")

HTML_DIR = Path(__file__).resolve().parent / "html"
HTML_DIR.mkdir(exist_ok=True)
DATA_DIR = DB_PATH.parent
EXPORT_DIR = DATA_DIR / "exports"
EXPORT_DIR.mkdir(exist_ok=True)


def _layout(title: str, body: str, extra_head: str = "") -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} - Invoice Reconciler</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4"></script>
<style>
* {{ margin:0; padding:0; box-sizing:border-box; }}
body {{ font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif; background:#f5f6fa; color:#2c3e50; }}
nav {{ background:#1a1a2e; padding:1rem 2rem; display:flex; align-items:center; gap:2rem; flex-wrap:wrap; }}
nav a {{ color:#e0e0e0; text-decoration:none; font-weight:500; font-size:0.95rem; padding:0.4rem 0.8rem; border-radius:6px; transition:all .2s; }}
nav a:hover {{ background:#16213e; color:#fff; }}
nav .brand {{ color:#fff; font-weight:700; font-size:1.2rem; }}
.container {{ max-width:1200px; margin:0 auto; padding:2rem; }}
.card {{ background:#fff; border-radius:12px; padding:1.5rem; margin-bottom:1.5rem; box-shadow:0 2px 8px rgba(0,0,0,.08); }}
.card h2 {{ margin-bottom:1rem; color:#1a1a2e; font-size:1.2rem; }}
.btn {{ display:inline-block; padding:0.6rem 1.4rem; border-radius:8px; font-weight:500; cursor:pointer; border:none; font-size:0.9rem; text-decoration:none; transition:all .2s; }}
.btn-primary {{ background:#0f3460; color:#fff; }}
.btn-primary:hover {{ background:#1a5276; }}
.btn-danger {{ background:#e74c3c; color:#fff; }}
.btn-danger:hover {{ background:#c0392b; }}
.btn-success {{ background:#27ae60; color:#fff; }}
.btn-success:hover {{ background:#219a52; }}
.btn-sm {{ padding:0.3rem 0.8rem; font-size:0.8rem; }}
table {{ width:100%; border-collapse:collapse; }}
th,td {{ padding:0.7rem 0.5rem; text-align:left; border-bottom:1px solid #eee; font-size:0.9rem; }}
th {{ background:#f8f9fa; font-weight:600; color:#555; }}
.badge {{ display:inline-block; padding:0.2rem 0.6rem; border-radius:20px; font-size:0.75rem; font-weight:600; }}
.badge-matched {{ background:#d4edda; color:#155724; }}
.badge-unmatched {{ background:#f8d7da; color:#721c24; }}
.badge-partial {{ background:#fff3cd; color:#856404; }}
.grid-3 {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:1rem; }}
.stat-card {{ background:#fff; border-radius:10px; padding:1.2rem; text-align:center; box-shadow:0 2px 6px rgba(0,0,0,.06); }}
.stat-card .num {{ font-size:2rem; font-weight:700; color:#1a1a2e; }}
.stat-card .label {{ font-size:0.85rem; color:#888; margin-top:0.3rem; }}
.stat-card .sub {{ font-size:0.8rem; color:#aaa; }}
input,select {{ padding:0.5rem 0.8rem; border:1px solid #ddd; border-radius:6px; font-size:0.9rem; width:100%; }}
form {{ display:flex; flex-direction:column; gap:0.8rem; }}
.form-row {{ display:flex; gap:1rem; flex-wrap:wrap; }}
.form-row > * {{ flex:1; min-width:200px; }}
.alert {{ padding:1rem; border-radius:8px; margin-bottom:1rem; }}
.alert-success {{ background:#d4edda; color:#155724; }}
.alert-danger {{ background:#f8d7da; color:#721c24; }}
.alert-info {{ background:#d1ecf1; color:#0c5460; }}
canvas {{ max-height:300px; }}
.empty {{ text-align:center; padding:3rem; color:#999; }}
.empty p {{ margin-top:0.5rem; }}
summary {{ cursor:pointer; font-weight:600; padding:0.5rem 0; }}
details {{ margin:0.5rem 0; }}
details pre {{ background:#f8f9fa; padding:0.8rem; border-radius:6px; overflow-x:auto; font-size:0.8rem; margin-top:0.5rem; }}
</style>
{extra_head}
</head>
<body>
<nav>
<span class="brand">Receipt Reconciler</span>
<a href="/">Dashboard</a>
<a href="/invoices">Invoices</a>
<a href="/bank">Bank TXs</a>
<a href="/reconcile">Reconcile</a>
<a href="/reports">Reports</a>
</nav>
<div class="container">{body}</div>
</body></html>"""


def _page(title: str, body: str, extra_head: str = "") -> HTMLResponse:
    return HTMLResponse(_layout(title, body, extra_head))


@app.get("/")
def dashboard():
    db = ReconDB()
    invoices = db.get_invoices()
    bank_txs = db.get_bank_txs()
    matches = db.get_matches()
    runs = db.get_runs(5)
    db.close()

    inv_count = len(invoices)
    bank_count = len(bank_txs)
    match_count = sum(1 for m in matches if m["status"] == "matched")
    unmatch_count = sum(1 for m in matches if m["status"] == "unmatched")
    total_inv_amt = sum(r["total_amount"] for r in invoices)
    total_bank_amt = sum(abs(r["amount"]) for r in bank_txs)

    body = f"""
    <h1 style="margin-bottom:1.5rem;font-size:1.5rem;">Reconciliation Dashboard</h1>
    <div class="grid-3">
        <div class="stat-card"><div class="num">{inv_count}</div><div class="label">Invoices</div><div class="sub">${total_inv_amt:.2f}</div></div>
        <div class="stat-card"><div class="num">{bank_count}</div><div class="label">Bank TXs</div><div class="sub">${total_bank_amt:.2f}</div></div>
        <div class="stat-card"><div class="num">{match_count}</div><div class="label">Matched</div><div class="sub">{match_count+unmatch_count and round(match_count/(match_count+unmatch_count)*100,1) or 0}% rate</div></div>
    </div>
    <div class="card">
        <h2>Match Status</h2>
        <canvas id="chartStatus"></canvas>
    </div>
    <div class="card">
        <h2>Recent Reconciliation Runs</h2>
        <table>
        <tr><th>Date</th><th>Name</th><th>Matched</th><th>Unmatched</th><th>Total</th></tr>
        {''.join(f'<tr><td>{r["created_at"][:10]}</td><td>{r["name"]}</td><td>{r["matched_count"]}</td><td>{r["unmatched_count"]}</td><td>{r["total_invoices"]}</td></tr>' for r in runs) or '<tr><td colspan="5" class="empty">No runs yet</td></tr>'}
        </table>
    </div>
    <script>
    new Chart(document.getElementById('chartStatus'), {{
        type: 'doughnut',
        data: {{
            labels: ['Matched ({match_count})', 'Unmatched ({unmatch_count})'],
            datasets: [{{ data: [{match_count},{unmatch_count}], backgroundColor: ['#27ae60','#e74c3c'] }}]
        }},
        options: {{ responsive: true, plugins: {{ legend: {{ position: 'bottom' }} }} }}
    }});
    </script>
    """
    return _page("Dashboard", body)


@app.get("/invoices")
def list_invoices():
    db = ReconDB()
    rows = db.get_invoices()
    db.close()

    rows_html = ""
    for r in rows:
        rows_html += f'<tr><td>{r["id"]}</td><td>{r["vendor_name"][:40]}</td><td>{r["invoice_number"][:20]}</td><td>{r["date"] or ""}</td><td>${r["total_amount"]:.2f}</td><td>{r["currency"]}</td><td><span class="badge badge-{"matched" if r["parser_confidence"]>0.7 else "partial"}">{r["parser_confidence"]:.0%}</span></td><td><a href="/delete-invoice/{r["id"]}" class="btn btn-danger btn-sm" onclick="return confirm(\'Delete?\')">X</a></td></tr>'

    body = f"""
    <h1 style="margin-bottom:1rem;">Invoices</h1>
    <div class="card">
        <form action="/upload-invoice" method="post" enctype="multipart/form-data">
            <div class="form-row">
                <input type="file" name="files" multiple accept=".pdf,.txt,.docx,.png,.jpg,.jpeg" required>
                <button type="submit" class="btn btn-primary">Upload & Parse</button>
            </div>
        </form>
    </div>
    <div class="card">
        <table>
        <tr><th>ID</th><th>Vendor</th><th>Invoice#</th><th>Date</th><th>Amount</th><th>Cur</th><th>Conf</th><th></th></tr>
        {rows_html or '<tr><td colspan="8" class="empty"><p>No invoices yet.</p><p>Upload PDF, TXT, or image files above.</p></td></tr>'}
        </table>
    </div>
    """
    return _page("Invoices", body)


@app.post("/upload-invoice")
async def upload_invoice(files: list[UploadFile]):
    db = ReconDB()
    results = []
    for f in files:
        suffix = Path(f.filename).suffix.lower()
        if suffix not in (".pdf", ".txt", ".docx", ".png", ".jpg", ".jpeg", ".webp"):
            continue
        content = await f.read()
        tmp = Path(tempfile.mktemp(suffix=suffix))
        tmp.write_bytes(content)
        try:
            text = extract_text(tmp)
            inv = parse_invoice(text, f.filename)
            inv_id = db.add_invoice(inv)
            results.append({"id": inv_id, "filename": f.filename, "vendor": inv.vendor_name, "amount": float(inv.total_amount), "confidence": inv.parser_confidence})
        finally:
            tmp.unlink(missing_ok=True)
    db.close()
    if not results:
        raise HTTPException(400, "No valid invoice files uploaded")
    return JSONResponse({"uploaded": len(results), "invoices": results})


@app.get("/delete-invoice/{pid}")
def delete_invoice(pid: int):
    db = ReconDB()
    db.delete_invoice(pid)
    db.close()
    return HTMLResponse('<meta http-equiv="refresh" content="0;url=/invoices">', status_code=303)


@app.get("/bank")
def list_bank():
    db = ReconDB()
    rows = db.get_bank_txs()
    db.close()

    rows_html = ""
    for r in rows:
        rows_html += f'<tr><td>{r["id"]}</td><td>{r["date"]}</td><td>{r["description"][:60]}</td><td>${r["amount"]:.2f}</td><td>{r["currency"]}</td><td>{r["batch_id"]}</td></tr>'

    body = f"""
    <h1 style="margin-bottom:1rem;">Bank Transactions</h1>
    <div class="card">
        <form action="/upload-bank" method="post" enctype="multipart/form-data">
            <div class="form-row">
                <input type="file" name="file" accept=".csv" required>
                <button type="submit" class="btn btn-primary">Upload CSV</button>
            </div>
        </form>
        <form action="/clear-bank" method="post" style="margin-top:0.5rem;">
            <button type="submit" class="btn btn-danger btn-sm">Clear All Bank TXs</button>
        </form>
    </div>
    <div class="card">
        <table>
        <tr><th>ID</th><th>Date</th><th>Description</th><th>Amount</th><th>Cur</th><th>Batch</th></tr>
        {rows_html or '<tr><td colspan="6" class="empty"><p>No bank transactions yet.</p><p>Upload a CSV bank statement above.</p></td></tr>'}
        </table>
    </div>
    """
    return _page("Bank Transactions", body)


@app.post("/upload-bank")
async def upload_bank(file: UploadFile):
    if not file.filename.lower().endswith(".csv"):
        raise HTTPException(400, "Only CSV files accepted")
    content = (await file.read()).decode("utf-8", errors="replace")
    txs = parse_bank_csv(content)
    db = ReconDB()
    batch = Path(file.filename).stem[:20]
    db.add_bank_txs_batch(txs, batch)
    db.close()
    return JSONResponse({"imported": len(txs), "batch": batch})


@app.post("/clear-bank")
def clear_bank():
    db = ReconDB()
    db.delete_bank_txs()
    db.close()
    return HTMLResponse('<meta http-equiv="refresh" content="0;url=/bank">', status_code=303)


@app.get("/reconcile")
def reconcile_page(tolerance: float = 0.05, ai: bool = False):
    db = ReconDB()
    invoices = [dict(r) for r in db.get_invoices()]
    bank_txs = [dict(r) for r in db.get_bank_txs()]
    db.close()

    if not invoices or not bank_txs:
        body = """
        <h1 style="margin-bottom:1.5rem;">Reconciliation</h1>
        <div class="card">
            <div class="empty">
                <p>Need both invoices and bank transactions to reconcile.</p>
                <p>Go upload <a href="/invoices">invoices</a> and <a href="/bank">bank CSV</a> first.</p>
            </div>
        </div>"""
        return _page("Reconcile", body)

    result = run_reconciliation(invoices, bank_txs, tolerance)
    s = result["summary"]

    # Enrich details for display
    for det in result["details"]:
        matches = det.get("matches", [])
        if matches and matches[0].get("bank_tx_id"):
            best = matches[0]
            inv = next((r for r in invoices if r["id"] == det["invoice_id"]), {})
            bank = next((r for r in bank_txs if r["id"] == best["bank_tx_id"]), {})
            det["best_match"] = {
                **best,
                "tx_date": bank.get("date", ""),
                "tx_desc": bank.get("description", ""),
                "tx_amount": bank.get("amount", 0),
            }
            det["vendor"] = inv.get("vendor_name", "")
            det["invoice_number"] = inv.get("invoice_number", "")
            det["inv_date"] = inv.get("date", "")
        else:
            inv = next((r for r in invoices if r["id"] == det["invoice_id"]), {})
            det["best_match"] = {"status": "unmatched", "confidence": 0, "method": "none", "notes": ""}
            det["vendor"] = inv.get("vendor_name", "")
            det["invoice_number"] = inv.get("invoice_number", "")
            det["inv_date"] = inv.get("date", "")

    details_html = ""
    for det in result["details"]:
        bm = det.get("best_match", {})
        status = bm.get("status", "unmatched")
        conf = bm.get("confidence", 0)
        badge_class = f"badge-{status}" if status in ("matched","unmatched","partial") else "badge-unmatched"
        details_html += f"""
        <tr>
            <td>{det.get("vendor","?")}</td>
            <td>{det.get("invoice_number","") or det["invoice_id"]}</td>
            <td>${det["invoice_amount"]:.2f}</td>
            <td><span class="badge {badge_class}">{status}</span></td>
            <td>{conf:.0%}</td>
            <td>{bm.get("method","")}</td>
            <td>{bm.get("tx_desc","")[:40]}</td>
            <td>{bm.get("tx_amount","") and f"${bm['tx_amount']:.2f}" or ""}</td>
        </tr>"""

    body = f"""
    <h1 style="margin-bottom:1.5rem;">Reconciliation</h1>

    <div class="card">
        <form method="get" action="/reconcile" class="form-row">
            <div><label>Tolerance:</label><input type="number" name="tolerance" value="{tolerance}" step="0.01" min="0" max="1"></div>
            <div style="display:flex;align-items:flex-end;">
                <button type="submit" class="btn btn-primary">Run Reconciliation</button>
            </div>
        </form>
    </div>

    <div class="grid-3">
        <div class="stat-card"><div class="num">{s['matched']}</div><div class="label">Matched</div></div>
        <div class="stat-card"><div class="num">{s['partial']}</div><div class="label">Partial</div></div>
        <div class="stat-card"><div class="num">{s['unmatched']}</div><div class="label">Unmatched</div></div>
    </div>

    <div class="card">
        <h2>Reconciliation Rate: {s['reconciliation_rate']}%</h2>
        <canvas id="chartRecon"></canvas>
    </div>

    <div class="card">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:1rem;">
            <h2 style="margin:0;">Details</h2>
            <div>
                <a href="/export-csv" class="btn btn-sm btn-success">CSV</a>
                <a href="/export-pdf" class="btn btn-sm btn-primary">PDF</a>
            </div>
        </div>
        <table>
        <tr><th>Vendor</th><th>Invoice#</th><th>Amount</th><th>Status</th><th>Conf</th><th>Method</th><th>Bank Desc</th><th>Bank Amt</th></tr>
        {details_html}
        </table>
    </div>

    <script>
    new Chart(document.getElementById('chartRecon'), {{
        type: 'bar',
        data: {{
            labels: ['Matched', 'Partial', 'Unmatched'],
            datasets: [{{ label: 'Count', data: [{s['matched']}, {s['partial']}, {s['unmatched']}], backgroundColor: ['#27ae60','#f39c12','#e74c3c'] }}]
        }},
        options: {{ responsive: true, plugins: {{ legend: {{ display: false }} }}, scales: {{ y: {{ beginAtZero: true, ticks: {{ stepSize: 1 }} }} }} }}
    }});
    </script>
    """
    return _page("Reconcile", body)


@app.get("/export-csv")
def export_csv():
    db = ReconDB()
    invoices = [dict(r) for r in db.get_invoices()]
    bank_txs = [dict(r) for r in db.get_bank_txs()]
    db.close()

    result = run_reconciliation(invoices, bank_txs)
    for det in result["details"]:
        matches = det.get("matches", [])
        if matches:
            best = matches[0]
            inv = next((r for r in invoices if r["id"] == det["invoice_id"]), {})
            bank = next((r for r in bank_txs if r["id"] == best["bank_tx_id"]), {})
            det["best_match"] = {**best, "tx_date": bank.get("date",""), "tx_desc": bank.get("description",""), "tx_amount": bank.get("amount",0)}
            det["vendor"] = inv.get("vendor_name","")
            det["invoice_number"] = inv.get("invoice_number","")
            det["inv_date"] = inv.get("date","")
        else:
            det["best_match"] = {"status":"unmatched","confidence":0,"method":"none","notes":""}

    out = EXPORT_DIR / "reconciliation_report.csv"
    generate_csv_report(result["details"], out)
    return FileResponse(str(out), media_type="text/csv", filename="reconciliation_report.csv")


@app.get("/export-pdf")
def export_pdf():
    db = ReconDB()
    invoices = [dict(r) for r in db.get_invoices()]
    bank_txs = [dict(r) for r in db.get_bank_txs()]
    db.close()

    result = run_reconciliation(invoices, bank_txs)
    for det in result["details"]:
        matches = det.get("matches", [])
        if matches:
            best = matches[0]
            inv = next((r for r in invoices if r["id"] == det["invoice_id"]), {})
            bank = next((r for r in bank_txs if r["id"] == best["bank_tx_id"]), {})
            det["best_match"] = {**best, "tx_date": bank.get("date",""), "tx_desc": bank.get("description",""), "tx_amount": bank.get("amount",0)}
            det["vendor"] = inv.get("vendor_name","")
            det["invoice_number"] = inv.get("invoice_number","")
            det["inv_date"] = inv.get("date","")
        else:
            det["best_match"] = {"status":"unmatched","confidence":0,"method":"none","notes":""}

    out = EXPORT_DIR / "reconciliation_report.pdf"
    try:
        generate_pdf_report(result["details"], result["summary"], out)
        return FileResponse(str(out), media_type="application/pdf", filename="reconciliation_report.pdf")
    except ImportError:
        raise HTTPException(500, "PDF support requires fpdf2: pip install fpdf2")


@app.get("/reports")
def reports():
    db = ReconDB()
    runs = db.get_runs(20)
    db.close()

    runs_html = ""
    for r in runs:
        runs_html += f'<tr><td>{r["created_at"]}</td><td>{r["name"]}</td><td>{r["total_invoices"]}</td><td>{r["total_bank_tx"]}</td><td>{r["matched_count"]}</td><td>{r["unmatched_count"]}</td><td>{r["discrepancy_count"]}</td><td>${r["total_match"]:.2f}</td><td>${r["total_unmatched"]:.2f}</td></tr>'

    body = f"""
    <h1 style="margin-bottom:1.5rem;">Reports</h1>
    <div class="card">
        <div style="display:flex;gap:1rem;flex-wrap:wrap;margin-bottom:1rem;">
            <a href="/export-csv" class="btn btn-success">Download CSV Report</a>
            <a href="/export-pdf" class="btn btn-primary">Download PDF Report</a>
        </div>
        <h2>Run History</h2>
        <table>
        <tr><th>Date</th><th>Name</th><th>Invoices</th><th>Bank TX</th><th>Matched</th><th>Unmatched</th><th>Discrep</th><th>Match $</th><th>Unmatch $</th></tr>
        {runs_html or '<tr><td colspan="9" class="empty">No runs yet</td></tr>'}
        </table>
    </div>
    """
    return _page("Reports", body)


def main():
    port = int(os.getenv("PORT", "8080"))
    print(f"  Invoice Reconciler running at http://127.0.0.1:{port}")
    Timer(1.5, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
    uvicorn.run("webui:app", host="0.0.0.0", port=port, reload=False)


if __name__ == "__main__":
    main()
