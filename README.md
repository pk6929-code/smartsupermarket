# Smart Supermarket QR & Barcode Billing System

A full-stack Flask + SQLite supermarket billing application with:

- User registration/login/logout with password hashing
- Preloaded products with generated Code128 barcodes
- Cart-based billing with GST, discount, and INR currency formatting
- QR code generation for each saved bill
- Bill history with search by bill ID and date
- Multi-language UI (English, Hindi, Telugu, Tamil)
- Printable digital receipt page

## Tech Stack

- Backend: Python Flask
- Database: SQLite
- Frontend: HTML, CSS, Bootstrap 5
- Barcode: `python-barcode` (Code128)
- QR: `qrcode`
- Password Hashing: `werkzeug.security`
- Scanner: JavaScript browser BarcodeDetector API support

## Project Structure

```
supermarket-billing/
├── app.py
├── database.db
├── requirements.txt
├── README.md
├── templates/
│   ├── base.html
│   ├── login.html
│   ├── register.html
│   ├── dashboard.html
│   ├── billing.html
│   ├── view_bill.html
│   └── history.html
└── static/
    ├── style.css
    ├── barcodes/
    └── qr_codes/
```

## Setup

1. Open terminal in `supermarket-billing`.
2. Create virtual environment (optional but recommended):
   - `python -m venv .venv`
   - macOS/Linux: `source .venv/bin/activate`
3. Install dependencies:
   - `pip install -r requirements.txt`
4. Run app:
   - `python app.py`
5. Open browser:
   - `http://127.0.0.1:5000`

## Replit Notes

1. Create a new Python Repl.
2. Upload/copy `supermarket-billing` folder contents.
3. In `Shell`, run:
   - `pip install -r requirements.txt`
   - `python app.py`
4. Set run command to `python app.py`.

## Default Behavior

- Database tables are auto-created on first run.
- Sample products are auto-seeded only if products table is empty.
- Barcodes are auto-generated to `static/barcodes/`.
- Bills generate QR images into `static/qr_codes/`.

## Core Modules

- Authentication and session protection
- Cart handling and billing math
- Bill and bill-item persistence
- Stock deduction after bill generation
- Bill history and receipt rendering
- Frontend translations using `data-translate` and JS dictionary

## Important

- Update `SECRET_KEY` in `app.py` before production use.
- `pyzbar` is included in dependencies per requirement, while camera scanning in this app is browser-based JavaScript.
