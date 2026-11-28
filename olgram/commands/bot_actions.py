"""
Здесь работа с конкретным ботом
"""
import logging

from aiogram import types
from asyncio import sleep
from datetime import datetime, timezone
from olgram.utils.mix import send_stored_message
from aiogram.utils import exceptions
from aiogram import Bot as AioBot
from olgram.models.models import Bot, BotStartMessage, BotSecondMessage, CaptchaType
from server.server import unregister_token, ensure_webhook
from locales.locale import _


async def delete_bot(bot: Bot, call: types.CallbackQuery):
    """
    Пользователь решил удалить бота
    """
    try:
        await unregister_token(bot.decrypted_token())
    except exceptions.Unauthorized:
        # Вероятно пользователь сбросил токен или удалил бот, это уже не наши проблемы
        pass
    await bot.delete()
    await call.answer(_("Бот удалён"))
    try:
        await call.message.delete()
    except exceptions.TelegramAPIError:
        pass


async def reset_bot_text(bot: Bot, call: types.CallbackQuery, state):
    """
    Пользователь решил сбросить текст бота к default
    :param bot:
    :param call:
    :return:
    """
    async with state.proxy() as proxy:
        lang = proxy.get("lang", "none")
    if lang == "none":
        await BotStartMessage.filter(bot=bot).delete()
        bot.start_text = bot._meta.fields_map['start_text'].default
        await bot.save(update_fields=["start_text"])
    else:
        await BotStartMessage.filter(bot=bot, locale=lang).delete()
    await call.answer(_("Текст сброшен"))


async def reset_bot_second_text(bot: Bot, call: types.CallbackQuery, state):
    """
    Пользователь решил сбросить second text бота
    :param bot:
    :param call:
    :return:
    """
    async with state.proxy() as proxy:
        lang = proxy.get("lang", "none")
    if lang == "none":
        await BotSecondMessage.filter(bot=bot).delete()
        bot.second_text = bot._meta.fields_map['second_text'].default
        await bot.save(update_fields=["second_text"])
    else:
        await BotSecondMessage.filter(bot=bot, locale=lang).delete()
    await call.answer(_("Текст сброшен"))


async def select_chat(bot: Bot, call: types.CallbackQuery, chat: str):
    """
    Пользователь выбрал чат, в который хочет получать сообщения от бота
    :param bot:
    :param call:
    :param chat:
    :return:
    """
    if chat == "personal":
        bot.group_chat = None
        await bot.save()
        await call.answer(_("Выбран личный чат"))
        return
    if chat == "leave":
        bot.group_chat = None
        await bot.save()
        chats = await bot.group_chats.all()
        a_bot = AioBot(bot.decrypted_token())
        for chat in chats:
            try:
                await chat.delete()
                await a_bot.leave_chat(chat.chat_id)
            except exceptions.TelegramAPIError:
                pass
        await call.answer(_("Бот вышел из чатов"))
        await a_bot.session.close()
        return

    chat_obj = await bot.group_chats.filter(id=chat).first()
    if not chat_obj:
        await call.answer(_("Нельзя привязать бота к этому чату"))
        return
    bot.group_chat = chat_obj
    await bot.save()
    await call.answer(_("Выбран чат {0}").format(chat_obj.name))


async def threads(bot: Bot, call: types.CallbackQuery):
    bot.enable_threads = not bot.enable_threads
    await bot.save(update_fields=["enable_threads"])


async def additional_info(bot: Bot, call: types.CallbackQuery):
    bot.enable_additional_info = not bot.enable_additional_info
    await bot.save(update_fields=["enable_additional_info"])


async def always_second_message(bot: Bot, call: types.CallbackQuery):
    bot.enable_always_second_message = not bot.enable_always_second_message
    await bot.save(update_fields=["enable_always_second_message"])


async def thread_interrupt(bot: Bot, call: types.CallbackQuery):
    bot.enable_thread_interrupt = not bot.enable_thread_interrupt
    await bot.save(update_fields=["enable_thread_interrupt"])


async def olgram_text(bot: Bot, call: types.CallbackQuery):
    if await bot.is_promo():
        bot.enable_olgram_text = not bot.enable_olgram_text
        await bot.save(update_fields=["enable_olgram_text"])


async def antiflood(bot: Bot, call: types.CallbackQuery):
    bot.enable_antiflood = not bot.enable_antiflood
    await bot.save(update_fields=["enable_antiflood"])


async def captcha_set_type(bot: Bot, value: CaptchaType):
    bot.captcha_type = value
    update_fields = ["_captcha_type"]
    if value != CaptchaType.disabled and not (bot.captcha_tag or "").strip():
        bot.captcha_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        update_fields.append("captcha_tag")
    await bot.save(update_fields=update_fields)


async def captcha_reset_tag(bot: Bot):
    bot.captcha_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    await bot.save(update_fields=["captcha_tag"])


async def mailing(bot: Bot, call: types.CallbackQuery):
    bot.enable_mailing = not bot.enable_mailing
    await bot.save(update_fields=["enable_mailing"])


async def tags(bot: Bot, call: types.CallbackQuery):
    bot.enable_tags = not bot.enable_tags
    await bot.save(update_fields=["enable_tags"])


async def go_mailing(bot: Bot, context: dict) -> int:
    users = await bot.mailing_users
    a_bot = AioBot(bot.decrypted_token())

    count = 0

    for user in users:
        bot.last_mailing_at = datetime.now()
        await bot.save(update_fields=["last_mailing_at"])
        try:
            await sleep(0.05)
            try:
                file_id = await send_stored_message(context, a_bot, user.telegram_id)
            except exceptions.RetryAfter as err:
                await sleep(err.timeout)
                file_id = await send_stored_message(context, a_bot, user.telegram_id)

            if file_id:
                context["mailing_id"] = file_id
            count += 1
        except (exceptions.ChatNotFound, exceptions.BotBlocked, exceptions.UserDeactivated):
            await user.delete()
        except Exception as err:
            logging.error("mailing error")
            logging.error(err, exc_info=True)
            pass

    return count


async def check_webhook(bot: Bot, call: types.CallbackQuery):
    """
    Пользователь проверяет подключение бота: вебхук в Telegram проверяется и перерегистрируется,
    результат приходит отдельным сообщением от основного бота
    """
    await call.answer(_("Проверяю подключение..."))
    status = await ensure_webhook(bot, force=True)

    if status.token_invalid:
        text = _("❌ Telegram не принимает токен бота @{0}: вероятно, бот удалён или токен сброшен в @BotFather. "
                 "Удалите бота в Olgram и добавьте заново с новым токеном.").format(bot.name)
    elif status.error:
        text = _("❌ Не удалось подключить бота @{0}: {1}").format(bot.name, status.error)
    elif status.url == status.expected_url and not status.last_error_message:
        text = _("✅ Бот @{0} подключён, сообщения доставляются.").format(bot.name)
    else:
        text = _("🔄 Бот @{0} переподключён.").format(bot.name)
        if status.url != status.expected_url:
            text += "\n" + _("Адрес был: {0}").format(status.url or _("не задан"))
        if status.pending_update_count:
            text += "\n" + _("Сообщений в очереди: {0}, Telegram доставит их в ближайшее время.").format(
                status.pending_update_count)

    if status.last_error_message and not status.token_invalid:
        when = status.last_error_date.strftime("%Y-%m-%d %H:%M UTC") if status.last_error_date else "?"
        text += "\n" + _("Последняя ошибка доставки ({0}): {1}").format(when, status.last_error_message)

    await call.message.answer(text, disable_web_page_preview=True)
