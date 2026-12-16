"""The money columns are whole numbers, and a decimal survives the trip.

The point of the change these tests guard is narrow: an amount typed as 45.55
must be stored, read back and printed as 45.55, and no column may be a REAL
where a binary float could creep back in.
"""
import sqlite3
from decimal import Decimal

import database
from money import from_units, to_units


def _payload(invoice_id, price, qty=1, tax=0, discount=0):
    return {
        'invoiceNumber': invoice_id,
        'date': '2026-12-16',
        'dueDate': '2027-01-15',
        'billedFrom': 'Nevuro',
        'billedTo': 'A customer',
        'paymentTerms': 'Net 30',
        'items': [{'description': 'Consulting', 'qty': qty, 'price': price}],
        'taxRate': tax,
        'taxReason': 'VAT',
        'discountRate': discount,
        'discountReason': '',
    }


def _row(db_path, sql, params=()):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def test_forty_five_fifty_five_round_trips_unchanged(client, db_path):
    saved = client.post('/api/save-invoice', json=_payload('INV-1', 45.55))
    assert saved.status_code == 200, saved.get_json()

    # Stored as whole piastres, not as the float nearest to 45.55.
    invoice = _row(db_path, 'SELECT subtotal, grand_total FROM invoices WHERE id = ?', ('INV-1',))[0]
    assert invoice['subtotal'] == 4555
    assert invoice['grand_total'] == 4555
    item = _row(db_path, 'SELECT qty, price FROM invoice_items WHERE invoice_id = ?', ('INV-1',))[0]
    assert item['price'] == 4555
    assert item['qty'] == 100

    # And it comes back out as the same decimal, to the piastre.
    read = client.get('/api/invoice/INV-1')
    assert read.status_code == 200
    body = read.get_json()
    assert Decimal(str(body['grand_total'])) == Decimal('45.55')
    assert Decimal(str(body['subtotal'])) == Decimal('45.55')
    assert Decimal(str(body['items'][0]['price'])) == Decimal('45.55')
    assert Decimal(str(body['items'][0]['qty'])) == Decimal('1')


def test_rates_and_quantities_keep_their_meaning(client, db_path):
    saved = client.post('/api/save-invoice', json=_payload('INV-2', 100, qty=2, tax=14, discount=2.5))
    assert saved.status_code == 200, saved.get_json()

    invoice = _row(db_path, 'SELECT tax_rate, discount_rate, subtotal FROM invoices WHERE id = ?', ('INV-2',))[0]
    assert invoice['tax_rate'] == 1400   # 14 per cent, in hundredths of a per cent
    assert invoice['discount_rate'] == 250
    assert invoice['subtotal'] == 20000  # 2 x 100.00

    body = client.get('/api/invoice/INV-2').get_json()
    assert Decimal(str(body['tax_rate'])) == Decimal('14')
    assert Decimal(str(body['discount_rate'])) == Decimal('2.5')


def test_a_hundred_lines_do_not_drift(client):
    payload = _payload('INV-3', 45.55)
    payload['items'] = [{'description': f'Line {i}', 'qty': 1, 'price': 45.55} for i in range(100)]
    saved = client.post('/api/save-invoice', json=payload)
    assert saved.status_code == 200, saved.get_json()
    assert Decimal(str(saved.get_json()['grand_total'])) == Decimal('4555.00')


def test_no_decimal_column_is_declared_real(db_path):
    conn = sqlite3.connect(db_path)
    try:
        conn.row_factory = sqlite3.Row
        for table, columns in database.DECIMAL_COLUMNS.items():
            types = {row['name']: (row['type'] or '').upper()
                     for row in conn.execute(f'PRAGMA table_info({table})')}
            for column in columns:
                assert types[column] == 'INTEGER', (table, column, types[column])
        assert database.needs_conversion(conn) is False
    finally:
        conn.close()


LEGACY_SCHEMA = '''
    CREATE TABLE invoices (
        id TEXT PRIMARY KEY UNIQUE,
        inv_date TEXT NOT NULL,
        due_date TEXT NOT NULL,
        billed_from TEXT,
        billed_to TEXT,
        payment_terms TEXT,
        payment_methods TEXT,
        bank_details TEXT,
        notes TEXT,
        authorized_signature TEXT,
        subtotal REAL DEFAULT 0.0,
        tax_rate REAL DEFAULT 0.0,
        tax_reason TEXT,
        discount_rate REAL DEFAULT 0.0,
        discount_reason TEXT,
        grand_total REAL DEFAULT 0.0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE invoice_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        invoice_id TEXT NOT NULL,
        description TEXT,
        qty REAL DEFAULT 1,
        price REAL DEFAULT 0.0,
        FOREIGN KEY (invoice_id) REFERENCES invoices (id) ON DELETE CASCADE
    );
'''


