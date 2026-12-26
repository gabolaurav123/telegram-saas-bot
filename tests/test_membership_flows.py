import asyncio
import os
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import SendMessage
from aiogram.types import Message, User as TelegramUser
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config.settings import Settings
from app.database.base import Base
from app.handlers import purchase, support
from app.models.channel import Channel
from app.models.enums import MembershipStatus, PaymentProvider, PaymentRequestStatus, UserStatus
from app.models.generated_invite_link import GeneratedInviteLink
from app.models.membership import Membership
from app.models.payment_method import PaymentMethod
from app.models.payment_request import PaymentRequest
from app.models.plan import Plan
from app.models.user import User
from app.services.memberships import get_active_memberships
from app.services.notifications import send_membership_expired, send_membership_reminder
from app.services.payment_service import PaymentService
from app.services.payments import get_payment_request_for_update
from app.services.renewals import check_offer, monthly_vip, plans_for_user
from app.services.support import forward_user_message_to_admins
from app.utils.time import utc_now

DATABASE = os.environ.get("MINIAPP_TEST_DATABASE")


class OfferTests(unittest.TestCase):
    def test_regular_name_does_not_match_other_promotions_or_inactive_monthly(self):
        regular = Plan(name="1 MES VIP 💎", slug="1-mes-vip", is_active=True)
        alternatives = [
            Plan(name="PROMOCIÓN 1 MES VIP", slug="promo", is_active=True),
            Plan(name="1 MES VIP", slug="black-friday-vip", is_active=True),
            Plan(name="1 MES VIP", slug="1-mes-vip-2", is_active=False),
        ]
        self.assertIsNone(monthly_vip(alternatives))
        self.assertIs(monthly_vip([*alternatives, regular]), regular)


