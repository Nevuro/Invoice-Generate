"""Every decimal figure in the database, kept as a whole number.

The old schema declared six columns as REAL, so amounts lived as binary
floats: 45.55 was really 45.550000000000000710542735760100185871124267578125,
and a hundred of them added up to a total that did not match the printed
figures. All six columns now hold integers, and every read and write goes
through the two functions below, so the database never sees a float again.

    invoices.subtotal, invoices.grand_total, invoice_items.price
        piastres, 1/100 of the currency: 45.55 is stored as 4555
    invoices.tax_rate, invoices.discount_rate
        hundredths of a percent: 14% is stored as 1400
    invoice_items.qty
        hundredths of a unit: 2 is stored as 200

The scale is the same 100 for all six, which is why one pair of functions
covers them; what a unit means is the column's business, noted above and in
database.py.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

SCALE = 100
_QUANTUM = Decimal('0.01')


def to_units(value):
    """Return the integer the database stores for a decimal figure.

    Rounds half away from zero at the second decimal, the precision the app
    works in. Anything that is not a finite number is refused rather than
    quietly stored as zero.
    """
    if value is None or isinstance(value, bool):
        raise ValueError('a stored figure must be a number')
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f'{value!r} is not a number')
    if not number.is_finite():
        raise ValueError(f'{value!r} is not a finite number')
    return int((number.quantize(_QUANTUM, rounding=ROUND_HALF_UP) * SCALE).to_integral_value())


def from_units(value):
    """Return the decimal figure an integer column stands for."""
    if value is None:
        return Decimal('0.00')
    return (Decimal(int(value)) / SCALE).quantize(_QUANTUM)
