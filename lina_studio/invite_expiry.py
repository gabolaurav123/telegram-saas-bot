import logging

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest

from .core import row, rows, run, scalar


logger=logging.getLogger(__name__)


async def record_late_join(db,link_id):
    if await scalar(db,"SELECT to_regclass('lina_web.telegram_invites') IS NOT NULL"):
        await run(db,"""UPDATE lina_web.telegram_invites SET closed_at=NULL,next_check=NULL
            WHERE link_id=:id AND delivered_at IS NOT NULL AND closed_at IS NOT NULL""",id=link_id)


async def web_channels_for_user(db,user_id):
    if not await scalar(db,"SELECT to_regclass('lina_web.telegram_invites') IS NOT NULL"):
        return set()
    result=await rows(db,"""SELECT DISTINCT used.telegram_chat_id FROM lina_web.telegram_invites joined
        JOIN generated_invite_links used ON used.id=joined.link_id JOIN lina_web.orders original ON original.id=joined.order_id
        JOIN lina_web.orders active ON active.account=original.account AND active.telegram_access
        WHERE used.join_confirmed AND used.used_by_user_id=:uid AND joined.delivered_at IS NOT NULL
          AND active.state='paid' AND active.expires>now()""",uid=user_id)
    return {item["telegram_chat_id"] for item in result}


async def expire_deliveries(db,bot):
    if not await scalar(db,"SELECT to_regclass('lina_web.telegram_invites') IS NOT NULL"):
        return
    due=await rows(db,"""SELECT i.link_id,o.account,g.telegram_chat_id,g.channel_id,g.invite_link,g.revoked_at,
        g.expire_at>now() AS usable,g.join_confirmed,u.id AS uid,u.telegram_id,u.status AS user_status FROM lina_web.telegram_invites i
        JOIN lina_web.orders o ON o.id=i.order_id JOIN generated_invite_links g ON g.id=i.link_id
        LEFT JOIN users u ON u.id=g.used_by_user_id
        WHERE i.delivered_at IS NOT NULL AND i.closed_at IS NULL AND (o.state<>'paid' OR o.expires<=now())
          AND (i.next_check IS NULL OR i.next_check<=now())
        ORDER BY i.next_check NULLS FIRST,i.link_id LIMIT 25 FOR UPDATE OF i SKIP LOCKED""")
    for item in due:
        lid=item["link_id"]
        if item["join_confirmed"] and item["telegram_id"]:
            # A renewal can cover an earlier join even if the buyer never needs another invite.
            until=await scalar(db,"""SELECT max(expires) FROM (
                SELECT o.expires FROM lina_web.orders o WHERE o.telegram_access AND o.state='paid' AND o.expires>now()
                AND (o.account=:account OR EXISTS(SELECT 1 FROM lina_web.telegram_invites i JOIN generated_invite_links g ON g.id=i.link_id
                    WHERE i.order_id=o.id AND g.used_by_user_id=:uid AND g.telegram_chat_id=:chat AND g.join_confirmed))
                UNION ALL SELECT m.expires_at FROM memberships m JOIN plan_channels pc ON pc.plan_id=m.plan_id
                WHERE m.user_id=:uid AND pc.channel_id=:channel AND m.status IN ('ACTIVE','EXPIRING')
                AND m.starts_at<=now() AND m.expires_at>now()) coverage""",
                account=item["account"],uid=item["uid"],chat=item["telegram_chat_id"],channel=item["channel_id"])
            if until:
                await run(db,"UPDATE lina_web.telegram_invites SET next_check=LEAST(CAST(:until AS timestamptz),now()+interval '1 hour') WHERE link_id=:lid",until=until,lid=lid)
                continue
        try:
            if item["usable"] and not item["revoked_at"]:
                try:
                    await bot.revoke_chat_invite_link(item["telegram_chat_id"],item["invite_link"])
                except TelegramBadRequest as exc:
                    if not any(reason in exc.message.lower() for reason in ("invite_hash_expired","invite_hash_invalid","already revoked")):
                        raise
                await run(db,"UPDATE generated_invite_links SET revoked_at=now(),revoked_reason='web_access_ended' WHERE id=:lid",lid=lid)
            if item["join_confirmed"] and item["telegram_id"] and item["user_status"]=="ACTIVE":
                member=await bot.get_chat_member(item["telegram_chat_id"],item["telegram_id"])
                if member.status=="member" or (member.status=="restricted" and member.is_member):
                    await bot.unban_chat_member(item["telegram_chat_id"],item["telegram_id"],only_if_banned=False)
        except TelegramAPIError:
            logger.warning("Telegram access cleanup will retry invite %s",lid)
            await run(db,"UPDATE lina_web.telegram_invites SET next_check=now()+interval '5 minutes' WHERE link_id=:lid",lid=lid)
            continue
        await run(db,"UPDATE lina_web.telegram_invites SET closed_at=now() WHERE link_id=:lid",lid=lid)