@unittest.skipUnless(DATABASE, "Requires isolated MINIAPP_TEST_DATABASE")
class MembershipFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.schema = "flows_" + uuid4().hex
        self.engine = create_async_engine(DATABASE, connect_args={"server_settings": {"search_path": self.schema}})
        async with self.engine.begin() as db:
            await db.execute(text("CREATE SCHEMA " + self.schema))
            await db.run_sync(Base.metadata.create_all)
        self.addAsyncCleanup(self.cleanup_db)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False, autoflush=False)
        self.settings = Settings(BOT_TOKEN="123:test-only", OWNER_ID=101, DATABASE_URL=DATABASE,
                                 TELEGRAM_STARS_ENABLED=True)
        self.bot = AsyncMock()
        self.bot.send_message.return_value = SimpleNamespace(message_id=70)
        self.bot.copy_message.return_value = SimpleNamespace(message_id=71)
        self.bot.create_chat_invite_link.side_effect = lambda **kw: SimpleNamespace(invite_link="https://t.me/+" + uuid4().hex)
        async with self.factory.begin() as session:
            self.owner = User(telegram_id=101, first_name="Admin")
            self.buyer = User(telegram_id=104, first_name="Customer")
            chat = Channel(telegram_chat_id=-1001, title="Test club")
            self.transfer = PaymentMethod(name="Bank", instructions="Test", provider=PaymentProvider.BANK_TRANSFER)
            self.stars = PaymentMethod(name="Stars", instructions="Test", provider=PaymentProvider.TELEGRAM_STARS)
            self.regular = Plan(name="1 MES VIP", slug="1-mes-vip", price=220, currency="MXN", duration_days=30,
                                channels=[chat], payment_methods=[self.transfer, self.stars])
            self.offer = Plan(name="BLACK FRIDAY VIP ❤️", slug="black-friday-vip", is_active=False,
                              price=110, currency="MXN", duration_days=30, channels=[chat],
                              payment_methods=[self.transfer, self.stars])
            session.add_all([self.owner, self.buyer, self.regular, self.offer])

    async def cleanup_db(self):
        async with self.engine.begin() as db:
            await db.execute(text("DROP SCHEMA " + self.schema + " CASCADE"))
        await self.engine.dispose()

    async def offer_membership(self):
        async with self.factory.begin() as session:
            member = Membership(plan_id=self.offer.id, user_id=self.buyer.id, starts_at=utc_now()-timedelta(days=28),
                                expires_at=utc_now()+timedelta(days=2), status=MembershipStatus.ACTIVE)
            session.add(member)
        return member

    def callback(self, data, actor=101, message_id=71):
        message = MagicMock(spec=Message)
        message.edit_reply_markup, message.edit_text = AsyncMock(), AsyncMock()
        message.chat, message.message_id = SimpleNamespace(id=actor), message_id
        return SimpleNamespace(
            from_user=TelegramUser(id=actor, first_name="Test", is_bot=False), data=data,
            answer=AsyncMock(), bot=self.bot, message=message,
        )

    async def test_notifications_and_old_renewal_buttons_use_regular_payment_methods(self):
        member = await self.offer_membership()
        member.user, member.plan = self.buyer, self.offer
        kwargs = dict(bot=self.bot, membership=member, settings=self.settings, regular=self.regular)
        await send_membership_reminder(**kwargs, days_before=3)
        await send_membership_reminder(**kwargs, days_before=1)
        await send_membership_expired(**kwargs)
        for call in self.bot.send_message.await_args_list:
            self.assertIn("una sola vez", call.args[1])
            self.assertIn("220.00 MXN", call.args[1])
            self.assertNotIn("110.00", call.args[1])
            self.assertIn("1 MES VIP", call.kwargs["reply_markup"].inline_keyboard[0][0].text)
        async with self.factory.begin() as session:
            callback = self.callback(f"renew:membership:{member.id}", actor=104)
            await purchase.cb_renew_membership(callback, session, self.settings)
            fresh = callback.message.edit_text.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
            self.assertEqual(fresh, f"renewmethod:{member.id}:{self.regular.id}:{self.transfer.id}")
            old = self.callback(f"renewmethod:{member.id}:{self.offer.id}:{self.stars.id}", actor=104)
            state = AsyncMock()
            await purchase.cb_select_renewal_payment_method(old, state, session, self.settings)
            self.assertIn("220.00 MXN", old.message.edit_text.await_args.args[0])
            self.bot.send_invoice.assert_not_called()
            state.update_data.assert_not_called()
            await purchase.cb_select_renewal_payment_method(self.callback(fresh, 104), state, session, self.settings)
            self.assertEqual(state.update_data.await_args.kwargs, dict(
                plan_id=self.regular.id, payment_method_id=self.transfer.id,
                request_kind="renewal", renewal_membership_id=member.id,
            ))

    async def test_scheduler_uses_normal_price_once_and_preserves_a_renewed_channel(self):
        with patch("app.config.settings.get_settings", return_value=self.settings):
            from app.scheduler import jobs
        member = await self.offer_membership()
        with (
            patch.object(jobs, "async_session_factory", self.factory),
            patch("lina_studio.invite_expiry.expire_deliveries", AsyncMock()),
            patch("lina_studio.invite_expiry.web_channels_for_user", AsyncMock(return_value=set())),
        ):
            for _ in range(2):
                await jobs.send_expiration_reminders(self.bot, self.settings, 3)
            self.bot.send_message.assert_awaited_once()
            self.assertIn("220.00 MXN", self.bot.send_message.await_args.args[1])
            async with self.factory.begin() as session:
                (await session.get(Membership, member.id)).expires_at = utc_now() - timedelta(minutes=5)
                session.add(Membership(plan_id=self.regular.id, user_id=self.buyer.id, starts_at=utc_now(),
                                       expires_at=utc_now()+timedelta(days=30)))
            await jobs.expire_memberships(self.bot, self.settings)
            self.bot.ban_chat_member.assert_not_called()
            self.bot.send_message.assert_awaited_once()
            async with self.factory() as session:
                self.assertEqual((await session.get(Membership, member.id)).status, MembershipStatus.EXPIRED)
                self.assertEqual(len(await get_active_memberships(session, self.buyer.id)), 1)

    async def test_early_approval_moves_remaining_days_and_never_reopens_offer(self):
        member = await self.offer_membership()
        async with self.factory.begin() as session:
            request = PaymentRequest(
                user_id=self.buyer.id, plan_id=self.regular.id, payment_method_id=self.transfer.id,
                status=PaymentRequestStatus.PENDING, amount=220, currency="MXN",
                metadata_json={"request_kind": "renewal", "renewal_membership_id": member.id},
            )
            session.add(request)
        async with self.factory.begin() as session:
            request = await get_payment_request_for_update(session, request.id)
            renewed, links = await PaymentService(session).approve_manual_payment(
                bot=self.bot, settings=self.settings, request=request, admin_user=self.owner,
            )
            self.assertEqual(len(links), 1)
            self.assertEqual(renewed.expires_at, member.expires_at + timedelta(days=30))
            self.assertEqual(renewed.plan_id, self.regular.id)
        async with self.factory.begin() as session:
            old = await session.get(Membership, member.id)
            self.assertEqual(old.status, MembershipStatus.CANCELLED)
            offer = await session.get(Plan, self.offer.id)
            offer.is_active = True
            await session.flush()
            self.assertEqual([p.id for p in await plans_for_user(session, self.buyer.id)], [self.regular.id])
            with self.assertRaisesRegex(ValueError, "una sola vez"):
                await check_offer(session, self.buyer.id, offer)
            with self.assertRaisesRegex(ValueError, "una sola vez"):
                await check_offer(session, self.owner.id, offer, {"request_kind": "renewal"}, reviewing_proof=True)

    async def test_stars_authorizes_one_first_offer_and_refuses_old_or_duplicate_invoices(self):
        async with self.factory.begin() as session:
            offer = await session.get(Plan, self.offer.id)
            offer.is_active = True
            offer.metadata_json = {"price_usd": "5.50"}
            user = await session.get(User, self.buyer.id)
            service = PaymentService(session)
            args = dict(settings=self.settings, user=user, plan=offer, payment_method=self.stars)
            with self.assertRaisesRegex(ValueError, "una sola vez"):
                await service.create_stars_invoice(**args, metadata_json={"request_kind": "renewal"})
            first, _, prices = await service.create_stars_invoice(**args)
            second, _, _ = await service.create_stars_invoice(**args)
            await session.flush()
            pay = dict(payer_telegram_id=104, currency="XTR", total_amount=prices[0].amount)
            offer.is_active = False
            await session.flush()
            self.assertFalse(await service.approve_pre_checkout(**pay, payload=first.invoice_payload))
            offer.is_active = True
            await session.flush()
            self.assertTrue(await service.approve_pre_checkout(**pay, payload=first.invoice_payload))
            self.assertFalse(await service.approve_pre_checkout(**pay, payload=second.invoice_payload))

    async def forward(self):
        photo = SimpleNamespace(chat=SimpleNamespace(id=104), message_id=88, text=None, caption="Mi comprobante",
                                content_type="photo", photo=[SimpleNamespace(file_id="photo")])
        async with self.factory.begin() as session:
            await forward_user_message_to_admins(
                session=session, bot=self.bot, settings=self.settings, message=photo, user=self.buyer,
            )
        self.bot.send_message.reset_mock()
        return self.bot.copy_message.await_args.kwargs["reply_markup"].inline_keyboard[1][0].callback_data

    async def tap(self, data, actor=101, message_id=71):
        cb = self.callback(data, actor=actor, message_id=message_id)
        async with self.factory() as session:
            await support.cb_support_access(cb, session, self.settings)
        return cb

    async def test_grant_is_bound_to_sender_and_once_even_on_concurrent_staff_taps(self):
        button = await self.forward()
        forbidden = await self.tap(button, actor=104)
        self.assertIn("permiso", forbidden.answer.await_args.args[0])
        for wrong in [await self.tap(button, message_id=800), await self.tap(f"support:access:{self.owner.id}")]:
            self.assertTrue(wrong.answer.await_args.kwargs["show_alert"])
        opened = await self.tap(button)
        keys = opened.message.edit_reply_markup.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertIn("Activar 1 MES VIP", keys[0][0].text)
        self.bot.send_message.assert_not_called()
        confirm = keys[0][0].callback_data
        results = await asyncio.gather(self.tap(confirm), self.tap(confirm, message_id=70))
        self.assertTrue(any("Ya se envió" in cb.answer.await_args.args[0] for cb in results))
        self.bot.send_message.assert_awaited_once()
        self.assertEqual(self.bot.send_message.await_args.args[0], 104)
        self.bot.create_chat_invite_link.assert_awaited_once()
        self.assertEqual(self.bot.create_chat_invite_link.await_args.kwargs["member_limit"], 1)
        async with self.factory() as session:
            active = await get_active_memberships(session, self.buyer.id)
            self.assertEqual(len(active), 1)
            self.assertIsNone(active[0].payment_request_id)
            self.assertEqual(active[0].expires_at - active[0].starts_at, timedelta(days=30))
            self.assertEqual(await session.scalar(select(func.count(PaymentRequest.id))), 0)

    async def test_existing_offer_is_resent_without_extra_time_or_duplicate_invite(self):
        member = await self.offer_membership()
        async with self.factory.begin() as session:
            session.add(GeneratedInviteLink(
                plan_id=self.offer.id, membership_id=member.id, telegram_chat_id=-1001, chat_title="Test club",
                invite_link="https://t.me/+existing", expire_at=utc_now()+timedelta(hours=3),
            ))
        opened = await self.tap(await self.forward())
        keys = opened.message.edit_reply_markup.await_args.kwargs["reply_markup"].inline_keyboard
        self.assertIn("Reenviar", keys[0][0].text)
        self.assertIn("Renovar 1 MES VIP", keys[1][0].text)
        await self.tap(keys[0][0].callback_data)
        self.bot.create_chat_invite_link.assert_not_called()
        url = self.bot.send_message.await_args.kwargs["reply_markup"].inline_keyboard[0][0].url
        self.assertEqual(url, "https://t.me/+existing")
        async with self.factory() as session:
            active = await get_active_memberships(session, self.buyer.id)
            self.assertEqual([(m.id, m.expires_at) for m in active], [(member.id, member.expires_at)])

    async def test_already_submitted_transfer_cannot_receive_a_second_grant(self):
        button = await self.forward()
        opened = await self.tap(button)
        confirm = opened.message.edit_reply_markup.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
        async with self.factory.begin() as session:
            session.add(PaymentRequest(
                user_id=self.buyer.id, plan_id=self.regular.id, payment_method_id=self.transfer.id,
                status=PaymentRequestStatus.PENDING, amount=220, currency="MXN",
            ))
        self.assertIn("Cambió", (await self.tap(confirm)).answer.await_args.args[0])
        self.assertIn("Pagos", (await self.tap(button)).answer.await_args.args[0])
        self.bot.send_message.assert_not_called()
        self.bot.create_chat_invite_link.assert_not_called()

    async def test_support_renewal_of_offer_always_adds_a_regular_month(self):
        member = await self.offer_membership()
        button = await self.forward()
        opened = await self.tap(button)
        keys = opened.message.edit_reply_markup.await_args.kwargs["reply_markup"].inline_keyboard
        await self.tap(keys[1][0].callback_data)
        self.assertIn("1 MES VIP", self.bot.send_message.await_args.args[1])
        async with self.factory() as session:
            active = await get_active_memberships(session, self.buyer.id)
            self.assertEqual(len(active), 1)
            self.assertEqual(active[0].plan_id, self.regular.id)
            self.assertEqual(active[0].expires_at, member.expires_at + timedelta(days=30))
            self.assertIsNone(active[0].payment_request_id)

    async def test_failed_delivery_rolls_back_and_banned_user_cannot_be_granted(self):
        button = await self.forward()
        opened = await self.tap(button)
        confirm = opened.message.edit_reply_markup.await_args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
        self.bot.send_message.side_effect = TelegramForbiddenError(method=SendMessage(chat_id=104, text="test"), message="blocked")
        failed = await self.tap(confirm)
        self.assertIn("No pude enviar", failed.answer.await_args.args[0])
        self.bot.revoke_chat_invite_link.assert_awaited_once()
        async with self.factory.begin() as session:
            self.assertEqual(await get_active_memberships(session, self.buyer.id), [])
            self.assertEqual(await session.scalar(select(func.count(GeneratedInviteLink.id))), 0)
            (await session.get(User, self.buyer.id)).status = UserStatus.BANNED
        blocked = await self.tap(confirm)
        self.assertIn("bloqueada", blocked.answer.await_args.args[0])
        self.bot.send_message.assert_awaited_once()
