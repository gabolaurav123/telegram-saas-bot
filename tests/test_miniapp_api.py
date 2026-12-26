import asyncio
import hashlib
import hmac
import json
import os
import time
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlencode
from uuid import uuid4

from aiohttp.test_utils import TestClient, TestServer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config.settings import Settings
from app.database.base import Base
from app.models.admin import Admin
from app.models.channel import Channel
from app.models.enums import MembershipStatus, PaymentProvider, PaymentRequestStatus, Role
from app.models.generated_invite_link import GeneratedInviteLink
from app.models.membership import Membership
from app.models.messaging import InboxMessage
from app.models.payment_method import PaymentMethod
from app.models.payment_request import PaymentRequest
from app.models.plan import Plan
from app.models.support import SupportThread
from app.models.user import User
from app.services.notifications import admin_chat_ids
from app.utils.time import utc_now
from app.web.server import _plan_payload, create_web_application


TOKEN = "123:miniapp-test"
TEST_DATABASE = os.environ.get("MINIAPP_TEST_DATABASE")


def telegram_headers(telegram_id):
    data = {"user": json.dumps({"id": telegram_id}), "auth_date": str(int(time.time()))}
    secret = hmac.digest(b"WebAppData", TOKEN.encode(), "sha256")
    body = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    data["hash"] = hmac.new(secret, body.encode(), hashlib.sha256).hexdigest()
    return {"X-Telegram-Init-Data": urlencode(data)}


class CatalogTests(unittest.TestCase):
    def test_unusable_stars_are_not_offered(self):
        settings = Settings(BOT_TOKEN=TOKEN, OWNER_ID=1, DATABASE_URL="postgresql://local/test",
                            TELEGRAM_STARS_ENABLED=False)
        stars = PaymentMethod(id=4, name="Stars", provider=PaymentProvider.TELEGRAM_STARS, is_active=True)
        plan = Plan(name="Club", price=15, currency="USD", is_active=True, payment_methods=[stars])
        payload = _plan_payload(plan, settings)
        self.assertEqual(payload["methods"], [])
        self.assertIsNone(payload["stars"])
        self.assertFalse(payload["canBuy"])
        settings.telegram_stars_enabled = True
        payload = _plan_payload(plan, settings)
        self.assertTrue(payload["canBuy"])
        self.assertGreater(payload["stars"]["amount"], 0)


