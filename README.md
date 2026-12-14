# Invoice-Generate

A small Flask app for building and storing invoices, with a single-page front end
that renders the invoice to PDF in the browser.

## Run

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

export SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
python app.py
```

The app listens on `0.0.0.0:5090`.

## Environment variables

| Variable | Required | Default | What it does |
|----------|----------|---------|--------------|
| `SECRET_KEY` | yes | none | Signs the session cookie. The app refuses to start without it. |
| `FLASK_DEBUG` | no | unset (off) | Set to `1` to turn on the Werkzeug debugger. Never do this on a host anyone else can reach: the debugger runs code for whoever asks. |
| `HOST` | no | `0.0.0.0` | Bind address. |
| `PORT` | no | `5090` | Bind port. |

## Money is computed on the server

`POST /api/save-invoice` takes the invoice header, the two rates and the line
items. The `subtotal` and `grandTotal` fields in the request body are ignored:
the server recomputes them from the line items (`qty x price` per line, rounded
to two places), applies the discount rate and then the tax rate to the
discounted amount, and stores the result. Line prices are stored rounded to two
places, so the stored rows add up to the stored subtotal.

Rates must be numbers between 0 and 100. Anything else is rejected with a 400
and a message naming the field.

## Database

SQLite, created next to the code as `invoice_database.db` on first run. The file
is in `.gitignore`; it is data, not source.
