"""Regressions found in the 2026-11-28 audit."""
import hashlib
import hmac
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import test_shared_rules as fixtures
from backend import db, main
from backend.listing_service import ListingServiceError, normalize_phone
from backend.notifications import enqueue_publication


def fixtures_catalog():
    from backend.catalogs import UNIVERSITIES
    return UNIVERSITIES


class AuditRegressionTests(unittest.TestCase):
    setUp = fixtures.SharedRulesTests.setUp
    tearDown = fixtures.SharedRulesTests.tearDown
    user = fixtures.SharedRulesTests.user
    create = fixtures.SharedRulesTests.create
    execute = fixtures.SharedRulesTests.execute
    image = fixtures.SharedRulesTests.image

    def test_stale_saved_search_does_not_block_publication(self):
        self.user(6_000_000_002); self.user(6_000_000_003)
        self.execute("INSERT INTO search_preferences (telegram_user_id, districts) VALUES (?, ?)", (6_000_000_002, '["Renamed district"]'))
        self.execute("INSERT INTO search_preferences (telegram_user_id, districts) VALUES (?, ?)", (6_000_000_003, '[]'))
        listing = self.create()['listing_id']
        rows = self.execute('SELECT chat_id FROM notification_outbox')
        self.assertEqual([row[0] for row in rows], ['6000000003'])
        conn = db.get_db(); enqueue_publication(conn.cursor(), listing); conn.commit(); conn.close()

    def test_recommended_survives_stale_preferences(self):
        self.create()
        self.execute("INSERT INTO search_preferences (telegram_user_id, districts) VALUES (?, ?)", (6_000_000_001, '["Renamed district"]'))
        from backend.security import make_session_cookie
        with TestClient(main.app) as client:
            client.cookies.set('sigamiz_session', make_session_cookie(6_000_000_001))
            response = client.get('/api/recommended')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 1)

    def test_listing_photos_are_loaded_once_per_request(self):
        self.create(photos=[self.image()])
        for user_id in (6_000_000_002, 6_000_000_003):
            self.user(user_id); self.create(user_id)
        with TestClient(main.app) as client, patch.object(main, 'get_listing_photos', wraps=main.get_listing_photos) as photos:
            body = client.get('/api/listings').json()
        self.assertEqual(len(body), 3)
        self.assertEqual(photos.call_count, 1)
        self.assertEqual(sum(len(item['photos']) for item in body), 1)

    def test_telegram_widget_login_rejects_invalid_id(self):
        token = '123456:fixture-token'
        payload = {'id': 'not-a-number', 'auth_date': str(int(time.time())), 'first_name': 'Audit'}
        check = '\n'.join(f'{key}={payload[key]}' for key in sorted(payload))
        payload['hash'] = hmac.new(hashlib.sha256(token.encode()).digest(), check.encode(), hashlib.sha256).hexdigest()
        with patch.object(main, 'BOT_TOKEN', token), TestClient(main.app) as client:
            self.assertEqual(client.post('/api/auth/telegram', json=payload).status_code, 400)

    def test_geocode_rejects_oversized_query_before_external_call(self):
        with TestClient(main.app) as client, patch.object(main.requests, 'get') as external:
            self.assertEqual(client.get('/api/geocode', params={'address': 'x' * 201}).status_code, 400)
        external.assert_not_called()

    def test_seed_follows_shared_rules_and_refuses_postgres(self):
        from backend import seed
        from backend.search import search_clause
        with patch('builtins.print'):
            seed.seed()
        rows = self.execute('SELECT * FROM listings')
        self.assertEqual(len(rows), len(seed.TEST_LISTINGS))
        self.assertTrue(all(row['university'] in fixtures_catalog() for row in rows))
        self.assertTrue(all(row['location_blurred'] == 1 for row in rows))
        clause, params = search_clause({})
        self.assertEqual(len(self.execute('SELECT id FROM listings WHERE ' + clause, params)), len(rows))
        self.assertEqual(self.execute("SELECT COUNT(*) FROM listings WHERE datetime(expires_at) > datetime('now', '+8 days')")[0][0], 0)
        with patch.object(db, 'DATABASE_URL', 'postgresql://disposable'), self.assertRaises(SystemExit):
            seed.seed()

    def test_phone_rule_is_shared(self):
        self.assertEqual(normalize_phone('+998 (90) 123-45-67'), '+998901234567')
        for value in ('', '12345', 'abc', '+' + '1' * 16):
            with self.assertRaises(ListingServiceError):
                normalize_phone(value)


if __name__ == '__main__': unittest.main()
