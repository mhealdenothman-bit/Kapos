import os
import logging
import sqlite3
from datetime import datetime, timezone

from telegram import Update, ReplyKeyboardMarkup, KeyboardButton, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "5830579260"))
DB_PATH = os.getenv("DB_PATH", "kingbot.db")

def db():
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY, username TEXT NOT NULL DEFAULT '',
            balance REAL NOT NULL DEFAULT 0
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            kind TEXT NOT NULL, method TEXT NOT NULL, amount REAL NOT NULL,
            details TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL, reviewed_at TEXT
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            request_id INTEGER, action TEXT NOT NULL, amount REAL NOT NULL,
            created_at TEXT NOT NULL
        )""")

def register(user):
    with db() as conn:
        conn.execute(
            "INSERT INTO users(user_id,username,balance) VALUES(?,?,0) "
            "ON CONFLICT(user_id) DO UPDATE SET username=excluded.username",
            (user.id, user.username or "")
        )

def money(value):
    return f"{value:,.0f} ل.س"

def keyboard(admin=False):
    rows = [
        [KeyboardButton("💰 رصيدي"), KeyboardButton("➕ إيداع")],
        [KeyboardButton("➖ سحب"), KeyboardButton("📋 طلباتي")],
        [KeyboardButton("ℹ️ المساعدة")]
    ]
    if admin:
        rows.append([KeyboardButton("👑 لوحة المدير")])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    register(user)
    await update.message.reply_text(
        "أهلاً بك في بوت الملك 👑\n\n"
        "يمكنك متابعة رصيدك وإرسال طلب إيداع أو سحب. "
        "كل الطلبات تخضع لمراجعة المدير قبل تنفيذها.",
        reply_markup=keyboard(user.id == ADMIN_ID)
    )

async def balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    register(update.effective_user)
    with db() as conn:
        row = conn.execute("SELECT balance FROM users WHERE user_id=?", (update.effective_user.id,)).fetchone()
        pending = conn.execute(
            "SELECT COALESCE(SUM(amount),0) AS total FROM requests "
            "WHERE user_id=? AND kind='withdraw' AND status='pending'",
            (update.effective_user.id,)
        ).fetchone()["total"]
    total = float(row["balance"])
    await update.message.reply_text(
        f"💰 رصيدك: {money(total)}\n"
        f"طلبات السحب المعلقة: {money(float(pending))}\n"
        f"المتاح للسحب: {money(max(0, total-float(pending)))}"
    )

async def help_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "ℹ️ طريقة الاستخدام\n"
        "• اضغط إيداع أو سحب واتبع التعليمات.\n"
        "• اختر شام كاش أو سيريتل كاش.\n"
        "• أرسل المبلغ ثم تفاصيل التحويل/الاستلام.\n"
        "• لا يُضاف أو يُخصم أي رصيد إلا بعد موافقة المدير.\n"
        "لا ترسل كلمات المرور أو رموز التحقق."
    )

async def start_flow(update: Update, context: ContextTypes.DEFAULT_TYPE, kind: str):
    context.user_data.clear()
    context.user_data["kind"] = kind
    label = "الإيداع" if kind == "deposit" else "السحب"
    markup = InlineKeyboardMarkup([
        [InlineKeyboardButton("شام كاش", callback_data=f"method:{kind}:Sham Cash")],
        [InlineKeyboardButton("سيريتل كاش", callback_data=f"method:{kind}:Syriatel Cash")]
    ])
    await update.message.reply_text(f"اختر طريقة {label}:", reply_markup=markup)

async def choose_method(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    _, kind, method = query.data.split(":", 2)
    context.user_data.clear()
    context.user_data.update({"kind": kind, "method": method, "step": "amount"})
    label = "الإيداع" if kind == "deposit" else "السحب"
    await query.edit_message_text(f"اخترت {method}. أرسل مبلغ {label} بالليرة السورية (أرقام فقط):")

async def submit_request(update: Update, context: ContextTypes.DEFAULT_TYPE):
    state = context.user_data
    if not state.get("step"):
        return False
    user_id = update.effective_user.id
    value = update.message.text.strip()

    if state["step"] == "amount":
        try:
            amount = float(value.replace(",", "").replace("٬", ""))
            if not (0 < amount <= 1_000_000_000):
                raise ValueError
        except ValueError:
            await update.message.reply_text("أرسل مبلغاً صحيحاً أكبر من صفر.")
            return True
        if state["kind"] == "withdraw":
            with db() as conn:
                row = conn.execute("SELECT balance FROM users WHERE user_id=?", (user_id,)).fetchone()
                pending = conn.execute(
                    "SELECT COALESCE(SUM(amount),0) AS total FROM requests "
                    "WHERE user_id=? AND kind='withdraw' AND status='pending'", (user_id,)
                ).fetchone()["total"]
            available = (float(row["balance"]) if row else 0) - float(pending)
            if amount > available:
                await update.message.reply_text(f"الرصيد المتاح لا يكفي. المتاح: {money(max(0, available))}")
                return True
        state["amount"] = amount
        state["step"] = "details"
        prompt = ("أرسل رقم العملية أو تفاصيل التحويل بعد تنفيذ الإيداع."
                  if state["kind"] == "deposit"
                  else "أرسل رقم الهاتف أو معلومات المحفظة لاستلام السحب.")
        await update.message.reply_text(prompt)
        return True

    if state["step"] == "details":
        details = value[:800]
        with db() as conn:
            cur = conn.execute(
                "INSERT INTO requests(user_id,kind,method,amount,details,status,created_at) "
                "VALUES(?,?,?,?,?,'pending',?)",
                (user_id, state["kind"], state["method"], state["amount"], details,
                 datetime.now(timezone.utc).isoformat())
            )
            request_id = cur.lastrowid
        kind_ar = "إيداع" if state["kind"] == "deposit" else "سحب"
        await update.message.reply_text(
            f"✅ وصل طلب {kind_ar} رقم #{request_id}.\n"
            "سيبقى قيد المراجعة ولن يتغير رصيدك قبل موافقة المدير.",
            reply_markup=keyboard(user_id == ADMIN_ID)
        )
        try:
            await context.bot.send_message(
                chat_id=ADMIN_ID,
                text=(f"🔔 طلب {kind_ar} جديد #{request_id}\n"
                      f"المستخدم: {user_id}\nالطريقة: {state['method']}\n"
                      f"المبلغ: {money(state['amount'])}\nالتفاصيل: {details}"),
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("✅ موافقة", callback_data=f"review:approve:{request_id}"),
                    InlineKeyboardButton("❌ رفض", callback_data=f"review:reject:{request_id}")
                ]])
            )
        except Exception:
            log.exception("Unable to notify admin")
        context.user_data.clear()
        return True
    return False

async def my_requests(update: Update, context: ContextTypes.DEFAULT_TYPE):
    with db() as conn:
        rows = conn.execute(
            "SELECT id,kind,method,amount,status FROM requests WHERE user_id=? ORDER BY id DESC LIMIT 10",
            (update.effective_user.id,)
        ).fetchall()
    if not rows:
        await update.message.reply_text("لا توجد لديك طلبات حتى الآن.")
        return
    labels = {"pending": "قيد المراجعة", "approved": "مقبول", "rejected": "مرفوض"}
    lines = ["📋 آخر طلباتك:"]
    for row in rows:
        kind = "إيداع" if row["kind"] == "deposit" else "سحب"
        lines.append(f"#{row['id']} · {kind} · {money(row['amount'])} · {labels.get(row['status'], row['status'])}")
    await update.message.reply_text("\n".join(lines))

async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("هذه اللوحة مخصصة للمدير فقط.")
        return
    with db() as conn:
        pending = conn.execute("SELECT COUNT(*) AS n FROM requests WHERE status='pending'").fetchone()["n"]
        users = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
    await update.message.reply_text(f"👑 لوحة المدير\nالمستخدمون: {users}\nالطلبات المعلقة: {pending}\n\nاستخدم /pending لعرض الطلبات.")

async def pending_requests(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        return
    with db() as conn:
        rows = conn.execute(
            "SELECT id,user_id,kind,method,amount FROM requests WHERE status='pending' ORDER BY id LIMIT 20"
        ).fetchall()
    if not rows:
        await update.message.reply_text("لا توجد طلبات معلقة.")
        return
    for row in rows:
        kind = "إيداع" if row["kind"] == "deposit" else "سحب"
        await update.message.reply_text(
            f"#{row['id']} {kind}\nالمستخدم: {row['user_id']}\n"
            f"{row['method']} · {money(row['amount'])}",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("✅ موافقة", callback_data=f"review:approve:{row['id']}"),
                InlineKeyboardButton("❌ رفض", callback_data=f"review:reject:{row['id']}")
            ]])
        )

async def review_request(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query.from_user.id != ADMIN_ID:
        await query.answer("غير مصرح لك.", show_alert=True)
        return
    await query.answer()
    _, decision, raw_id = query.data.split(":")
    request_id = int(raw_id)
    status = "approved" if decision == "approve" else "rejected"
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        row = conn.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
        if row is None:
            await query.edit_message_text("الطلب غير موجود.")
            return
        if row["status"] != "pending":
            await query.edit_message_text(f"تمت معالجة الطلب سابقاً: {row['status']}")
            return
        if status == "approved":
            user = conn.execute("SELECT balance FROM users WHERE user_id=?", (row["user_id"],)).fetchone()
            current = float(user["balance"]) if user else 0
            if row["kind"] == "withdraw" and current < float(row["amount"]):
                await query.edit_message_text("تعذرت الموافقة: رصيد المستخدم لم يعد كافياً.")
                return
            delta = float(row["amount"]) if row["kind"] == "deposit" else -float(row["amount"])
            conn.execute("UPDATE users SET balance=balance+? WHERE user_id=?", (delta, row["user_id"]))
            conn.execute(
                "INSERT INTO ledger(user_id,request_id,action,amount,created_at) VALUES(?,?,?,?,?)",
                (row["user_id"], request_id, row["kind"], row["amount"], now)
            )
        conn.execute("UPDATE requests SET status=?,reviewed_at=? WHERE id=? AND status='pending'",
                     (status, now, request_id))
    kind_ar = "الإيداع" if row["kind"] == "deposit" else "السحب"
    outcome = "تمت الموافقة على" if status == "approved" else "تم رفض"
    await query.edit_message_text(f"تمت معالجة الطلب #{request_id}: {outcome} {kind_ar}.")
    try:
        await context.bot.send_message(
            row["user_id"],
            f"تحديث طلبك #{request_id}: {outcome} {kind_ar}.\n"
            + (f"رصيدك الجديد: {money(float((lambda r: r['balance'])(db().execute('SELECT balance FROM users WHERE user_id=?',(row['user_id'],)).fetchone())))}"
               if status == "approved" and row["kind"] == "deposit" else "")
        )
    except Exception:
        log.exception("Unable to notify user")

async def text_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    txt = update.message.text.strip()
    if await submit_request(update, context):
        return
    if txt == "💰 رصيدي":
        await balance(update, context)
    elif txt == "➕ إيداع":
        await start_flow(update, context, "deposit")
    elif txt == "➖ سحب":
        await start_flow(update, context, "withdraw")
    elif txt == "📋 طلباتي":
        await my_requests(update, context)
    elif txt == "ℹ️ المساعدة":
        await help_text(update, context)
    elif txt == "👑 لوحة المدير":
        await admin_panel(update, context)

def main():
    if not TOKEN:
        raise RuntimeError("ضع BOT_TOKEN في متغيرات البيئة قبل تشغيل البوت.")
    init_db()
    application = Application.builder().token(TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("pending", pending_requests))
    application.add_handler(CallbackQueryHandler(choose_method, pattern=r"^method:"))
    application.add_handler(CallbackQueryHandler(review_request, pattern=r"^review:"))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_router))
    log.info("Bot Al-Malik started")
    application.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
