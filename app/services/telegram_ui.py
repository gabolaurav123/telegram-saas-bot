from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
    MenuButtonCommands,
    MenuButtonDefault,
    MenuButtonWebApp,
    WebAppInfo,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import Settings
from app.models.admin import Admin
from app.models.enums import Role
from app.services.admins import ROLE_LEVEL, permissions_for


logger = logging.getLogger(__name__)
_role_menu_lock = asyncio.Lock()

USER_COMMANDS = [
    BotCommand(command="start", description="Abrir el menú principal"),
    BotCommand(command="plans", description="Ver y comprar membresías"),
    BotCommand(command="profile", description="Consultar mi membresía"),
    BotCommand(command="support", description="Hablar con soporte"),
    BotCommand(command="language", description="Cambiar el idioma"),
    BotCommand(command="help", description="Ayuda y preguntas frecuentes"),
    BotCommand(command="id", description="Ver mi Telegram ID"),
]

async def sync_chat_menu(bot: Bot, settings: Settings, telegram_id: int, role: Role | None) -> None:
    """Apply the current role, or restore the default subscriber menu after removal."""
    scope = BotCommandScopeChat(chat_id=telegram_id)
    role = Role.OWNER if telegram_id in settings.owner_ids else role
    menu = MenuButtonDefault()
    if role is not None and settings.mini_app_admin_url:
        menu = MenuButtonWebApp(text="Panel del club", web_app=WebAppInfo(url=settings.mini_app_admin_url))
    try:
        await bot.set_chat_menu_button(chat_id=telegram_id, menu_button=menu)
    except TelegramAPIError as exc:
        logger.warning("Could not sync Telegram menu for chat %s: %s", telegram_id, exc)
    try:
        if role is None:
            await bot.delete_my_commands(scope=scope)
        else:
            await bot.set_my_commands(_commands_for(role), scope=scope)
    except TelegramAPIError as exc:
        logger.warning("Could not sync Telegram commands for chat %s: %s", telegram_id, exc)


async def refresh_staff_menu(bot: Bot, session: AsyncSession, settings: Settings, telegram_id: int) -> None:
    # Rapid role edits must leave the chat showing the latest committed role.
    async with _role_menu_lock:
        role = await session.scalar(select(Admin.role).where(Admin.telegram_id == telegram_id, Admin.is_active.is_(True)))
        await sync_chat_menu(bot, settings, telegram_id, role)


async def configure_telegram_ui(bot: Bot, session: AsyncSession, settings: Settings) -> None:
    await bot.set_my_commands(USER_COMMANDS, scope=BotCommandScopeAllPrivateChats())
    if settings.mini_app_client_url:
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(
                text="Mi club",
                web_app=WebAppInfo(url=settings.mini_app_client_url),
            )
        )
    else:
        await bot.set_chat_menu_button(menu_button=MenuButtonCommands())

    # Include previous staff so per-chat overrides installed by older versions are cleared.
    admins = await session.execute(select(Admin.telegram_id, Admin.role, Admin.is_active))
    admin_roles = {chat_id: role if active else None for chat_id, role, active in admins}
    admin_roles.update({telegram_id: Role.OWNER for telegram_id in settings.owner_ids})
    for telegram_id, role in admin_roles.items():
        await sync_chat_menu(bot, settings, telegram_id, role)

    logger.info(
        "Telegram commands and menu buttons configured | admins=%s client_mini_app=%s admin_mini_app=%s",
        sum(role is not None for role in admin_roles.values()),
        bool(settings.mini_app_client_url),
        bool(settings.mini_app_admin_url),
    )


def _commands_for(role: Role) -> list[BotCommand]:
    permissions = permissions_for(role)
    commands = [*USER_COMMANDS, BotCommand(command="settings", description="Abrir panel administrativo")]
    if permissions.view_stats:
        commands.append(BotCommand(command="stats", description="Ver estadísticas"))
    if ROLE_LEVEL[role] >= ROLE_LEVEL[Role.ADMIN]:
        commands.extend(
            [
                BotCommand(command="exportclients", description="Exportar clientes"),
                BotCommand(command="userinfo", description="Consultar un cliente"),
            ]
        )
    if permissions.broadcast:
        commands.append(BotCommand(command="broadcast", description="Crear una difusión"))
    if permissions.manage_catalog:
        commands.extend(
            [
                BotCommand(command="addmember", description="Generar enlaces de acceso"),
                BotCommand(command="listlinks", description="Listar enlaces generados"),
            ]
        )
    if permissions.support:
        commands.append(BotCommand(command="inbox", description="Abrir soporte"))
    return commands
