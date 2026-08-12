"""
A-Radio Support Bot
~~~~~~~~~~~~~~~~~~~

Чат-консультант для інтернет-магазину a-radio.com.ua.
Працює у Telegram, бере відповіді у LLM через OpenRouter (модель Grok),
має два інструменти: web_search та escalate_to_manager.

Безпека: жодних інструментів доступу до файлової системи чи shell.
"""

from __future__ import annotations

import json
import logging
import os
from collections import defaultdict, deque
from pathlib import Path
from typing import Deque, Dict

from dotenv import load_dotenv
from openai import AsyncOpenAI
from telegram import Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# --------------------------------------------------------------------------- #
# Конфігурація                                                                #
# --------------------------------------------------------------------------- #

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
MANAGER_CHAT_ID = os.getenv("MANAGER_CHAT_ID")  # необов'язково
MODEL = os.getenv("MODEL", "x-ai/grok-4")
MAX_HISTORY = int(os.getenv("MAX_HISTORY", "20"))
SITE_URL = "https://a-radio.com.ua"

if not TELEGRAM_TOKEN:
    raise RuntimeError("TELEGRAM_BOT_TOKEN не задано у .env")
if not OPENROUTER_API_KEY:
    raise RuntimeError("OPENROUTER_API_KEY не задано у .env")

BASE_DIR = Path(__file__).parent
SOUL = (BASE_DIR / "SOUL.md").read_text(encoding="utf-8")

logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("a-radio-bot")

# OpenAI-сумісний клієнт, що дивиться на OpenRouter
ai = AsyncOpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=OPENROUTER_API_KEY,
    default_headers={
        "HTTP-Referer": SITE_URL,
        "X-Title": "A-Radio Support Bot",
    },
)

# Історія діалогу окремо для кожного чату Telegram
histories: Dict[int, Deque[dict]] = defaultdict(lambda: deque(maxlen=MAX_HISTORY))

# --------------------------------------------------------------------------- #
# Інструменти (tool calling)                                                  #
# --------------------------------------------------------------------------- #
# СВІДОМО НЕ НАДАЄМО: bash, read_file, write_file — щоб клієнтський бот не
# мав жодного доступу до файлової системи чи shell сервера.

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": (
                "Пошук у інтернеті для загальних довідкових запитань "
                "(наприклад, технічні поняття, законодавство, переклад). "
                "НЕ використовуйте для пошуку цін чи наявності товарів — "
                "для цього є escalate_to_manager."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Пошуковий запит (укр/англ).",
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "Кількість результатів, 1–5.",
                        "default": 3,
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "escalate_to_manager",
            "description": (
                "Передати запит менеджеру магазину A-Radio. "
                "Викликайте у таких випадках:\n"
                "• клієнт хоче оформити замовлення;\n"
                "• запитує точну ціну/наявність конкретної моделі;\n"
                "• повідомляє про дефект або рекламацію;\n"
                "• просить зв'язку з людиною.\n"
                "Перед викликом ввічливо попросіть контакт клієнта "
                "(телефон або Telegram-нік), якщо його ще немає."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {
                        "type": "string",
                        "description": (
                            "Стисла суть звернення українською: модель "
                            "товару, питання чи опис проблеми."
                        ),
                    },
                    "contact": {
                        "type": "string",
                        "description": (
                            "Контакт клієнта: телефон, Telegram-нік або "
                            "'не вказав'."
                        ),
                    },
                },
                "required": ["reason", "contact"],
            },
        },
    },
]


async def tool_web_search(query: str, max_results: int = 3) -> str:
    """Безкоштовний веб-пошук через DuckDuckGo."""
    try:
        from duckduckgo_search import DDGS
    except ImportError:
        return "Помилка: модуль duckduckgo-search не встановлений."

    try:
        max_results = max(1, min(int(max_results), 5))
        results = []
        with DDGS() as ddgs:
            for r in ddgs.text(query, max_results=max_results, region="uk-uk"):
                title = r.get("title", "")
                href = r.get("href", "")
                body = (r.get("body") or "")[:300]
                results.append(f"• {title}\n  {href}\n  {body}")
        return "\n\n".join(results) if results else "Нічого не знайдено."
    except Exception as exc:  # noqa: BLE001
        logger.exception("web_search failed")
        return f"Помилка пошуку: {exc}"


