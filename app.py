import os
import sqlite3
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from flask import Flask, render_template, request, jsonify
from flask_cors import CORS
from config import Config
from database import init_db, get_db_connection
from money import from_units, to_units

app = Flask(__name__)
app.config.from_object(Config)

CENT = Decimal('0.01')


def to_money(value):
    """Round an amount to whole cents, half away from zero."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def as_decimal(value, field):
    """Parse a posted number into a Decimal, refusing anything that is not one."""
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{field} must be a number")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{field} must be a number")
    if not number.is_finite():
        raise ValueError(f"{field} must be a finite number")
    if number < 0:
        raise ValueError(f"{field} cannot be negative")
    return number


def as_rate(value, field):
    rate = as_decimal(value if value is not None else 0, field)
    if rate > 100:
        raise ValueError(f"{field} must be between 0 and 100")
    return rate


def compute_totals(items, tax_rate, discount_rate):
    """Work out the invoice money from the line items, on the server.

    The browser posts its own subtotal and grandTotal; those are ignored. The
    rates are the only figures taken from the client and they are applied here.

        subtotal    = sum of qty x price, with the unit price and each line
                      rounded to 2 places first so the stored rows add up
        discount    = subtotal x discount_rate / 100
        tax         = (subtotal - discount) x tax_rate / 100
        grand_total = subtotal - discount + tax
    """
    subtotal = Decimal('0')
    lines = []
    for index, item in enumerate(items, start=1):
        qty = as_decimal(item.get('qty', 1), f"item {index} quantity")
        price = to_money(as_decimal(item.get('price', 0), f"item {index} price"))
        subtotal += to_money(qty * price)
        lines.append((item.get('description'), qty, price))

    subtotal = to_money(subtotal)
    discount = to_money(subtotal * discount_rate / Decimal('100'))
    taxable = subtotal - discount
    tax = to_money(taxable * tax_rate / Decimal('100'))
    grand_total = to_money(taxable + tax)

    return {
        'subtotal': subtotal,
        'discount': discount,
        'tax': tax,
        'grand_total': grand_total,
        'lines': lines,
    }


def validate_invoice_payload(data):
    """Shape checks only; the numbers are checked in compute_totals."""
    if not data or not isinstance(data, dict):
        return False, "Invalid JSON payload"

    if not data.get('invoiceNumber'):
        return False, "Invoice number is required"

    items = data.get('items', [])
    if not isinstance(items, list):
        return False, "Items must be a list"

    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            return False, f"Item {index} must be an object"

    return True, None


@app.route('/')
def index():
    return render_template('index.html')


@app.route('/api/config', methods=['GET'])
def get_config():
    return jsonify(Config.to_dict())


@app.route('/api/save-invoice', methods=['POST'])
def save_invoice():
    data = request.get_json()

    # 1. Validate incoming JSON payload
    is_valid, error_message = validate_invoice_payload(data)
    if not is_valid:
        return jsonify({"message": error_message}), 400

    inv_id = data.get('invoiceNumber')
    is_update = data.get('isUpdate', False)

    # 2. Recompute the money from the line items instead of trusting the browser
    try:
        tax_rate = as_rate(data.get('taxRate', 0), "Tax rate")
        discount_rate = as_rate(data.get('discountRate', 0), "Discount rate")
        totals = compute_totals(data.get('items', []), tax_rate, discount_rate)
    except ValueError as e:
        return jsonify({"message": str(e)}), 400

    # The database holds whole numbers: money in piastres, rates in hundredths
    # of a percent, quantities in hundredths of a unit. Every write converts
    # here and every read converts back through money.py, so no float is ever
    # stored.
    subtotal = to_units(totals['subtotal'])
    grand_total = to_units(totals['grand_total'])
    stored_tax_rate = to_units(tax_rate)
    stored_discount_rate = to_units(discount_rate)

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        # Enable foreign key support on SQLite connection
        cursor.execute("PRAGMA foreign_keys = ON;")

        # 3. Clear existing line items for this invoice ID
        cursor.execute("DELETE FROM invoice_items WHERE invoice_id = ?", (inv_id,))

        # 4. Update existing or insert new header record
        if is_update:
            cursor.execute('''
                UPDATE invoices SET
                    inv_date = ?, due_date = ?, billed_from = ?, billed_to = ?,
                    payment_terms = ?, payment_methods = ?, bank_details = ?, notes = ?,
                    subtotal = ?, tax_rate = ?, tax_reason = ?, discount_rate = ?, discount_reason = ?, grand_total = ?
                WHERE id = ?
            ''', (
                data.get('date'), data.get('dueDate'), data.get('billedFrom'), data.get('billedTo'),
                data.get('paymentTerms'), data.get('paymentMethods'), data.get('bankDetails'), data.get('notes'),
                subtotal, stored_tax_rate, data.get('taxReason'), stored_discount_rate, data.get('discountReason'), grand_total,
                inv_id
            ))
        else:
            cursor.execute('''
                INSERT INTO invoices (
                    id, inv_date, due_date, billed_from, billed_to,
                    payment_terms, payment_methods, bank_details, notes,
                    subtotal, tax_rate, tax_reason, discount_rate, discount_reason, grand_total
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                inv_id, data.get('date'), data.get('dueDate'), data.get('billedFrom'), data.get('billedTo'),
                data.get('paymentTerms'), data.get('paymentMethods'), data.get('bankDetails'), data.get('notes'),
                subtotal, stored_tax_rate, data.get('taxReason'), stored_discount_rate, data.get('discountReason'), grand_total
            ))

        # 5. Batch re-insert line items, each line rounded to two places
        items_data = [
            (inv_id, description, to_units(qty), to_units(price))
            for description, qty, price in totals['lines']
        ]

        if items_data:
            cursor.executemany('''
                INSERT INTO invoice_items (invoice_id, description, qty, price)
                VALUES (?, ?, ?, ?)
            ''', items_data)

        conn.commit()
        return jsonify({
            'message': f'Invoice {inv_id} saved successfully!',
            'subtotal': float(from_units(subtotal)),
            'grand_total': float(from_units(grand_total)),
        }), 200

    except sqlite3.Error as e:
        conn.rollback()
        return jsonify({'message': f'Database error: {str(e)}'}), 500
    finally:
        conn.close()


@app.route('/api/invoices', methods=['GET'])
def get_invoices():
    start_date = request.args.get('start_date')
    end_date = request.args.get('end_date')

    conn = get_db_connection()
    cursor = conn.cursor()

    query = "SELECT id, inv_date, due_date, billed_to, grand_total FROM invoices WHERE 1=1"
    params = []

    if start_date:
        query += " AND inv_date >= ?"
        params.append(start_date)
    if end_date:
        query += " AND inv_date <= ?"
        params.append(end_date)

    query += " ORDER BY inv_date DESC LIMIT 100"

    cursor.execute(query, params)
    rows = cursor.fetchall()
    conn.close()

    invoices = [dict(row) for row in rows]
    for invoice in invoices:
        invoice['grand_total'] = float(from_units(invoice['grand_total']))
    return jsonify(invoices)


@app.route('/api/invoice/<inv_id>', methods=['GET'])
def get_invoice_details(inv_id):
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM invoices WHERE id = ?", (inv_id,))
    inv = cursor.fetchone()

    if not inv:
        conn.close()
        return jsonify({'message': 'Invoice not found'}), 404

    cursor.execute("SELECT description, qty, price FROM invoice_items WHERE invoice_id = ?", (inv_id,))
    items = cursor.fetchall()
    conn.close()

    result = dict(inv)
    for column in ('subtotal', 'tax_rate', 'discount_rate', 'grand_total'):
        result[column] = float(from_units(result[column]))
    result['items'] = []
    for item in items:
        line = dict(item)
        line['qty'] = float(from_units(line['qty']))
        line['price'] = float(from_units(line['price']))
        result['items'].append(line)
    return jsonify(result)


@app.route('/api/invoice/<inv_id>', methods=['DELETE'])
def delete_invoice(inv_id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("PRAGMA foreign_keys = ON;")
    cursor.execute("DELETE FROM invoices WHERE id = ?", (inv_id,))
    conn.commit()
    conn.close()
    return jsonify({'message': f'Invoice {inv_id} deleted.'})


if __name__ == '__main__':
    init_db()
    # Debug mode is opt-in: FLASK_DEBUG=1. The Werkzeug debugger executes code
    # for anyone who can reach the port, so it must never be the default.
    app.run(
        host=os.environ.get('HOST', '0.0.0.0'),
        port=int(os.environ.get('PORT', '5090')),
        debug=os.environ.get('FLASK_DEBUG') == '1',
        threaded=True,
    )
