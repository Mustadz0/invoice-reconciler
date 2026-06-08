# Invoice Reconciler

AI-powered invoice reconciliation tool. Upload invoices (PDF/TXT/Image), import bank CSV statements, and get automatic matching with detailed reports.

## Features

- **Parse invoices** from PDF, TXT, DOCX, and image files (OCR)
- **Auto-extract** vendor name, invoice number, date, total, tax, line items
- **Bank CSV import** with smart column detection
- **Fuzzy matching** engine — matches by amount, date proximity, vendor name similarity
- **AI-enhanced matching** via Groq Llama (optional)
- **Real-time dashboard** with Chart.js visualizations
- **Export reports** to CSV and PDF
- **Discrepancy detection** — flags unmatched invoices and bank transactions
- **CLI + Web UI** — both interfaces fully functional
- **Multi-currency** support

## Quick Start

```bash
pip install -r requirements.txt

# CLI
python cli.py parse samples/invoice_001.txt
python cli.py import-bank samples/sample_bank.csv
python cli.py reconcile --export ./reports

# Web UI
python webui.py
# Opens at http://127.0.0.1:8080
```

## Screenshots

| Dashboard | Reconciliation |
|-----------|---------------|
| Overview with match stats and charts | One-click reconcile with detail table |

## API Key (optional)

Set `GROQ_API_KEY` in `.env` for AI-enhanced matching:

```
GROQ_API_KEY=gsk_your_key_here
```

## Deployment

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy)

## License

MIT