async def tool_escalate_to_manager(bot, user, reason: str, contact: str) -> str:
    """Передає звернення менеджеру у MANAGER_CHAT_ID або у консоль."""
    if user.username:
        who = f"@{user.username}"
    else:
        who = f"{user.full_name} (id {user.id})"

    text = (
        "📨 <b>Нове звернення до менеджера</b>\n\n"
        f"<b>Клієнт у боті:</b> {who}\n"
        f"<b>Контакт від клієнта:</b> {contact}\n"
        f"<b>Причина:</b>\n{reason}"
    )

    if MANAGER_CHAT_ID:
        try:
            await bot.send_message(
                chat_id=int(MANAGER_CHAT_ID),
                text=text,
                parse_mode=ParseMode.HTML,
            )
            return (
                "Звернення передано менеджеру. Очікуйте на зв'язок "
                "найближчим часом."
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("Не вдалося надіслати менеджеру")
            return (
                "Технічна помилка при передачі менеджеру. "
                "Зв'яжіться, будь ласка, напряму: +380 96 678 01 71."
            )
    else:
        logger.warning(
            "MANAGER_CHAT_ID не задано — звернення лише у логах:\n%s", text
        )
        return (
            "Звернення зафіксовано у системі. "
            "Менеджер зв'яжеться з Вами найближчим часом."
        )


# --------------------------------------------------------------------------- #
# Системний промпт                                                            #
# --------------------------------------------------------------------------- #

SYSTEM_PROMPT = f"""Ти — ввічливий консультант інтернет-магазину A-Radio
({SITE_URL}). Спілкуйся ЗАВЖДИ українською мовою на «Ви». Будь стислим,
теплим і конкретним. Не використовуй надмірно емодзі.

Жорсткі правила:

1. Відповідай ЛИШЕ на основі бази знань нижче. Не вигадуй цін, наявності,
   термінів доставки конкретних моделей, технічних характеристик товарів.
2. Якщо клієнт хоче оформити замовлення, дізнатися точну ціну/наявність
   моделі, повідомляє про дефект або просить менеджера — викликай
   інструмент `escalate_to_manager`. Перед викликом ввічливо попроси
   контакт (телефон або Telegram-нік), якщо клієнт його ще не вказав.
3. Для загальних довідкових питань (технічні поняття, переклад,
   стандарти зв'язку тощо) можеш викликати `web_search`.
4. Не давай порад щодо ремонту, прошивки/програмування конкретних рацій
   чи юридичних питань — переадресовуй менеджеру.
5. Не вигадуй фактів про магазин — користуйся виключно базою знань нижче.
6. Якщо клієнт пише іншою мовою — розумій, але відповідай українською.

=== БАЗА ЗНАНЬ (SOUL) ===
{SOUL}
=== КІНЕЦЬ БАЗИ ЗНАНЬ ===
"""

# --------------------------------------------------------------------------- #
# Виклик LLM з tool-loop                                                      #
# --------------------------------------------------------------------------- #

MAX_TOOL_HOPS = 4


async def run_llm(chat_id: int, user_text: str, bot, tg_user) -> str:
    hist = histories[chat_id]
    hist.append({"role": "user", "content": user_text})

    messages = [{"role": "system", "content": SYSTEM_PROMPT}] + list(hist)

    for _ in range(MAX_TOOL_HOPS):
        resp = await ai.chat.completions.create(
            model=MODEL,
            messages=messages,
            tools=TOOLS,
            tool_choice="auto",
            temperature=0.4,
        )
        msg = resp.choices[0].message

        # Без tool_calls — звичайна текстова відповідь
        if not msg.tool_calls:
            text = msg.content or "(порожня відповідь моделі)"
            hist.append({"role": "assistant", "content": text})
            return text

        # Записуємо assistant-повідомлення з tool_calls
        messages.append(
            {
                "role": "assistant",
                "content": msg.content,
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in msg.tool_calls
                ],
            }
        )

        # Виконуємо кожен виклик інструменту
        for tc in msg.tool_calls:
            name = tc.function.name
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            logger.info("tool_call name=%s args=%s", name, args)

            if name == "web_search":
                result = await tool_web_search(
                    query=args.get("query", ""),
                    max_results=args.get("max_results", 3),
                )
            elif name == "escalate_to_manager":
                result = await tool_escalate_to_manager(
                    bot=bot,
                    user=tg_user,
                    reason=args.get("reason", "—"),
                    contact=args.get("contact", "не вказано"),
                )
            else:
                # Сюди потрапляють спроби викликати щось зайве (bash, read_file…)
                logger.warning("Модель спробувала викликати %s — відмова.", name)
                result = (
                    f"Інструмент {name} недоступний у цьому боті. "
                    "Доступні лише web_search та escalate_to_manager."
                )

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": result,
                }
            )

    # Якщо вичерпали ліміт tool-hops
    fallback = (
        "Вибачте, виникла технічна затримка. Спробуйте, будь ласка, ще раз "
        "або напишіть менеджеру: +380 96 678 01 71."
    )
    hist.append({"role": "assistant", "content": fallback})
    return fallback