@unittest.skipUnless(TEST_DATABASE, "Set MINIAPP_TEST_DATABASE to run isolated PostgreSQL/API checks.")
class MiniAppAPITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # A fresh schema isolates every test. Only the random schema allocated here is removed.
        self.schema = "miniapp_" + uuid4().hex
        self.engine = create_async_engine(TEST_DATABASE, connect_args={"server_settings": {"search_path": self.schema}})
        async with self.engine.begin() as db:
            await db.execute(text("CREATE SCHEMA " + self.schema))
            await db.run_sync(Base.metadata.create_all)
        self.addAsyncCleanup(self.remove_schema)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        settings = Settings(BOT_TOKEN=TOKEN, OWNER_ID=101, DATABASE_URL=TEST_DATABASE)
        self.bot = AsyncMock()
        self.bot.send_message.return_value = SimpleNamespace(message_id=19)
        app = create_web_application(bot=self.bot, settings=settings, session_factory=self.factory, bot_username="example_bot")
        self.http = TestClient(TestServer(app))
        await self.http.start_server()
        self.addAsyncCleanup(self.http.close)
        async with self.factory.begin() as session:
            users = [User(id=i, telegram_id=100+i, first_name=f"Demo {i}") for i in range(1, 7)]
            session.add_all(users)
            await session.flush()
            session.add_all([Admin(user_id=2, telegram_id=102, role=Role.SUPPORT),
                             Admin(user_id=3, telegram_id=103, role=Role.READ_ONLY),
                             Admin(user_id=6, telegram_id=106, role=Role.PAYMENTS)])
            method = PaymentMethod(id=1, name="Transfer", instructions="demo", provider=PaymentProvider.BANK_TRANSFER)
            plan = Plan(id=1, name="Club", slug="club", currency="USD", price=10, duration_days=30,
                        payment_methods=[method])
            session.add(plan)
            await session.flush()
            now = utc_now()
            for i, user_id in ((1, 4), (2, 5)):
                session.add(PaymentRequest(id=i, user_id=user_id, plan_id=1, payment_method_id=1,
                                           status=PaymentRequestStatus.PENDING, amount=10, currency="USD"))
                session.add(Membership(id=i, user_id=user_id, plan_id=1, status=MembershipStatus.ACTIVE,
                                       starts_at=now, expires_at=now+timedelta(days=10)))
            await session.flush()
            for i, membership, used, expires in [(1,1,False,3), (2,2,False,4), (3,1,True,2), (4,1,False,-1)]:
                session.add(GeneratedInviteLink(membership_id=membership, plan_id=1, telegram_chat_id=-1001,
                                                chat_title="Club", invite_link=f"https://t.me/+test{i}",
                                                is_used=used, expire_at=now+timedelta(hours=expires)))
            session.add(SupportThread(id=1, user_id=4, unread_admin_count=1))
            await session.flush()
            session.add(InboxMessage(support_thread_id=1, user_id=4, direction="USER_TO_ADMIN",
                                     telegram_chat_id=104, content_type="text", text="Question"))

    async def remove_schema(self):
        async with self.engine.begin() as db:
            await db.execute(text("DROP SCHEMA " + self.schema + " CASCADE"))
        await self.engine.dispose()

    async def api(self, method, path, actor=None, **kwargs):
        response = await self.http.request(method, "/api/" + path, headers=telegram_headers(actor) if actor else {},
                                           **kwargs)
        return response.status, await response.json()

    async def test_permissions_filter_payloads_and_actions(self):
        async with self.factory.begin() as session:
            for i in range(20,28):
                session.add(PaymentRequest(id=i, user_id=4, plan_id=1, payment_method_id=1,
                                           status=PaymentRequestStatus.APPROVED, amount=10, currency="USD"))
            session.add(Membership(id=13, user_id=4, plan_id=1, status=MembershipStatus.ACTIVE,
                                   starts_at=utc_now(), expires_at=utc_now()+timedelta(days=1)))
            settings = SimpleNamespace(owner_ids=[101], admin_notification_chat_id=-99)
            self.assertEqual(set(await admin_chat_ids(session, settings, permission="review_payments")), {-99,101,106})
            self.assertEqual(set(await admin_chat_ids(session, settings, permission="support")), {-99,101,102})
            self.assertEqual(set(await admin_chat_ids(session, settings)), {-99,101,102,103,106})
        status, admin = await self.api("GET", "admin/dashboard", 102)
        self.assertEqual(status, 200)
        self.assertEqual((admin["stats"], admin["pending"], admin["plans"], admin["settings"], admin["supportOpen"]),
                         ({}, [], [], {}, 1))
        _, observer = await self.api("GET", "admin/dashboard", 103)
        self.assertEqual(observer["stats"]["total_users"], 6)
        self.assertEqual(observer["stats"]["conversion_rate"], 16.67)
        self.assertEqual(observer["stats"]["active_users"], 2)
        self.assertEqual(observer["stats"]["active_memberships"], 3)
        self.assertEqual(observer["pending"], [])
        for actor, path in [(103, "admin/inbox"), (102, "admin/payments"), (104, "admin/dashboard")]:
            self.assertEqual((await self.api("GET", path, actor))[0], 403)
        _, queue = await self.api("GET", "admin/payments?q=%231", 106)
        self.assertEqual([row["id"] for row in queue["items"]], [1])
        self.assertFalse(self.bot.send_message.called)

    async def test_client_sees_only_own_live_links_and_payments(self):
        status, data = await self.api("GET", "client/dashboard", 104)
        self.assertEqual(status, 200)
        self.assertFalse(data["adminAvailable"])
        self.assertEqual([item["id"] for item in data["payments"]], [1])
        self.assertEqual([item["url"] for item in data["memberships"][0]["links"]], ["https://t.me/+test1"])
        self.assertTrue(data["memberships"][0]["canRenew"])
        self.assertEqual((await self.api("POST", "client/memberships/2/renew", 104))[0], 400)
        for _ in range(2):
            self.assertEqual((await self.api("PATCH", "admin/plans/1/active", 101, json={"active":False}))[0], 200)
        _, refreshed = await self.api("GET", "client/dashboard", 104)
        self.assertEqual(refreshed["plans"], [])
        self.assertFalse(refreshed["memberships"][0]["canRenew"])
        self.assertEqual(len(refreshed["memberships"][0]["links"]), 1)
        self.assertEqual((await self.api("POST", "client/plans/1/buy", 104))[0], 400)
        self.assertFalse(self.bot.send_message.called)

    async def test_inactive_offer_renews_only_at_regular_price_in_mini_app(self):
        async with self.factory.begin() as session:
            offer = await session.get(Plan, 1)
            offer.name, offer.slug, offer.is_active = "BLACK FRIDAY VIP ❤️", "black-friday-vip", False
            offer.channels.append(Channel(telegram_chat_id=-1001, title="Club"))
            session.add(Plan(id=2, slug="1-mes-vip", name="1 MES VIP", price=220, currency="MXN",
                             duration_days=30, channels=list(offer.channels), payment_methods=list(offer.payment_methods)))
        _, data = await self.api("GET", "client/dashboard", 104)
        member = data["memberships"][0]
        self.assertTrue(member["oneTime"] and member["canRenew"])
        self.assertEqual(member["renewalPlan"]["id"], 2)
        self.assertEqual(member["renewalPlan"]["price"], "220.00")
        self.assertEqual((await self.api("POST", "client/memberships/1/renew", 104))[0], 200)
        send = self.bot.send_message.await_args
        self.assertIn("220.00 MXN", send.args[1])
        self.assertEqual(send.kwargs["reply_markup"].inline_keyboard[0][0].callback_data, "renewmethod:1:2:1")
        async with self.factory.begin() as session:
            (await session.get(Plan, 1)).is_active = True
            (await session.get(Plan, 2)).is_active = False
        _, data = await self.api("GET", "client/dashboard", 104)
        self.assertFalse(data["memberships"][0]["canRenew"])
        self.assertEqual(data["plans"], [])
        self.assertEqual((await self.api("POST", "client/plans/1/buy", 104))[0], 400)
        self.assertEqual((await self.api("POST", "client/memberships/1/renew", 104))[0], 400)
        self.bot.send_message.assert_awaited_once()

    async def test_reply_replays_once_and_resolution_detects_updates(self):
        path = "admin/inbox/1"
        _, detail = await self.api("GET", path, 102)
        self.assertEqual(detail["messages"][0]["text"], "Question")
        self.assertFalse(self.bot.send_message.called)
        key = str(uuid4())
        revision = detail["thread"]["lastMessageId"]
        payload = {"message":"Te ayudamos <hoy>", "lastMessageId":revision, "requestId":key}
        results = await asyncio.gather(*(self.api("POST", path+"/reply", 102, json=payload) for _ in range(2)))
        self.assertTrue(all(status==200 and response["delivery"] in ("PENDING","SENT") for status,response in results))
        _, replay = await self.api("POST", path+"/reply", 102, json=payload)
        self.assertEqual(replay["delivery"], "SENT")
        self.bot.send_message.assert_awaited_once()
        self.assertIsNone(self.bot.send_message.await_args.kwargs["parse_mode"])
        self.assertEqual((await self.api("POST", path+"/resolve", 102, json={"lastMessageId":revision}))[0], 409)
        _, detail = await self.api("GET", path, 102)
        self.assertEqual(detail["messages"][-1]["delivery"], "SENT")
        latest = detail["thread"]["lastMessageId"]
        self.assertEqual((await self.api("POST", path+"/resolve", 102, json={"lastMessageId":latest}))[0], 200)
        _, inbox = await self.api("GET", "admin/inbox", 102)
        self.assertEqual(inbox["total"], 0)
