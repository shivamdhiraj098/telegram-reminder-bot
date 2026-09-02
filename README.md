# 🤖 Personal Telegram Reminder Assistant

An intelligent, 100% private Telegram reminder bot that tracks your tasks, starts reminding you **15 minutes before**, repeats every **5 minutes** (including after the task time), and stops **only when you press `[✅ DONE]`**.

Designed to run **24/7 in the cloud for ₹0 / $0**, so reminders arrive even when your laptop is completely turned off.

---

## 🌟 Key Features

* 🗣️ **Natural Language Parsing**: Just type naturally:
  * *"Remind me tomorrow at 5 PM to call Rahul"*
  * *"Remind me at 8 tonight to go to the gym"*
  * *"Tomorrow at 3 PM remind me to send the invoice"*
  * *"Remind me in 2 hours to check the oven"*
* 📝 **Batch Task Creation (Multi-line)**: Add multiple tasks in one message:
  ```text
  Tomorrow:
  9 AM call Rahul
  11 AM submit report
  2 PM dentist
  6 PM groceries
  ```
* 🗂️ **Multiple Concurrent Tasks**: Track 10+ independent tasks simultaneously without mixing them up.
* 🔁 **Persistent Reminders**:
  1. **15 mins before**: Initial alert with `[✅ DONE]` button.
  2. **Every 5 mins**: Follow-up reminders (10m left, 5m left, task time, overdue).
  3. **Stops ONLY when `[✅ DONE]` is pressed**.
* 🔒 **Strict Security Allowlist**: Locked to your Telegram User ID. Unauthorized users are blocked automatically.
* 💾 **Persistent Database**: Survives server restarts, power outages, and redeployments (SQLite for local, PostgreSQL for cloud).
* ☁️ **Zero-Cost 24/7 Cloud Architecture**: Designed to run for free on Supabase + Render/Koyeb + cron-job.org without needing your laptop.

---

## 📁 Project Structure

```text
munjiya/
├── bot/
│   ├── __init__.py
│   ├── config.py              # Configuration & environment variable manager
│   ├── database.py            # SQLite & PostgreSQL database engine and models
│   ├── parser.py              # Natural language, relative time, and batch parser
│   ├── reminder_engine.py     # Recurring reminder state machine and alerts
│   ├── telegram_handlers.py   # Telegram commands, NLP messages, and inline buttons
│   ├── web_app.py             # FastAPI webhook & serverless cron endpoint
│   └── main.py                # Dual-mode runner (Polling or Webhook)
├── tests/
│   ├── test_database.py       # Database CRUD & persistence tests
│   ├── test_multi_task.py     # Concurrency & multiple tasks isolation tests
│   ├── test_parser.py         # NLP and date/time parsing tests
│   ├── test_reminder_engine.py# Reminder loop & overdue stages tests
│   └── test_security.py       # Allowlist security tests
├── .env.example               # Configuration template
├── .gitignore                 # Secrets protection
├── Procfile                   # Cloud process runner
├── requirements.txt           # Python dependencies
└── README.md                  # Beginner-friendly guide
```

---

## 🛠️ Step 1: Create Your Telegram Bot (Takes 2 Minutes)

1. Open Telegram on your phone or computer.
2. Search for `@BotFather` and click **Start**.
3. Send the command:
   ```text
   /newbot
   ```
4. Follow the prompts:
   * Enter a name for your bot (e.g., `My Private Reminder Assistant`).
   * Enter a username ending in `bot` (e.g., `shiva_reminder_bot`).
5. **Copy the Bot Token** given by BotFather (it looks like `7123456789:ABCdefGhIJKlmNoPQRsTUVwxyZ`). Keep this private!

---

## 🆔 Step 2: Find Your Telegram User ID

1. In Telegram, search for `@userinfobot` and click **Start**.
2. The bot will reply with your details:
   ```text
   Id: 123456789
   First name: ...
   ```
3. **Copy your numeric `Id`**. This ensures only you can access your bot.

---

## ⚙️ Step 3: Local Configuration & Setup

