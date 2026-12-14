"""Classify outstanding receivables by days past their due date."""
from api.business_dates import business_day


def aging_fields(row, today, payment_terms_days=30):
    """Use explicit due dates first; legacy rows use configured payment terms.

    Unknown dates and ambiguous links must not appear in overdue totals.
    The original invoice-age field is intentionally preserved by callers.
    """
    if row.get('needsReview'):
        return {'overdueDays': None, 'agingBucket': 'review'}
    if row['remain'] <= 0:
        return {'overdueDays': None, 'agingBucket': 'settled'}
    explicit = row.get('dueDate')
    if explicit not in (None, ''):
        due = business_day(explicit)
        days = (today - due).days if due else None
    else:
        invoice = business_day(row.get('date'))
        days = (today - invoice).days - max(0, int(payment_terms_days)) if invoice else None
    if days is None:
        return {'overdueDays': None, 'agingBucket': 'unknown'}
    if days <= 0:
        bucket = 'not_due'
    elif days <= 30:
        bucket = '1_30'
    elif days <= 60:
        bucket = '31_60'
    elif days <= 90:
        bucket = '61_90'
    else:
        bucket = 'over_90'
    return {'overdueDays': max(0, days), 'agingBucket': bucket}
