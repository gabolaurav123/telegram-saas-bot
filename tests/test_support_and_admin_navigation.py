from __future__ import annotations

from datetime import datetime, timezone
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from aiogram.types import Chat, Message, User

from app.filters.support_reply import SupportReplyTargetFilter
from app.handlers import support as support_handlers
from app.keyboards.admin import admin_menu_keyboard
from app.middlewares.user_ban import UserBanMiddleware
from app.models.enums import DeliveryStatus, Role, UserStatus
from app.services import support as support_service
from app.services.telegram_ui import sync_chat_menu


class AdminNavigationTests(unittest.TestCase):
    def test_read_only_chat_panel_has_a_working_mini_app_and_stats(self) -> None:
        markup = admin_menu_keyboard(Role.READ_ONLY, "https://club.example/admin")
        buttons = [button for row in markup.inline_keyboard for button in row]
        self.assertEqual([b.web_app.url for b in buttons if b.web_app], ["https://club.example/admin"])
        self.assertEqual([b.callback_data for b in buttons if b.callback_data], ["adm:stats"])

    def test_owner_settings_exposes_access_links_directly(self) -> None:
        keyboard = admin_menu_keyboard(Role.OWNER, "https://example.com/admin", "es")
        callbacks = {
            button.callback_data
            for row in keyboard.inline_keyboard
            for button in row
            if button.callback_data
        }

        self.assertIn("adm:links", callbacks)

    def test_moderator_does_not_receive_access_link_controls(self) -> None:
        keyboard = admin_menu_keyboard(Role.MODERATOR, None, "es")
        callbacks = {
            button.callback_data
            for row in keyboard.inline_keyboard
            for button in row
            if button.callback_data
        }

        self.assertNotIn("adm:links", callbacks)


class ChatMenuTests(unittest.IsolatedAsyncioTestCase):
    async def test_support_gets_staff_app_and_only_its_commands(self) -> None:
        bot = AsyncMock()
        settings = SimpleNamespace(owner_ids=[], mini_app_admin_url="https://club.example/admin")
        await sync_chat_menu(bot, settings, 123, Role.SUPPORT)
        menu = bot.set_chat_menu_button.await_args.kwargs["menu_button"]
        self.assertEqual(menu.web_app.url, settings.mini_app_admin_url)
        commands = {entry.command for entry in bot.set_my_commands.await_args.args[0]}
        self.assertIn("inbox", commands)
        self.assertNotIn("exportclients", commands)
        self.assertNotIn("stats", commands)

    async def test_revocation_restores_subscriber_defaults(self) -> None:
        bot = AsyncMock()
        settings = SimpleNamespace(owner_ids=[], mini_app_admin_url="https://club.example/admin")
        await sync_chat_menu(bot, settings, 123, None)
        args = bot.set_chat_menu_button.await_args.kwargs
        self.assertEqual(args["chat_id"], 123)
        self.assertEqual(args["menu_button"].type, "default")
        self.assertEqual(bot.delete_my_commands.await_args.kwargs["scope"].chat_id, 123)


class SupportReplyFilterTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_mapped_bot_replies_match(self) -> None:
        session = SimpleNamespace(scalar=AsyncMock(return_value=42))
        message = SimpleNamespace(
            chat=SimpleNamespace(id=100),
            reply_to_message=SimpleNamespace(message_id=200),
        )

        matched = await SupportReplyTargetFilter()(message, session)

        self.assertTrue(matched)
        session.scalar.assert_awaited_once()

    async def test_normal_message_does_not_query_mappings(self) -> None:
        session = SimpleNamespace(scalar=AsyncMock())
        message = SimpleNamespace(chat=SimpleNamespace(id=100), reply_to_message=None)

        matched = await SupportReplyTargetFilter()(message, session)

        self.assertFalse(matched)
        session.scalar.assert_not_awaited()


class SupportModerationTests(unittest.IsolatedAsyncioTestCase):
    async def test_photo_notification_includes_ban_for_its_sender(self) -> None:
        thread = SimpleNamespace(id=12, unread_admin_count=0)
        session = SimpleNamespace(scalar=AsyncMock(return_value=thread), add=MagicMock(), flush=AsyncMock())
        user = SimpleNamespace(id=45, telegram_id=1234, display_name="Customer")
        message = SimpleNamespace(
            chat=SimpleNamespace(id=user.telegram_id), message_id=29, text=None, caption=None,
            content_type="photo", photo=[SimpleNamespace(file_id="test-photo")],
        )
        bot = SimpleNamespace(
            send_message=AsyncMock(return_value=SimpleNamespace(message_id=100)),
            copy_message=AsyncMock(return_value=SimpleNamespace(message_id=101)),
        )
        with (
            patch.object(support_service, "admin_chat_ids", AsyncMock(return_value=[1])),
            patch.object(support_service, "log_event", AsyncMock()),
        ):
            count = await support_service.forward_user_message_to_admins(
                bot=bot, session=session, settings=SimpleNamespace(), user=user, message=message
            )

        self.assertEqual(count, 1)
        button = bot.copy_message.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
        self.assertEqual(button.text, "Banear")
        self.assertEqual(button.callback_data, "support:ban:45")
        access = bot.copy_message.await_args.kwargs["reply_markup"].inline_keyboard[1][0]
        self.assertEqual(access.text, "Enviar link de acceso")
        self.assertEqual(access.callback_data, "support:access:45")

    async def test_banned_sender_cannot_reach_support_handler(self) -> None:
        actor = User(id=1234, is_bot=False, first_name="Customer")
        message = Message(
            message_id=1, date=datetime.now(timezone.utc), chat=Chat(id=actor.id, type="private"),
            from_user=actor, text="Hola",
        )
        session = SimpleNamespace(scalar=AsyncMock(return_value=UserStatus.BANNED))
        handler = AsyncMock()
        await UserBanMiddleware()(handler, message, {"session": session, "settings": SimpleNamespace(owner_ids=[])})
        handler.assert_not_awaited()


class SupportReplyHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_plain_reply_bypasses_stale_admin_form_and_clears_state(self) -> None:
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=1),
            text="Hola, ya revisamos tu solicitud.",
            bot=object(),
            reply=AsyncMock(),
        )
        state = SimpleNamespace(clear=AsyncMock())
        session = object()
        settings = object()
        outbound = SimpleNamespace(status=DeliveryStatus.SENT)

        with (
            patch.object(support_handlers, "get_role", AsyncMock(return_value=Role.OWNER)),
            patch.object(
                support_handlers,
                "get_or_create_user",
                AsyncMock(return_value=SimpleNamespace(id=10)),
            ),
            patch.object(
                support_handlers,
                "get_quick_reply_by_command",
                AsyncMock(),
            ) as quick_reply,
            patch.object(
                support_handlers,
                "bridge_admin_reply",
                AsyncMock(return_value=outbound),
            ) as bridge,
        ):
            await support_handlers.admin_reply_bridge(message, state, session, settings)

        quick_reply.assert_not_awaited()
        bridge.assert_awaited_once()
        state.clear.assert_awaited_once()
        message.reply.assert_awaited_once_with("Respuesta enviada al usuario.")


if __name__ == "__main__":
    unittest.main()
