"""Offline checks of bot/main.py on the shared backend rules; every Telegram call is mocked."""
import importlib
import unittest
from types import SimpleNamespace as Object
from unittest.mock import patch

import test_shared_rules as fixtures
from backend import db
from backend.drafts import draft_data
from backend.security import create_challenge


def import_bot():
    # Importing the bot must not touch the database or start polling/workers.
    with patch.object(db, 'get_db', side_effect=AssertionError('DB at import')):
        module = importlib.import_module('bot.main')
    module.get_db = db.get_db
    return module


class BotTests(unittest.TestCase):
    setUp = fixtures.SharedRulesTests.setUp
    tearDown = fixtures.SharedRulesTests.tearDown
    user = fixtures.SharedRulesTests.user
    create = fixtures.SharedRulesTests.create
    execute = fixtures.SharedRulesTests.execute
    image = fixtures.SharedRulesTests.image

    @classmethod
    def setUpClass(cls):
        cls.module = import_bot()

    def message(self, text, user_id=6000000001, **extra):
        user = Object(id=user_id, username='audit', first_name='Audit', last_name=None)
        return Object(from_user=user, chat=Object(id=user_id), text=text, **extra)

    def challenge(self):
        conn = db.get_db()
        token, code = create_challenge(conn.cursor(), 'browser')
        conn.commit(); conn.close()
        return token, code

    def draft(self, user_id=6000000001):
        with draft_data(user_id, user_id) as data:
            return dict(data)

    def test_login_needs_code_and_restores_existing_draft(self):
        token, code = self.challenge()
        message = self.message('/start web_' + token)
        with draft_data(6000000001, 6000000001) as data: data.update(flow_step='price', price=900000)
        with patch.object(self.module.bot, 'reply_to'):
            self.module.send_welcome(message)
            self.assertIsNone(self.execute('SELECT approved_at FROM web_login_tokens')[0][0])
            message.text = code
            self.module.route_text_by_flow_step(message)
        self.assertIsNotNone(self.execute('SELECT approved_at FROM web_login_tokens')[0][0])
        self.assertEqual((self.draft()['flow_step'], self.draft()['price']), ('price', 900000))

    def test_repeated_login_link_keeps_original_step(self):
        token, code = self.challenge()
        with draft_data(6000000001, 6000000001) as data: data.update(flow_step='description')
        with patch.object(self.module.bot, 'reply_to'):
            self.module.send_welcome(self.message('/start web_' + token))
            self.module.send_welcome(self.message('/start web_' + token))
            self.module.route_text_by_flow_step(self.message(code))
        self.assertEqual(self.draft()['flow_step'], 'description')

    def test_exhausted_login_releases_user(self):
        token, _ = self.challenge()
        with draft_data(6000000001, 6000000001) as data: data.update(flow_step='price')
        with patch.object(self.module.bot, 'reply_to') as reply:
            self.module.send_welcome(self.message('/start web_' + token))
            for _ in range(5):
                self.module.route_text_by_flow_step(self.message('000000'))
        draft = self.draft()
        self.assertNotIn('web_login_token', draft)
        self.assertEqual(draft['flow_step'], 'price')
        self.assertIn('qayta boshlang', reply.call_args.args[1])

    def test_expired_login_releases_user_on_first_message(self):
        token, code = self.challenge()
        self.execute("UPDATE web_login_tokens SET expires_at='2000-01-01'")
        with patch.object(self.module.bot, 'reply_to'):
            self.module.send_welcome(self.message('/start web_' + token))
            self.module.route_text_by_flow_step(self.message(code))
        self.assertNotIn('web_login_token', self.draft())
        self.assertIsNone(self.execute('SELECT approved_at FROM web_login_tokens')[0][0])

    def test_cancel_during_login_keeps_listing_draft(self):
        token, _ = self.challenge()
        with draft_data(6000000001, 6000000001) as data: data.update(flow_step='price', university='TATU')
        with patch.object(self.module.bot, 'reply_to'), patch.object(self.module.bot, 'send_message'):
            self.module.send_welcome(self.message('/start web_' + token))
            self.module.cancel_command(self.message('/cancel'))
        self.assertEqual(self.draft(), {'flow_step': 'price', 'university': 'TATU'})

    def test_phone_uses_shared_rule(self):
        with draft_data(6000000001, 6000000001) as data: data.update(flow_step='phone')
        with patch.object(self.module.bot, 'reply_to') as reply, patch.object(self.module.bot, 'send_message'):
            self.module.handle_phone(self.message('salom 12'))
            self.assertEqual(self.draft()['flow_step'], 'phone')
            self.assertIn('Telefon', reply.call_args.args[1])
            self.module.handle_phone(self.message('+998 90 123-45-67'))
        self.assertEqual((self.draft()['flow_step'], self.draft()['phone']), ('photos', '+998901234567'))

    def test_matching_search_saves_gender_preferences_and_links_site(self):
        listing = self.create()
        seeker = 6000000002; self.user(seeker)
        with draft_data(seeker, seeker) as data:
            data.update(s_gender='female', s_preferred_gender='male', s_price_min=0, s_price_max=1000000, s_amenities=[], s_district='Yunusobod')
        with patch.object(self.module.bot, 'send_message') as send:
            self.module.run_search_and_reply(seeker, seeker)
        self.assertGreaterEqual(send.call_count, 2)
        buttons = [button.url for row in send.call_args.kwargs['reply_markup'].keyboard for button in row]
        self.assertIn(f"/xarita?listing={listing['listing_id']}", buttons[-1])
        row = self.execute('SELECT * FROM search_preferences WHERE telegram_user_id=?', (seeker,))[0]
        self.assertEqual((row['seeker_gender'], row['preferred_gender']), ('female', 'male'))

    def test_search_database_error_is_reported(self):
        with draft_data(6000000001, 6000000001) as data: data.update(s_gender='male', s_preferred_gender='any')
        with patch.object(self.module, 'save_search_preferences', side_effect=RuntimeError('fixture')), patch.object(self.module.bot, 'send_message') as send, patch('builtins.print'):
            self.module.run_search_and_reply(6000000001, 6000000001)
        self.assertIn('xatolik', send.call_args.args[1])

    def test_held_publication_is_not_announced_as_published(self):
        call = Object(id='callback', data='confirm_yes', from_user=Object(id=6000000001, username='audit'), message=Object(chat=Object(id=6000000001), message_id=7))
        with patch.object(self.module.bot, 'answer_callback_query'), patch.object(self.module.bot, 'edit_message_text') as edit, patch.object(self.module, 'save_listing_to_db', return_value={'listing_id': 1, 'status': 'hidden_pending_review'}):
            self.module.handle_confirm(call)
        self.assertIn('tekshiruvga', edit.call_args.args[0])

    def test_bot_publication_uses_shared_coordinates_and_duplicate_rules(self):
        self.create(photos=[self.image()])
        user_id = 6000000002; self.user(user_id)
        with draft_data(user_id, user_id) as data:
            data.update(self.payload, needed=1, phone=None, photos=['synthetic-photo'], amenities=[])
        with patch.object(self.module, 'UPLOAD_DIR', self.directory.name), patch.object(self.module.bot, 'get_file', return_value=Object(file_size=1000, file_path='fixture')), patch.object(self.module.bot, 'download_file', return_value=self.image()):
            created = self.module.save_listing_to_db(user_id, user_id)
        self.assertEqual(created['status'], 'hidden_pending_review')
        self.assertNotEqual(created['listing']['lat'], self.payload['lat'])

    def test_my_listings_and_manage_use_shared_lifecycle(self):
        listing = self.create()['listing_id']
        self.execute("UPDATE listings SET expires_at='2000-01-01' WHERE id=?", (listing,))
        with patch.object(self.module.bot, 'send_message') as send:
            self.module.my_listings(self.message('/my'))
        self.assertIn('Muddati tugagan', send.call_args.args[1])
        call = Object(id='cb', data=f'ext_{listing}', from_user=Object(id=6000000001), message=Object(chat=Object(id=6000000001), message_id=3))
        with patch.object(self.module.bot, 'answer_callback_query'), patch.object(self.module.bot, 'edit_message_text'):
            self.module.handle_manage_listing(call)
        self.assertEqual(self.execute('SELECT status FROM listings')[0][0], 'active')
        stranger = Object(id='cb', data=f'del_{listing}', from_user=Object(id=6000000009), message=call.message)
        with patch.object(self.module.bot, 'answer_callback_query') as answer:
            self.module.handle_manage_listing(stranger)
        self.assertTrue(answer.call_args.kwargs.get('show_alert'))
        self.assertEqual(self.execute('SELECT status FROM listings')[0][0], 'active')

    # Regressions found in the 2026-11-30 review.
    def test_my_command_is_dispatched_before_flow_input_handlers(self):
        # telebot uses the first matching handler: /my typed while entering the price or
        # description used to be swallowed as input (and saved as the description).
        functions = [handler['function'] for handler in self.module.bot.message_handlers]
        position = functions.index(self.module.my_listings)
        for flow_handler in (self.module.handle_room_count_invalid, self.module.handle_price_invalid, self.module.handle_description, self.module.handle_phone, self.module.handle_search_price_min):
            self.assertLess(position, functions.index(flow_handler))

    def test_description_ignores_unknown_commands(self):
        with draft_data(6000000001, 6000000001) as data: data.update(flow_step='description')
        with patch.object(self.module.bot, 'reply_to') as reply, patch.object(self.module.bot, 'send_message'):
            self.module.handle_description(self.message('/help'))
            self.assertEqual(self.draft(), {'flow_step': 'description'})
            self.assertIn('/skip', reply.call_args.args[1])
            self.module.handle_description(self.message('/skip'))
        self.assertEqual(self.draft()['flow_step'], 'phone_visibility')
        self.assertIsNone(self.draft()['description'])

    def test_removal_asks_for_confirmation(self):
        listing = self.create()['listing_id']
        def call(data, user_id=6000000001):
            return Object(id='cb', data=data, from_user=Object(id=user_id), message=Object(chat=Object(id=user_id), message_id=3))
        with patch.object(self.module.bot, 'answer_callback_query'), patch.object(self.module.bot, 'edit_message_text') as edit:
            self.module.handle_manage_listing(call(f'del_{listing}'))
            self.assertEqual(self.execute('SELECT status FROM listings')[0][0], 'active')
            buttons = [button.callback_data for row in edit.call_args.kwargs['reply_markup'].keyboard for button in row]
            self.assertEqual(buttons, [f'delok_{listing}', f'delno_{listing}'])
            self.module.handle_manage_listing(call(f'delno_{listing}'))
            self.assertEqual(self.execute('SELECT status FROM listings')[0][0], 'active')
            self.module.handle_manage_listing(call(f'delok_{listing}'))
        self.assertEqual(self.execute('SELECT status FROM listings')[0][0], 'removed')

    def test_stranger_cannot_confirm_removal(self):
        listing = self.create()['listing_id']
        stranger = Object(id='cb', data=f'delok_{listing}', from_user=Object(id=6000000009), message=Object(chat=Object(id=6000000009), message_id=3))
        with patch.object(self.module.bot, 'answer_callback_query') as answer:
            self.module.handle_manage_listing(stranger)
        self.assertTrue(answer.call_args.kwargs.get('show_alert'))
        self.assertEqual(self.execute('SELECT status FROM listings')[0][0], 'active')

    def test_many_results_show_first_listings_and_map_link(self):
        for index in range(10):
            owner = 6000000100 + index; self.user(owner)
            self.create(owner)
        seeker = 6000000002; self.user(seeker)
        with draft_data(seeker, seeker) as data:
            data.update(s_gender='female', s_preferred_gender='any', s_amenities=[])
        with patch.object(self.module.bot, 'send_message') as send:
            self.module.run_search_and_reply(seeker, seeker)
        cards = [c for c in send.call_args_list if 'so\'m/kishi' in c.args[1]]
        self.assertEqual(len(cards), self.module.MAX_INLINE_RESULTS)
        self.assertIn('10 ta', send.call_args_list[0].args[1])
        self.assertIn('/xarita', send.call_args.kwargs['reply_markup'].keyboard[0][0].url)

    def test_bot_price_range_matches_site(self):
        # The bot used to allow 100 000 - 20 000 000 while the site and API allow 1 - 100 000 000.
        from backend.catalogs import PRICE_MAX
        for price, accepted in ((50_000, True), (30_000_000, True), (PRICE_MAX, True), (0, False), (PRICE_MAX + 1, False)):
            with self.subTest(price=price):
                with draft_data(6000000001, 6000000001) as data: data.clear(); data.update(flow_step='price')
                with patch.object(self.module.bot, 'reply_to'), patch.object(self.module.bot, 'send_message'):
                    self.module.handle_price(self.message(str(price)))
                self.assertEqual(self.draft().get('price'), price if accepted else None)
        self.assertEqual(self.module.parse_optional_price(str(PRICE_MAX)), (PRICE_MAX, None))
        self.assertIsNotNone(self.module.parse_optional_price(str(PRICE_MAX + 1))[1])

    def test_flow_step_is_read_once_per_message(self):
        message = self.message('900000')
        with patch.object(self.module, 'current_flow_step', return_value='price') as read:
            self.assertEqual(self.module.step_of(message), 'price')
            self.assertEqual(self.module.step_of(message), 'price')
        self.assertEqual(read.call_count, 1)


if __name__ == '__main__': unittest.main()