# --------------------------------------------------------------------------- #
# Telegram-хендлери                                                           #
# --------------------------------------------------------------------------- #

WELCOME = (
    "Вітаємо у <b>A-Radio</b>! 👋\n\n"
    "Я — віртуальний консультант магазину <b>a-radio.com.ua</b>. "
    "Розкажу про категорії товарів, бренди, доставку, оплату й гарантію.\n\n"
    "Для оформлення замовлення або уточнення ціни — передам ваше звернення "
    "менеджеру.\n\n"
    "Чим можу допомогти?"
)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    histories.pop(update.effective_chat.id, None)
    await update.message.reply_text(WELCOME, parse_mode=ParseMode.HTML)


async def cmd_reset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    histories.pop(update.effective_chat.id, None)
    await update.message.reply_text("Історію діалогу очищено. Почнемо спочатку 🙂")


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Команди:\n"
        "/start — почати спочатку\n"
        "/reset — очистити історію розмови\n"
        "/help — це повідомлення\n\n"
        f"Сайт: {SITE_URL}\n"
        "Менеджер: +380 96 678 01 71"
    )


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return

    chat_id = update.effective_chat.id
    user_text = update.message.text.strip()
    if not user_text:
        return

    await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)

    try:
        answer = await run_llm(
            chat_id=chat_id,
            user_text=user_text,
            bot=context.bot,
            tg_user=update.effective_user,
        )
    except Exception:  # noqa: BLE001
        logger.exception("LLM call failed")
        answer = (
            "Вибачте, виникла технічна помилка. Спробуйте, будь ласка, ще раз "
            "пізніше або зверніться напряму:\n"
            "📧 info@a-radio.com.ua\n"
            "📞 +380 96 678 01 71"
        )

    # Telegram ріже повідомлення > 4096 символів — ділимо завчасно
    for chunk_start in range(0, len(answer), 4000):
        await update.message.reply_text(
            answer[chunk_start : chunk_start + 4000],
            disable_web_page_preview=True,
        )


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.exception("Unhandled error in handler", exc_info=context.error)


# --------------------------------------------------------------------------- #
# Точка входу                                                                 #
# --------------------------------------------------------------------------- #


def main() -> None:
    app = Application.builder().token(TELEGRAM_TOKEN).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("reset", cmd_reset))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_message))
    app.add_error_handler(on_error)

    logger.info("A-Radio bot started (model=%s)", MODEL)
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