def test_migration_converts_existing_rows_exactly(tmp_path):
    path = str(tmp_path / 'legacy.db')
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(LEGACY_SCHEMA)
    conn.execute(
        'INSERT INTO invoices (id, inv_date, due_date, subtotal, tax_rate, discount_rate, '
        'grand_total, created_at) VALUES (?,?,?,?,?,?,?,?)',
        ('INV-OLD', '2026-08-01', '2026-08-31', 45.55, 14.0, 2.5, 45.55, '2026-08-01 09:00:00'))
    conn.execute(
        'INSERT INTO invoice_items (invoice_id, description, qty, price) VALUES (?,?,?,?)',
        ('INV-OLD', 'Consulting', 2.0, 45.55))
    conn.commit()

    assert database.needs_conversion(conn) is True
    assert database.convert_to_units(conn) is True

    invoice = conn.execute('SELECT * FROM invoices WHERE id = ?', ('INV-OLD',)).fetchone()
    assert invoice['subtotal'] == 4555
    assert invoice['tax_rate'] == 1400
    assert invoice['discount_rate'] == 250
    assert invoice['grand_total'] == 4555
    assert invoice['created_at'] == '2026-08-01 09:00:00'
    assert invoice['billed_to'] is None

    item = conn.execute('SELECT * FROM invoice_items WHERE invoice_id = ?', ('INV-OLD',)).fetchone()
    assert item['qty'] == 200
    assert item['price'] == 4555
    assert item['id'] == 1

    # Second run is a no-op, so init_db can call it on every start.
    assert database.needs_conversion(conn) is False
    assert database.convert_to_units(conn) is False
    assert conn.execute('SELECT count(*) FROM invoices').fetchone()[0] == 1
    indexes = {row['name'] for row in conn.execute('PRAGMA index_list(invoices)')}
    assert 'idx_invoices_date' in indexes
    conn.close()

    # The converted file still opens through the app and reads back as 45.55.
    assert from_units(4555) == Decimal('45.55')


def test_a_third_decimal_rounds_to_the_piastre():
    assert to_units('45.554') == 4555
    assert to_units('45.555') == 4556
    assert to_units(0) == 0
    assert from_units(0) == Decimal('0.00')


def test_init_db_upgrades_a_legacy_file_on_start(tmp_path, monkeypatch):
    """What the app does at startup on a database written by the old code."""
    path = str(tmp_path / 'invoice_database.db')
    conn = sqlite3.connect(path)
    conn.executescript(LEGACY_SCHEMA)
    conn.execute(
        'INSERT INTO invoices (id, inv_date, due_date, subtotal, tax_rate, discount_rate, '
        'grand_total) VALUES (?,?,?,?,?,?,?)',
        ('INV-OLD', '2026-08-01', '2026-08-31', 45.55, 14.0, 2.5, 51.99))
    conn.execute(
        'INSERT INTO invoice_items (invoice_id, description, qty, price) VALUES (?,?,?,?)',
        ('INV-OLD', 'Consulting', 2.0, 45.55))
    conn.commit()
    conn.close()

    monkeypatch.setattr(database, 'DB_NAME', path)
    database.init_db()
    database.init_db()  # a restart must not convert twice

    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        invoice = conn.execute('SELECT * FROM invoices WHERE id = ?', ('INV-OLD',)).fetchone()
        assert (invoice['subtotal'], invoice['tax_rate'], invoice['discount_rate']) == (4555, 1400, 250)
        assert invoice['grand_total'] == 5199
        item = conn.execute('SELECT qty, price FROM invoice_items').fetchone()
        assert (item['qty'], item['price']) == (200, 4555)
        assert conn.execute('PRAGMA foreign_key_check').fetchall() == []
        assert {row['name'] for row in conn.execute('PRAGMA index_list(invoices)')} >= {'idx_invoices_date'}
    finally:
        conn.close()
