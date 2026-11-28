import asyncio
import typing as ty
from dataclasses import dataclass
from datetime import datetime

from aiogram import Bot as AioBot
from aiogram.types import BotCommand
from aiogram.utils.exceptions import TelegramAPIError, Unauthorized
from olgram.models.models import Bot
from aiohttp import web
from asyncio import get_event_loop
import ssl
from olgram.settings import ServerSettings
from locales.locale import _
from .custom import CustomRequestHandler

import logging


logger = logging.getLogger(__name__)


def path_for_bot(bot: Bot) -> str:
    return "/" + str(bot.code)


def url_for_bot(bot: Bot) -> str:
    return f"https://{ServerSettings.hook_host()}:{ServerSettings.hook_port()}" + path_for_bot(bot)


async def register_token(bot: Bot, drop_pending_updates: bool = True) -> bool:
    """
    Зарегистрировать токен
    :param bot: Бот
    :param drop_pending_updates: сбросить накопившиеся в Telegram сообщения
    :return: получилось ли
    """
    await unregister_token(bot.decrypted_token(), drop_pending_updates=drop_pending_updates)

    a_bot = AioBot(bot.decrypted_token())
    try:
        certificate = None
        if ServerSettings.use_custom_cert():
            certificate = open(ServerSettings.public_path(), 'rb')

        res = await a_bot.set_webhook(
            url_for_bot(bot),
            certificate=certificate,
            drop_pending_updates=drop_pending_updates,
            max_connections=1,
        )
        await a_bot.set_my_commands([
            BotCommand("/start", _("(Пере)запустить бота")),
            BotCommand("/security_policy", _("Политика конфиденциальности"))
        ])
        return res
    finally:
        if not a_bot.session.closed:
            await a_bot.session.close()


async def unregister_token(token: str, drop_pending_updates: bool = True):
    """
    Удалить токен
    :param token: токен
    :param drop_pending_updates: сбросить накопившиеся в Telegram сообщения
    :return:
    """
    bot = AioBot(token)
    try:
        await bot.delete_webhook(drop_pending_updates=drop_pending_updates)
    finally:
        if not bot.session.closed:
            await bot.session.close()


@dataclass
class WebhookStatus:
    expected_url: str
    # что было зарегистрировано в Telegram до проверки
    url: str = ""
    last_error_message: ty.Optional[str] = None
    last_error_date: ty.Optional[datetime] = None
    pending_update_count: int = 0
    # вебхук был перерегистрирован
    reregistered: bool = False
    # проверить или перерегистрировать не получилось
    error: ty.Optional[str] = None
    token_invalid: bool = False


async def ensure_webhook(bot: Bot, force: bool = False) -> WebhookStatus:
    """
    Проверить вебхук бота в Telegram и перерегистрировать его, если он пустой или указывает не туда
    (сменился домен/порт, бот добавлен во время сбоя DNS и т.п.).
    Накопившиеся сообщения не сбрасываются: Telegram доставит их после регистрации.
    :param bot: Бот
    :param force: перерегистрировать, даже если адрес совпадает
    """
    status = WebhookStatus(expected_url=url_for_bot(bot))
    a_bot = AioBot(bot.decrypted_token())
    try:
        info = await a_bot.get_webhook_info()
        status.url = info.url or ""
        status.last_error_message = info.last_error_message
        status.last_error_date = info.last_error_date
        status.pending_update_count = info.pending_update_count or 0
    except Unauthorized:
        status.token_invalid = True
        status.error = "Unauthorized"
        return status
    except TelegramAPIError as err:
        status.error = str(err)
        return status
    finally:
        if not a_bot.session.closed:
            await a_bot.session.close()

    if not force and status.url == status.expected_url:
        return status

    try:
        if await register_token(bot, drop_pending_updates=False):
            status.reregistered = True
        else:
            status.error = "setWebhook returned false"
    except Unauthorized:
        status.token_invalid = True
        status.error = "Unauthorized"
    except TelegramAPIError as err:
        status.error = str(err)
    return status


async def resync_webhooks(delay: float = 0.05):
    """
    Пройти по всем ботам и перерегистрировать вебхуки, у которых пустой или устаревший адрес.
    Запускается при старте сервера, поэтому смена домена или временный сбой DNS лечатся перезапуском.
    """
    checked = fixed = failed = 0
    for bot in await Bot.all():
        checked += 1
        try:
            status = await ensure_webhook(bot)
        except Exception:
            failed += 1
            logger.exception("Webhook check failed for bot %s", bot.id)
            continue
        if status.reregistered:
            fixed += 1
            logger.warning("Webhook for bot %s (@%s) re-registered: %r -> %r",
                           bot.id, bot.name, status.url, status.expected_url)
        elif status.error and not status.token_invalid:
            failed += 1
            logger.warning("Webhook for bot %s (@%s) not fixed: %s", bot.id, bot.name, status.error)
        await asyncio.sleep(delay)
    logger.warning("Webhook resync done: checked %s, re-registered %s, failed %s", checked, fixed, failed)


def main():
    loop = get_event_loop()

    app = web.Application()
    app.router.add_route('*', r"/{name}", CustomRequestHandler, name='webhook_handler')

    context = None
    if ServerSettings.use_custom_cert():
        context = ssl.SSLContext(ssl.PROTOCOL_TLSv1_2)
        context.load_cert_chain(ServerSettings.public_path(), ServerSettings.priv_path())

    runner = web.AppRunner(app)
    loop.run_until_complete(runner.setup())
    logger.info("Server initialization done")
    site = web.TCPSite(runner, port=ServerSettings.app_port(), ssl_context=context)
    return site
