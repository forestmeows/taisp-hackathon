"""Offline anonymous-advice integration checks. No Telegram or Gemini requests.

Run: python -X utf8 -m unittest bot.test_advice -v
"""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bot import backend, handlers, messages
from data import db
from shared.contract import Cohort, ExtractedItem, Kind, Source, User


ADVICE_APIS = (
    'open_advice_thread', 'advice_thread', 'reply_to_advice', 'advice_message_for_retry',
    'mark_advice_delivery', 'mark_advice_receipt', 'advice_thread_for_message', 'close_advice_thread',
    'bind_advice_message',
)


class AdviceChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory(prefix='taisp-advice-test-'))
        self.enterContext(patch.dict(os.environ, {'DB_PATH': str(Path(folder) / 'test.db')}))
        # Exercise real storage regardless of the caller's USE_FAKE_DATA setting.
        for name in (*ADVICE_APIS, 'get_user', 'get_item', 'seniors_for'):
            self.enterContext(patch.object(backend, name, getattr(db, name)))
        self.no_ai = self.enterContext(patch.object(
            handlers, '_extract_and_route', new=AsyncMock(side_effect=AssertionError('Advice reached Gemini')),
        ))
        self.junior = db.save_user(User(1111111111, 'PrivateJuniorName', Cohort.Y2))
        self.senior = db.save_user(User(2222222222, 'PrivateSeniorName', Cohort.Y4, True))
        self.outsider = db.save_user(User(3333333333, 'PrivateOtherName', Cohort.Y3))
        self.item = db.save_item(ExtractedItem('Exchange advice', Kind.OPPORTUNITY, Source.TAISP),
                                 self.junior.telegram_id, True)
        with db._connect() as connection:
            connection.execute('INSERT INTO senior_links VALUES (?, ?)',
                               (self.senior.telegram_id, self.item.id))
        self.message_id = 100
        self.send = AsyncMock(side_effect=self._sent)
        self.bot = SimpleNamespace(send_message=self.send)

    async def _sent(self, *args, **kwargs):
        self.message_id += 1
        return SimpleNamespace(message_id=self.message_id)

    def message(self, user, text=None, reply_to=None, chat_type='private'):
        return SimpleNamespace(
            text=text, chat=SimpleNamespace(id=user.telegram_id, type=chat_type),
            reply_text=AsyncMock(side_effect=self._sent),
            reply_to_message=SimpleNamespace(message_id=reply_to) if reply_to is not None else None,
            from_user=SimpleNamespace(username='PrivateUsername', id=user.telegram_id),
            photo=[], document=None, forward_origin=None, caption=None,
        )

    def update(self, user, message):
        return SimpleNamespace(
            effective_user=SimpleNamespace(id=user.telegram_id), effective_message=message,
            callback_query=SimpleNamespace(message=message, data='', answer=AsyncMock(),
                                           edit_message_text=AsyncMock(), edit_message_reply_markup=AsyncMock()),
        )

    def context(self, **state):
        return SimpleNamespace(user_data=state, bot=self.bot)

    def assert_anonymous(self):
        for call in self.send.await_args_list:
            text = call.kwargs['text']
            for value in ('PrivateJuniorName', 'PrivateSeniorName', 'PrivateUsername',
                          str(self.junior.telegram_id), str(self.senior.telegram_id), 'tg://user'):
                self.assertNotIn(value, text)
            self.assertNotIn('parse_mode', call.kwargs)
            self.assertLess(len(text.encode('utf-16-le')) // 2, 4096)

    async def ask(self):
        message = self.message(self.junior)
        update = self.update(self.junior, message)
        context = self.context()
        await handlers._on_ask(update, context, self.item.id)
        self.assertIn('operator', message.reply_text.call_args.args[0])
        message.text = 'What should I prepare?'
        await handlers.handle_input(update, context)
        with db._connect() as connection:
            row = connection.execute('SELECT id FROM advice_messages ORDER BY id DESC LIMIT 1').fetchone()
        return db.advice_message_for_retry(self.junior.telegram_id, row['id'])

    async def test_roundtrip_buttons_native_replies_and_restart(self):
        entry = await self.ask()
        self.assertIsNotNone(entry['delivered_at'])
        self.assertEqual(self.send.call_args.kwargs['chat_id'], self.senior.telegram_id)
        self.assertTrue(self.send.call_args.kwargs['protect_content'])
        message = self.message(self.senior)
        update = self.update(self.senior, message)
        context = self.context()
        await handlers._on_advice_reply(update, context, self.senior, entry['thread_id'])
        message.text = 'Prepare your essay and transcript.'
        await handlers.handle_input(update, context)
        self.assertEqual(self.send.call_args.kwargs['chat_id'], self.junior.telegram_id)
        self.assertIn('Anonymous senior', self.send.call_args.kwargs['text'])
        # Fresh context simulates a restart: native Reply routes via SQLite.
        message = self.message(self.senior, 'A second tip', entry['telegram_message_id'])
        stale_context = self.context(awaiting='ask', ask_item=99999)
        await handlers.handle_input(self.update(self.senior, message), stale_context)
        self.assertNotIn('awaiting', stale_context.user_data)
        self.assertNotIn('ask_item', stale_context.user_data)
        self.assertEqual(self.send.call_args.kwargs['chat_id'], self.junior.telegram_id)
        message = self.message(self.junior, 'Thank you; which transcript?', entry['receipt_message_id'])
        await handlers.handle_input(self.update(self.junior, message), self.context())
        self.assertEqual(self.send.call_args.kwargs['chat_id'], self.senior.telegram_id)
        self.assert_anonymous()
        self.no_ai.assert_not_awaited()

    async def test_native_reply_to_prompt_after_restart(self):
        entry = await self.ask()
        message = self.message(self.senior)
        context = self.context()
        await handlers._on_advice_reply(self.update(self.senior, message), context,
                                        self.senior, entry['thread_id'])
        with db._connect() as connection:
            prompt_id = connection.execute(
                'SELECT MAX(telegram_message_id) FROM advice_routes WHERE telegram_id = ?',
                (self.senior.telegram_id,),
            ).fetchone()[0]
        reply = self.message(self.senior, 'Reply after restart', prompt_id)
        await handlers.handle_input(self.update(self.senior, reply), self.context())
        self.assertIn('Reply after restart', self.send.call_args.kwargs['text'])
        self.assertEqual(self.send.call_args.kwargs['chat_id'], self.junior.telegram_id)
        self.no_ai.assert_not_awaited()

    async def test_stale_anonymous_replies_never_reach_ai(self):
        message = self.message(self.junior)
        context = self.context()
        await handlers._on_ask(self.update(self.junior, message), context, self.item.id)
        prompt_id = context.user_data['ask_prompt_id']
        prompt_text = message.reply_text.call_args.args[0]
        reply = self.message(self.junior, 'Sensitive question', prompt_id)
        reply.reply_to_message.text = prompt_text
        reply.reply_to_message.from_user = SimpleNamespace(is_bot=True)
        # No draft after restart: decline safely instead of extracting an item.
        await handlers.handle_input(self.update(self.junior, reply), self.context())
        self.assertIn('not sent to anyone', reply.reply_text.call_args.args[0])
        self.send.assert_not_awaited()
        # The same prompt is valid while the original draft still exists.
        await handlers.handle_input(self.update(self.junior, reply), context)
        self.assertEqual(self.send.await_count, 1)
        entry = self.send.call_args.kwargs
        with db._connect() as connection:
            delivery_id = connection.execute('SELECT telegram_message_id FROM advice_messages').fetchone()[0]
            connection.execute('DELETE FROM advice_routes')
            connection.execute('DELETE FROM advice_messages')
            connection.execute('DELETE FROM advice_threads')
        stale = self.message(self.senior, 'Private answer after reset', delivery_id)
        stale.reply_to_message.text = entry['text']
        stale.reply_to_message.from_user = SimpleNamespace(is_bot=True)
        await handlers.handle_input(self.update(self.senior, stale), self.context())
        self.assertIn('not sent to anyone', stale.reply_text.call_args.args[0])
        self.assertEqual(self.send.await_count, 1)
        self.no_ai.assert_not_awaited()

    async def test_close_and_unauthorized_buttons(self):
        entry = await self.ask()
        for action, value in (('advreply', entry['thread_id']), ('advclose', entry['thread_id']),
                              ('advretry', entry['id'])):
            message = self.message(self.outsider)
            update = self.update(self.outsider, message)
            update.callback_query.data = f'{action}:{value}'
            before = self.send.await_count
            await handlers.on_button(update, self.context())
            self.assertEqual(self.send.await_count, before)
        message = self.message(self.senior)
        update = self.update(self.senior, message)
        await handlers._on_advice_close(update, self.context(), self.senior, entry['thread_id'])
        before = self.send.await_count
        # Closing twice doesn't repeatedly notify the other participant.
        await handlers._on_advice_close(update, self.context(), self.senior, entry['thread_id'])
        self.assertEqual(self.send.await_count, before)
        message = self.message(self.junior, 'Late reply', entry['receipt_message_id'])
        await handlers.handle_input(self.update(self.junior, message), self.context())
        self.assertIn('closed', message.reply_text.call_args.args[0])
        self.assertEqual(self.send.await_count, before)
        self.no_ai.assert_not_awaited()

    async def test_failed_delivery_retry_and_duplicate_taps(self):
        from telegram.error import TelegramError
        self.send.side_effect = TelegramError('Simulated blocked recipient')
        entry = await self.ask()
        self.assertIsNone(entry['delivered_at'])
        message = self.message(self.junior)
        update = self.update(self.junior, message)
        self.send.side_effect = self._sent
        await handlers._on_advice_retry(update, self.context(), self.junior, entry['id'])
        self.assertIsNotNone(db.advice_message_for_retry(self.junior.telegram_id, entry['id'])['delivered_at'])
        before = self.send.await_count
        await handlers._on_advice_retry(update, self.context(), self.junior, entry['id'])
        self.assertEqual(self.send.await_count, before)
        self.assertIn('sent anonymously', update.callback_query.edit_message_text.call_args.args[0])
        self.assert_anonymous()

    async def test_no_real_seniors_no_simulated_success(self):
        with db._connect() as connection:
            connection.execute('DELETE FROM senior_links')
        fake = db.save_user(User(900000003, 'Demo Senior', Cohort.Y4, True))
        with db._connect() as connection:
            connection.execute('INSERT INTO senior_links VALUES (?, ?)', (fake.telegram_id, self.item.id))
        message = self.message(self.junior)
        context = self.context(awaiting='ask', ask_item=self.item.id)
        await handlers._on_ask(self.update(self.junior, message), context, self.item.id)
        self.assertIn('No real senior', message.reply_text.call_args.args[0])
        self.assertNotIn('awaiting', context.user_data)
        self.send.assert_not_awaited()

    async def test_private_text_only_long_messages_and_cancel(self):
        context = self.context(awaiting='ask', ask_item=self.item.id)
        message = self.message(self.junior, chat_type='group')
        await handlers.handle_input(self.update(self.junior, message), context)
        self.assertIn('private chat', message.reply_text.call_args.args[0])
        message.chat.type = 'private'
        message.photo = [object()]
        await handlers.handle_input(self.update(self.junior, message), context)
        self.assertIn('text only', message.reply_text.call_args.args[0])
        message.photo = []
        message.text = 'x' * 2501
        await handlers.handle_input(self.update(self.junior, message), context)
        self.assertIn('shorten', message.reply_text.call_args.args[0])
        self.assertEqual(context.user_data['awaiting'], 'ask')
        # Long/announcement-like advice still goes to a senior, never Gemini.
        message.text = 'Application deadline advice: ' + 'x' * 1800
        await handlers.handle_input(self.update(self.junior, message), context)
        self.assertEqual(self.send.await_count, 1)
        context.user_data.update(awaiting='advice_reply', advice_thread=1)
        await handlers.cancel(self.update(self.junior, message), context)
        self.assertNotIn('advice_thread', context.user_data)
        self.no_ai.assert_not_awaited()

    async def test_offline_adapter_conversation(self):
        from bot import fakes
        users = {user.telegram_id: user for user in (self.junior, self.senior, self.outsider)}
        for name, value in (('_users', users), ('_items', {self.item.id: self.item}),
                            ('_senior_links', {self.item.id: {self.senior.telegram_id}}),
                            ('_advice_threads', {}), ('_advice_messages', {}), ('_advice_routes', {}), ('_pings', [])):
            self.enterContext(patch.object(fakes, name, value))
        entry = fakes.open_advice_thread(self.junior.telegram_id, self.senior.telegram_id,
                                         self.item.id, 'Offline question')
        fakes.mark_advice_delivery(entry['id'], self.senior.telegram_id, 10)
        self.assertEqual(fakes.advice_thread_for_message(self.senior.telegram_id, 10), entry['thread_id'])
        reply = fakes.reply_to_advice(self.senior.telegram_id, entry['thread_id'], 'Offline answer')
        self.assertEqual(reply['recipient_id'], self.junior.telegram_id)
        with self.assertRaises(PermissionError):
            fakes.reply_to_advice(self.outsider.telegram_id, entry['thread_id'], 'Intruder')
        fakes.close_advice_thread(self.junior.telegram_id, entry['thread_id'])
        with self.assertRaises(ValueError):
            fakes.reply_to_advice(self.senior.telegram_id, entry['thread_id'], 'Closed')


if __name__ == '__main__':
    unittest.main()
