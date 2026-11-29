from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageText
from aiogram.types import Chat, LabeledPrice, Message, SuccessfulPayment, Update, User

from app.handlers import purchase
from app.middlewares.rate_limit import RateLimitMiddleware
from app.middlewares.user_ban import UserBanMiddleware
from app.states.purchase import PurchaseStates


class StarsCheckoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_invoice_is_committed_even_if_the_menu_cannot_be_edited(self) -> None:
        session = SimpleNamespace(commit=AsyncMock())
        state = SimpleNamespace(clear=AsyncMock())
        message = MagicMock(spec=Message)
        message.edit_text = AsyncMock(
            side_effect=TelegramBadRequest(
                method=EditMessageText(text="updated"), message="message can't be edited"
            )
        )

        async def send_invoice(**kwargs) -> None:
            session.commit.assert_awaited_once()
            self.assertEqual(kwargs["currency"], "XTR")
            self.assertEqual(kwargs["payload"], "test-invoice")

        callback = SimpleNamespace(
            from_user=SimpleNamespace(id=123),
            message=message,
            bot=SimpleNamespace(send_invoice=AsyncMock(side_effect=send_invoice)),
            answer=AsyncMock(),
        )
        request = SimpleNamespace(id=1, invoice_payload="test-invoice", metadata_json={})
        plan = SimpleNamespace(name="VIP", description="", duration_days=30, price=10, currency="USD")
        with (
            patch.object(purchase, "get_or_create_user", AsyncMock(return_value=SimpleNamespace(preferred_language="es"))),
            patch.object(purchase.PaymentService, "create_stars_invoice", AsyncMock(
                return_value=(request, None, [LabeledPrice(label=plan.name, amount=100)])
            )),
        ):
            await purchase._send_stars_invoice(
                callback=callback, state=state, session=session, settings=SimpleNamespace(mini_app_client_url=None),
                plan=plan, method=object(),
            )

        callback.bot.send_invoice.assert_awaited_once()
        callback.answer.assert_awaited_once_with()
        state.clear.assert_awaited_once()

    async def test_confirmation_reaches_stars_handler_during_manual_checkout_and_rate_limit(self) -> None:
        bot = Bot("123456:local-test")
        self.addAsyncCleanup(bot.session.close)
        dispatcher = Dispatcher()
        dispatcher.message.middleware(RateLimitMiddleware(window_seconds=10, max_events=0))
        dispatcher.message.middleware(UserBanMiddleware())
        dispatcher.include_routers(purchase.stars_router, purchase.router)
        self.addCleanup(setattr, purchase.stars_router, "_parent_router", None)
        self.addCleanup(setattr, purchase.router, "_parent_router", None)
        actor = User(id=123, is_bot=False, first_name="Customer")
        await dispatcher.fsm.get_context(bot=bot, chat_id=actor.id, user_id=actor.id).set_state(
            PurchaseStates.waiting_for_proof
        )
        payment = SuccessfulPayment(
            currency="XTR", total_amount=100, invoice_payload="test-invoice",
            telegram_payment_charge_id="telegram-test-charge", provider_payment_charge_id="test-charge",
        )
        update = Update(
            update_id=1,
            message=Message(
                message_id=1, date=datetime.now(timezone.utc), chat=Chat(id=actor.id, type="private"),
                from_user=actor, successful_payment=payment,
            ),
        )
        request = SimpleNamespace(user=SimpleNamespace(telegram_id=actor.id), membership=None)
        service = SimpleNamespace(
            process_successful_stars_payment=AsyncMock(return_value=request),
            fulfill_approved_payment=AsyncMock(return_value=(object(), [])),
        )
        session = SimpleNamespace(commit=AsyncMock())
        settings = SimpleNamespace()

        async def send_access(**kwargs) -> None:
            session.commit.assert_awaited_once()

        with (
            patch.object(purchase, "PaymentService", return_value=service),
            patch.object(purchase, "send_access_links", AsyncMock(side_effect=send_access)) as notify,
        ):
            await dispatcher.feed_update(bot, update, session=session, settings=settings)
            request.membership = object()
            await dispatcher.feed_update(bot, update, session=session, settings=settings)

        self.assertEqual(service.process_successful_stars_payment.await_count, 2)
        processed = service.process_successful_stars_payment.await_args.kwargs
        self.assertEqual(processed["successful_payment"].model_dump(), payment.model_dump())
        self.assertEqual(processed["payer_telegram_id"], actor.id)
        service.fulfill_approved_payment.assert_awaited_once()
        notify.assert_awaited_once()
