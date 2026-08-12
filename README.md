# A-Radio Support Bot

Простой чат-агент-консультант для интернет-магазина
[**a-radio.com.ua**](https://a-radio.com.ua) в Telegram.

- Общается с клиентами на украинском языке, на «Ви».
- Отвечает на вопросы по категориям товаров, брендам, доставке,
  оплате, гарантии.
- Если клиент хочет оформить заказ / уточнить цену / сообщить о
  дефекте — эскалирует менеджеру (через отдельный Telegram-чат).
- LLM работает через **OpenRouter** (модель Grok по умолчанию).

---

## Ограничения тестовой версии

Это **тестовая версия** для предварительного показа клиенту (макет).

---

## Архитектура файлов

```
.
├── .env.example          # шаблон переменных окружения
├── .gitignore
├── bot.py                # основной код бота
├── a-radio-bot.service   # systemd unit для Debian 13
├── README.md             # этот файл
├── requirements.txt      # зависимости pip
└── SOUL.md               # база знаний (используется как system prompt)
```

---

## Инструменты, доступные LLM

| Инструмент              | Назначение                                                                          |
| ----------------------- | ----------------------------------------------------------------------------------- |
| `web_search`            | DuckDuckGo-поиск для общих справочных вопросов.                                     |
| `escalate_to_manager`   | Передать обращение менеджеру в `MANAGER_CHAT_ID`. Если ID не задан — лог в консоль. |

> **Намеренно не предоставлены:** `bash`, `read_file`, `write_file`
> и любые другие инструменты доступа к серверу. Клиентский бот не
> должен иметь доступа к ФС.

---

## Развёртывание на Debian 13

Предполагаем, что у вас есть свежий сервер Debian 13 и SSH-доступ от root.

### 1. Создать системного пользователя

```bash
sudo adduser --system --group --home /opt/a-radio-bot --shell /usr/sbin/nologin aradio
```

### 2. Установить системные пакеты

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip git
```

### 3. Клонировать репозиторий с GitHub

```bash
sudo -u aradio -H git clone https://github.com/<ВАШ-АККАУНТ>/a-radio-bot.git /opt/a-radio-bot
cd /opt/a-radio-bot
```

### 4. Создать виртуальное окружение и поставить зависимости

```bash
sudo -u aradio -H python3 -m venv /opt/a-radio-bot/.venv
sudo -u aradio -H /opt/a-radio-bot/.venv/bin/pip install --upgrade pip
sudo -u aradio -H /opt/a-radio-bot/.venv/bin/pip install -r /opt/a-radio-bot/requirements.txt
```

### 5. Создать `.env`

```bash
sudo cp /opt/a-radio-bot/.env.example /opt/a-radio-bot/.env
sudo chown aradio:aradio /opt/a-radio-bot/.env
sudo chmod 600 /opt/a-radio-bot/.env
sudo nano /opt/a-radio-bot/.env
```

Заполните минимум:

- `TELEGRAM_BOT_TOKEN` — токен от [@BotFather](https://t.me/BotFather)
- `OPENROUTER_API_KEY` — ключ с <https://openrouter.ai/keys>

Опционально:

- `MANAGER_CHAT_ID` — куда слать эскалации (узнать свой chat_id у
  [@userinfobot](https://t.me/userinfobot); чтобы слать в группу —
  добавьте бота в группу и используйте отрицательный chat_id группы).
- `MODEL` — название модели на OpenRouter (по умолчанию
  `x-ai/grok-4`; актуальный список Grok-моделей —
  <https://openrouter.ai/x-ai>).

### 6. Установить systemd-сервис

```bash
sudo cp /opt/a-radio-bot/a-radio-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now a-radio-bot
```

### 7. Проверить, что бот запустился

```bash
sudo systemctl status a-radio-bot
sudo journalctl -u a-radio-bot -f
```

---

## Обновление кода (после `git push` в репозиторий)

```bash
cd /opt/a-radio-bot
sudo -u aradio -H git pull
sudo -u aradio -H /opt/a-radio-bot/.venv/bin/pip install -r requirements.txt
sudo systemctl restart a-radio-bot
```

---

## Локальный запуск (для разработки)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # и заполнить
python bot.py
```

---

## Команды бота в Telegram

- `/start` — приветствие, сброс истории
- `/reset` — очистить историю текущего диалога
- `/help` — помощь

---

## Кастомизация

- **База знаний** — `SOUL.md`. Полностью попадает в system prompt.
  После правки достаточно перезапустить сервис: `sudo systemctl
  restart a-radio-bot`.
- **Длина истории** — `MAX_HISTORY` в `.env` (по умолчанию 20).
- **Температура / параметры модели** — в `bot.py`, функция
  `run_llm`, параметр `temperature=0.4`.

---

## Безопасность

- `.env` исключён из git через `.gitignore` — токены никогда не
  попадают в репозиторий.
- systemd-юнит ограничивает права: `NoNewPrivileges`, `ProtectSystem`,
  `ProtectHome`, `PrivateTmp`.
- LLM не имеет доступа к shell, файловой системе или сети сервера —
  только к двум описанным выше инструментам.
