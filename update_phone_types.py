"""Validate pending contact phones with Twilio Line Type Intelligence."""
import os
import time
from contextlib import closing

import psycopg2
from dotenv import load_dotenv
from twilio.base.exceptions import TwilioRestException
from twilio.http.http_client import TwilioHttpClient
from twilio.rest import Client


PLACEHOLDERS = {'0000000000', '1111111111', '1234567890', '1234567891'}


def lookup(phone, client):
    if phone in PLACEHOLDERS or phone[0] not in '23456789':
        return False, 'invalid', 'Invalid Number'
    try:
        result = client.lookups.v2.phone_numbers('+1' + phone).fetch(
            fields='line_type_intelligence')
    except TwilioRestException as error:
        if error.code == 20404:
            return False, 'invalid', 'Invalid Number'
        raise
    if result.valid is False:
        return False, 'invalid', 'Invalid Number'
    info = result.line_type_intelligence or {}
    if info.get('error_code') or not info.get('type'):
        raise ValueError('Twilio did not return a usable line type')
    kind = info['type'].lower()
    return kind == 'mobile', kind, info.get('carrier_name') or 'Unknown'


def validate(conn, client):
    # A single session owns the paid queue. A restart resumes after each
    # committed result. Transient failures remain eligible on the next run.
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute('SELECT pg_try_advisory_lock(72108, 8701)')
        if not cur.fetchone()[0]:
            print('Another phone validation worker is active.')
            return 0
        after = ''
        validated = failed = 0
        while True:
            cur.execute("""
                SELECT DISTINCT phone FROM contacts WHERE phone_validated_at IS NULL
                AND phone ~ '^[0-9]{10}$' AND phone > %s
                ORDER BY phone LIMIT 250
            """, (after,))
            phones = cur.fetchall()
            if not phones:
                break
            for (phone,) in phones:
                after = phone
                try:
                    mobile, kind, carrier = lookup(phone, client)
                except (TwilioRestException, ValueError) as error:
                    failed += 1
                    print(f'Phone lookup incomplete ({type(error).__name__}, '
                          f'code={getattr(error, "code", None)}).')
                    if isinstance(error, TwilioRestException) and error.status in (401, 403, 429):
                        return 1
                    continue
                finally:
                    if phone not in PLACEHOLDERS and phone[0] in '23456789':
                        time.sleep(0.5)
                cur.execute("""
                    UPDATE contacts SET is_mobile=%s, line_type=%s, carrier_name=%s,
                        phone_validated_at=CURRENT_TIMESTAMP
                    WHERE phone=%s AND phone_validated_at IS NULL
                """, (mobile, kind, carrier, phone))
                validated += 1
            print(f'Validated {validated} phones; {failed} unresolved.', flush=True)
        print(f'Finished phone validation: {validated} validated; {failed} unresolved.')
        return int(bool(failed))


if __name__ == '__main__':
    load_dotenv()
    client = Client(os.environ['TWILIO_ACCOUNT_SID'], os.environ['TWILIO_AUTH_TOKEN'],
                    http_client=TwilioHttpClient(timeout=20))
    options = {} if os.getenv('DATABASE_URL') else {
        'host': os.environ['DB_HOST'], 'port': os.getenv('DB_PORT', '5432'),
        'dbname': os.environ['DB_NAME'], 'user': os.environ['DB_USER'],
        'password': os.environ['DB_PASSWORD']}
    with closing(psycopg2.connect(os.getenv('DATABASE_URL'), connect_timeout=10,
                                  **options)) as connection:
        raise SystemExit(validate(connection, client))