1. In your project folder, copy `.env.example` to `.env`:
   * On Windows PowerShell:
     ```powershell
     Copy-Item .env.example .env
     ```
2. Open `.env` in any text editor and fill in your values:
   ```ini
   TELEGRAM_BOT_TOKEN=7123456789:ABCdefGhIJKlmNoPQRsTUVwxyZ
   ALLOWED_TELEGRAM_USER_ID=123456789
   TIMEZONE=Asia/Kolkata
   DATABASE_URL=sqlite+aiosqlite:///reminders.db
   REMINDER_LEAD_TIME_MINUTES=15
   REMINDER_REPEAT_INTERVAL_SECONDS=300
   ```

3. Install dependencies:
   ```powershell
   pip install -r requirements.txt
   ```

---

## 🚀 Step 4: Run Locally on Your Laptop

Start the bot:
```powershell
python -m bot.main --mode polling
```

Now open Telegram, find your bot, and send `/start`!

### 🧪 How to Test Immediately:
* Send `/test` to the bot. It will create a test reminder scheduled 1 minute ahead that alerts you immediately.
* Click `[✅ DONE]` on the reminder and verify that alerts stop!

---

## ☁️ Step 5: Free 24/7 Cloud Deployment (Runs When Laptop Is Off)

To keep your bot running 24/7 for **₹0** without leaving your laptop on, use this 3-step setup:

### A. Free Cloud Database (Supabase)
1. Go to [supabase.com](https://supabase.com) and create a free account (No credit card needed).
2. Click **New Project**, choose a name and database password.
3. In **Project Settings** > **Database** > **Connection string**, copy the `URI` (Node/Python format).
4. Replace `postgres://` with `postgresql+asyncpg://` in your `DATABASE_URL`.

### B. Free Web App Hosting (Render / Koyeb)
1. Push this project to a private GitHub repository.
2. Sign up on [render.com](https://render.com) (Free tier, no credit card required).
3. Click **New +** > **Web Service** > Connect your GitHub repository.
4. Set:
   * **Environment**: `Python`
   * **Build Command**: `pip install -r requirements.txt`
   * **Start Command**: `uvicorn bot.web_app:app --host 0.0.0.0 --port $PORT`
5. In **Environment Variables**, add:
   * `TELEGRAM_BOT_TOKEN` = your bot token
   * `ALLOWED_TELEGRAM_USER_ID` = your user ID
   * `TIMEZONE` = `Asia/Kolkata`
   * `DATABASE_URL` = your Supabase database URL
   * `WEBHOOK_URL` = your Render app URL (e.g., `https://my-reminder-bot.onrender.com`)
   * `CRON_SECRET` = create any random secret password (e.g. `my_secret_cron_pass_123`)

### C. Free External Cron Trigger (cron-job.org)
1. Sign up on [cron-job.org](https://cron-job.org) (100% free forever).
2. Click **Create Cronjob**:
   * **Title**: `Reminder Tick`
   * **URL**: `https://my-reminder-bot.onrender.com/cron/tick?secret=my_secret_cron_pass_123`
   * **Schedule**: Every `1 minute` (or `5 minutes`).
3. Click **Save**.

🎉 **Done!** Your bot is now live 24/7. It will wake up on incoming messages and dispatch your reminders automatically even with your computer powered down.

---

## 🧪 Running Automated Tests

Run the full automated test suite anytime with:
```powershell
python -m pytest -v
```

All 20 tests verify:
* Date/time NLP parsing across all formats
* Multiple concurrent task tracking
* 15-minute lead alert & 5-minute repeating reminders
* Immediate stopping upon pressing `[✅ DONE]`
* Security rejection of unauthorized Telegram users

---

## ❓ Troubleshooting & FAQs

* **Q: Why are reminders not stopping?**
  * Make sure to tap the `[✅ DONE]` button on the reminder message.
* **Q: Can other people use my bot?**
  * No. The security middleware checks every message against `ALLOWED_TELEGRAM_USER_ID` and rejects all strangers.
* **Q: How do I change the reminder interval?**
  * Change `REMINDER_REPEAT_INTERVAL_SECONDS=300` in `.env` (300 = 5 minutes).
