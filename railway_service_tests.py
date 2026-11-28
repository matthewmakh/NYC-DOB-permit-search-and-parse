"""Regression checks for dashboard readiness, pool ownership, and phone validation."""
import os
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault('DATABASE_URL', 'postgresql://unused@localhost:1/unused')
import _pipeline_path
import app as dashboard
import update_phone_types as phones


class RailwayServiceTests(unittest.TestCase):
    def test_database_outage_fails_readiness(self):
        with dashboard.app.test_request_context('/api/health'), \
                patch.object(dashboard, 'DatabaseConnection', side_effect=RuntimeError('offline')):
            response, status = dashboard.health_check()
        self.assertEqual(status, 503)
        self.assertFalse(response.json['success'])

    def test_exhausted_pool_does_not_replace_pool_with_outstanding_loans(self):
        pool = MagicMock()
        pool.getconn.side_effect = dashboard.pool.PoolError('pool exhausted')
        with patch.object(dashboard, 'db_pool', pool), patch.object(dashboard, 'init_db_pool') as init:
            with self.assertRaises(dashboard.pool.PoolError):
                dashboard.get_db_connection()
            init.assert_not_called()

    def test_closed_connection_releases_pool_slot(self):
        pool, conn = MagicMock(), MagicMock(closed=1)
        with patch.object(dashboard, 'db_pool', pool):
            dashboard.return_db_connection(conn)
        pool.putconn.assert_called_once_with(conn, close=True)

    def test_commit_failure_reaches_caller(self):
        conn = MagicMock()
        conn.commit.side_effect = RuntimeError('commit failed')
        with patch.object(dashboard, 'get_db_connection', return_value=conn), \
                patch.object(dashboard, 'return_db_connection') as release:
            with self.assertRaisesRegex(RuntimeError, 'commit failed'), dashboard.DatabaseConnection():
                pass
        release.assert_called_once_with(conn)

    def test_placeholder_skips_paid_api(self):
        self.assertEqual(phones.lookup('0000000000', None), (False, 'invalid', 'Invalid Number'))

    def test_missing_phone_type_remains_eligible_for_retry(self):
        client = MagicMock()
        response = client.lookups.v2.phone_numbers.return_value.fetch.return_value
        response.valid, response.line_type_intelligence = True, {'type': None}
        with self.assertRaises(ValueError):
            phones.lookup('2125550100', client)
        response.line_type_intelligence = {'type': 'mobile', 'carrier_name': 'Synthetic'}
        self.assertEqual(phones.lookup('2125550100', client), (True, 'mobile', 'Synthetic'))


if __name__ == '__main__':
    unittest.main()
