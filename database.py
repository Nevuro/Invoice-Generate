import os
import sqlite3

from money import to_units

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_NAME = os.path.join(BASE_DIR, "invoice_database.db")

# The money, rate and quantity columns are integers; see money.py for what one
# unit of each column means. Nothing in this schema is a REAL any more, so an
# amount cannot pick up a binary-float error on the way in or out.
_INVOICES_DDL = '''
    CREATE TABLE {if_not_exists} {name} (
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
        subtotal INTEGER NOT NULL DEFAULT 0,
        tax_rate INTEGER NOT NULL DEFAULT 0,
        tax_reason TEXT,
        discount_rate INTEGER NOT NULL DEFAULT 0,
        discount_reason TEXT,
        grand_total INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
'''

_ITEMS_DDL = '''
    CREATE TABLE {if_not_exists} {name} (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        invoice_id TEXT NOT NULL,
        description TEXT,
        qty INTEGER NOT NULL DEFAULT 100,
        price INTEGER NOT NULL DEFAULT 0,
        FOREIGN KEY (invoice_id) REFERENCES invoices (id) ON DELETE CASCADE
    )
'''

INVOICE_COLUMNS = (
    'id', 'inv_date', 'due_date', 'billed_from', 'billed_to', 'payment_terms',
    'payment_methods', 'bank_details', 'notes', 'authorized_signature',
    'subtotal', 'tax_rate', 'tax_reason', 'discount_rate', 'discount_reason',
    'grand_total', 'created_at',
)
ITEM_COLUMNS = ('id', 'invoice_id', 'description', 'qty', 'price')

# The six columns that used to be REAL, per table.
DECIMAL_COLUMNS = {
    'invoices': ('subtotal', 'tax_rate', 'discount_rate', 'grand_total'),
    'invoice_items': ('qty', 'price'),
}


def get_db_connection():
    # Pass timeout=10.0 to prevent thread lock delays
    conn = sqlite3.connect(DB_NAME, timeout=10.0)
    conn.row_factory = sqlite3.Row
    # Fast WAL mode PRAGMAs per connection
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


def _create_tables(conn, invoices='invoices', items='invoice_items', if_not_exists=True):
    flag = 'IF NOT EXISTS' if if_not_exists else ''
    conn.execute(_INVOICES_DDL.format(name=invoices, if_not_exists=flag)).close()
    conn.execute(_ITEMS_DDL.format(name=items, if_not_exists=flag)).close()


def _column_types(conn, table):
    return {row['name']: (row['type'] or '').upper()
            for row in conn.execute(f'PRAGMA table_info({table})')}


def needs_conversion(conn):
    """True when this database still has a decimal column declared REAL."""
    for table, columns in DECIMAL_COLUMNS.items():
        types = _column_types(conn, table)
        if not types:
            continue
        for column in columns:
            if types.get(column) not in ('INTEGER', 'INT'):
                return True
    return False


def convert_to_units(conn):
    """Rewrite an existing database so its figures are whole numbers.

    Every stored value is read exactly as it was printed (45.55, not the float
    that was nearest to it), scaled by 100 and rounded half away from zero, so
    no amount moves by a piastre. Both tables are rebuilt and swapped in one
    transaction; a database that is already integer is left alone, which makes
    this safe to run on every start.
    """
    if not needs_conversion(conn):
        return False

    # DDL and the swap below need foreign keys off, and the pragma is ignored
    # inside a transaction, so it goes first.
    conn.execute('PRAGMA foreign_keys = OFF')
    try:
        _create_tables(conn, invoices='invoices_new', items='invoice_items_new',
                       if_not_exists=False)

        # Each read cursor is closed before the next write: SQLite refuses to
        # drop a table while another statement still holds it open.
        reader = conn.execute('SELECT * FROM invoices')
        invoices = reader.fetchall()
        reader.close()
        for row in invoices:
            values = dict(row)
            for column in DECIMAL_COLUMNS['invoices']:
                values[column] = to_units(values[column])
            conn.execute(
                'INSERT INTO invoices_new ({}) VALUES ({})'.format(
                    ', '.join(INVOICE_COLUMNS), ', '.join('?' * len(INVOICE_COLUMNS))),
                [values[column] for column in INVOICE_COLUMNS])

        reader = conn.execute('SELECT * FROM invoice_items')
        items = reader.fetchall()
        reader.close()
        for row in items:
            values = dict(row)
            for column in DECIMAL_COLUMNS['invoice_items']:
                values[column] = to_units(values[column])
            conn.execute(
                'INSERT INTO invoice_items_new ({}) VALUES ({})'.format(
                    ', '.join(ITEM_COLUMNS), ', '.join('?' * len(ITEM_COLUMNS))),
                [values[column] for column in ITEM_COLUMNS])

        conn.execute('DROP TABLE invoice_items')
        conn.execute('DROP TABLE invoices')
        conn.execute('ALTER TABLE invoices_new RENAME TO invoices')
        conn.execute('ALTER TABLE invoice_items_new RENAME TO invoice_items')
        _create_indexes(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute('PRAGMA foreign_keys = ON')

    return True


def _create_indexes(conn):
    conn.execute("CREATE INDEX IF NOT EXISTS idx_invoices_date ON invoices(inv_date);").close()
    conn.execute("CREATE INDEX IF NOT EXISTS idx_items_invoice ON invoice_items(invoice_id);").close()


def init_db():
    conn = get_db_connection()
    # Close every statement as it finishes: an open cursor keeps the schema
    # read-locked, and the conversion below has to drop and rename tables.
    conn.execute("PRAGMA journal_mode = WAL;").close()

    _create_tables(conn)
    conn.commit()

    # A database written before this change still holds REAL columns; convert
    # it here so the app never reads one. The swap drops the old tables and
    # their indexes, so the indexes are made afterwards.
    convert_to_units(conn)

    _create_indexes(conn)
    conn.commit()
    conn.close()


if __name__ == "__main__":
    init_db()
