import asyncio, copy, html, json, logging, os, re, time
from pathlib import Path

from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import (CallbackQuery, InlineKeyboardButton as Btn,
    InlineKeyboardMarkup as Kb, InputMediaAudio, InputMediaDocument,
    InputMediaPhoto, InputMediaVideo, LinkPreviewOptions, Message)

TOKEN = os.environ["BOT_TOKEN"]
OWNER = int(os.environ["OWNER_ID"])
DB = Path(__file__).with_name("tasks.json")
TYPES = ["text", "photo", "video", "document", "other"]
TYPES = ["text", "photo", "video", "document", "other"]
db = json.loads(DB.read_text("utf-8")) if DB.exists() else {}
if "default" in db:  # pichhle version ki tasks.json
    d = db["default"]
    db = {i: {**{k: v for k, v in t.items() if k != "s"}, **(t.get("s") or d)}
          for i, t in db["tasks"].items()}
tasks = db
for t in tasks.values():
    t.pop("buttons", None)
    t.pop("media", None)
waiting = {}   # owner kya type karne wala hai
albums = {}    # (chat, media_group_id) -> messages
queue = asyncio.Queue()  # posts ka order same rehta hai
router = Router()
QUOTE = ["OFF", "ON", "Expandable"]
CAPTIONABLE = {"photo", "video", "document", "audio", "voice", "animation"}
ASK = {
    "new": "Bhejo:\nSOURCE TARGET1 TARGET2 TARGET3\nExample: -1001111111111 -1002222222222",
    "targets": "Naye target IDs bhejo (space se alag).",
    "header": "Header bhejo. Hatane ke liye: off",
    "footer": "Footer bhejo. Hatane ke liye: off",
    "replace": "Format: purana:naya | old2:new2\nHatane ke liye: off",
    "black": "Blacklist words | se alag karke bhejo. Hatane ke liye: off",
}

def save():
    tmp = DB.with_suffix(".tmp")
    tmp.write_text(json.dumps(tasks, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(DB)

def kind(m):
    t = str(getattr(m.content_type, "value", m.content_type))
    return t if t in TYPES else "other"

# ---------- formatting ----------
def transform(t, body, extras=True):
    if t["nocaption"]:
        body = ""
    if t["nolinks"]:
        body = re.sub(r"</?a\b[^>]*>", "", body)
    parts = re.split(r"(<[^>]+>)", body)
    for i in range(0, len(parts), 2):  # sirf text, tags nahi
        for old, new in t["replace"]:
            parts[i] = parts[i].replace(html.escape(old, False), html.escape(new, False))
        if t["nolinks"]:
            parts[i] = re.sub(r"(https?://|www\.|t\.me/)\S+", "", parts[i])
    body = "".join(parts).strip()
    if body:
        if t["bold"]:
            body = f"<b>{body}</b>"
        if t["quote"]:
            body = re.sub(r"</?blockquote[^>]*>", "", body)
            tag = "blockquote expandable" if t["quote"] == 2 else "blockquote"
            body = f"<{tag}>{body}</blockquote>"
    if extras:
        body = "\n\n".join(x for x in (t["header"], body, t["footer"]) if x)
    return body

def changed(t):
    return any(t[k] for k in ("bold", "quote", "nolinks", "nocaption",
                              "header", "footer", "replace"))

def allowed(t, m):
    text = (m.text or m.caption or "").lower()
    return kind(m) in t["types"] and not any(w.lower() in text for w in t["black"])

# ---------- sending ----------
async def retry(fn, *a, **kw):
    while True:
        try:
            return await fn(*a, **kw)
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)

async def send_one(bot, t, m, target):
    ct = str(getattr(m.content_type, "value", m.content_type))
    if changed(t) and m.text:
        out = transform(t, m.html_text)
        if out:
            lp = LinkPreviewOptions(is_disabled=True) if t["nolinks"] else m.link_preview_options
            await retry(bot.send_message, target, out, parse_mode="HTML", link_preview_options=lp)
        return
    extra = {}
    if changed(t) and ct in CAPTIONABLE:
        extra.update(caption=transform(t, m.html_text), parse_mode="HTML")
    await retry(bot.copy_message, target, m.chat.id, m.message_id, **extra)

async def send_album(bot, t, msgs, target):
    if not changed(t):
        return await retry(bot.copy_messages, target, msgs[0].chat.id,
                           [m.message_id for m in msgs])
    # header/footer sirf ek caption par lagega
    main = next((i for i, m in enumerate(msgs) if m.caption), 0)
    media = []
    for i, m in enumerate(msgs):
        kw = {"caption": transform(t, m.html_text, i == main), "parse_mode": "HTML"}
        if m.photo:
            media.append(InputMediaPhoto(media=m.photo[-1].file_id,
                                         has_spoiler=m.has_media_spoiler, **kw))
        elif m.video:
            media.append(InputMediaVideo(media=m.video.file_id,
                                         has_spoiler=m.has_media_spoiler, **kw))
        elif m.audio:
            media.append(InputMediaAudio(media=m.audio.file_id, **kw))
        else:
            media.append(InputMediaDocument(media=m.document.file_id, **kw))
    await retry(bot.send_media_group, target, media)

async def worker(bot):
    while True:
        key, item = await queue.get()
        try:
            if key:  # album ke saare images aane ka wait
                while time.monotonic() - albums[key]["at"] < 2.5:
                    await asyncio.sleep(0.5)
                msgs = sorted(albums.pop(key)["msgs"], key=lambda m: m.message_id)
            else:
                msgs = [item]
            for t in list(tasks.values()):
                if t["source"] != msgs[0].chat.id or not t["active"]:
                    continue
                ok = [m for m in msgs if allowed(t, m)]
                # blacklist word mila to poora album skip
                if not ok or any(w.lower() in (m.caption or "").lower()
                                 for m in msgs for w in t["black"]):
                    continue
                for target in t["targets"]:
                    try:
                        if len(ok) > 1:
                            await send_album(bot, t, ok, target)
                        else:
                            await send_one(bot, t, ok[0], target)
                    except Exception as e:
                        logging.exception("send failed")
                        try:
                            await bot.send_message(OWNER, f"Post nahi gaya → {target}\n{e}")
                        except Exception:
                            pass
                    await asyncio.sleep(1)
        except Exception:
            logging.exception("worker error")

@router.channel_post()
async def on_post(m: Message):
    if not any(t["source"] == m.chat.id and t["active"] for t in tasks.values()):
        return
    if m.media_group_id:
        key = (m.chat.id, m.media_group_id)
        new = key not in albums
        a = albums.setdefault(key, {"msgs": [], "at": 0})
        a["msgs"].append(m)
        a["at"] = time.monotonic()
        if new:
            queue.put_nowait((key, None))
    else:
        queue.put_nowait((None, m))

# ---------- control panel ----------
CAPS = str.maketrans("abcdefghijklmnopqrstuvwxyz", "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀsᴛᴜᴠᴡxʏᴢ")

def b(text, data, style="primary"):
    return Btn(text=text.translate(CAPS), callback_data=data, style=style)

def kb(*rows):
    return Kb(inline_keyboard=list(rows))

def on(v):
    return "✅" if v else "❌"

def home():
    head = f"👋 Welcome boss!\n📍 Total tasks: {len(tasks)}".translate(CAPS)
    text = (f"⚙️ <b>Control Panel</b>\n<blockquote>{head}</blockquote>\n\n"
            + "👇 Niche se option chuno".translate(CAPS))
    rows = [[Btn(text=f"{'✅' if t['active'] else '⏸'} {t['name'][:50]}",
                 callback_data=f"v::{i}", style="primary")] for i, t in tasks.items()]
    rows = [[b("💎 Create Task", "e:new", "success")]] + rows
    return text, kb(*rows, [b("✖️ Cancel", "close", "danger")])

def panel(i):
    t = tasks[i]
    info = (f"📥 Source: {t['source']}\n📤 Targets: {', '.join(map(str, t['targets']))}\n"
            f"🚦 {'Active' if t['active'] else 'Paused'}")
    text = f"📊 <b>{html.escape(t['name'])}</b>\n<blockquote>{info}</blockquote>"
    return text, kb(
        [b("🎯 Targets badlo", f"e:targets:{i}", "success")],
        [b(f"Bold {on(t['bold'])}", f"a:bold:{i}"), b(f"Quote: {QUOTE[t['quote']]}", f"a:quote:{i}")],
        [b(f"Links hatao {on(t['nolinks'])}", f"a:nolinks:{i}"),
         b(f"Caption hatao {on(t['nocaption'])}", f"a:nocaption:{i}")],
        [b("📝 Header", f"e:header:{i}"), b("📝 Footer", f"e:footer:{i}")],
        [b("🔁 Replace", f"e:replace:{i}"), b("🚫 Blacklist", f"e:black:{i}")],
        [b(f"{x} {on(x in t['types'])}", f"f:{x}:{i}") for x in TYPES[:3]],
        [b(f"{x} {on(x in t['types'])}", f"f:{x}:{i}") for x in TYPES[3:]],
        [b("⏸ Pause" if t["active"] else "▶️ Resume", f"a:active:{i}"), b("🗑 Delete", f"d::{i}", "danger")],
        [b("⬅️ Back", "home", "danger")])

async def show(msg, view, edit=True):
    fn = msg.edit_text if edit else msg.answer
    await fn(view[0], reply_markup=view[1], parse_mode="HTML")

@router.message(Command("start", "cancel"), F.from_user.id == OWNER, F.chat.type == "private")
async def start(m: Message):
    waiting.clear()
    await show(m, home(), False)

@router.callback_query(F.from_user.id == OWNER)
async def click(c: CallbackQuery):
    await c.answer()
    cmd, arg, i = (c.data.split(":") + ["", ""])[:3]
    msg = c.message
    waiting.clear()
    if cmd == "close":
        return await msg.delete()
    if cmd == "e" and (arg == "new" or i in tasks):
        waiting.update(what=arg, id=i)
        return await msg.answer(ASK[arg], reply_markup=kb([b("✖️ Cancel", "close", "danger")]))
    if i not in tasks:
        return await show(msg, home())
    t = tasks[i]
    if cmd == "d":
        return await show(msg, ("Pakka delete karna hai?",
                                kb([b("Haan", f"x::{i}", "danger"), b("Nahi", f"v::{i}")])))
    if cmd == "x":
        del tasks[i]
        save()
        return await show(msg, home())
    if cmd == "a":
        t[arg] = (t[arg] + 1) % 3 if arg == "quote" else not t[arg]
    if cmd == "f":
        t["types"] = list(set(t["types"]) ^ {arg})
    save()
    await show(msg, panel(i))

async def check(bot, ref):
    chat = await bot.get_chat(int(ref) if ref.lstrip("-").isdigit() else ref)
    me = await bot.get_chat_member(chat.id, bot.id)
    if me.status != "administrator":
        raise ValueError(f"{chat.title} me bot admin nahi hai")
    return chat

@router.message(F.text, F.from_user.id == OWNER, F.chat.type == "private")
async def typed(m: Message, bot: Bot):
    what, i = waiting.get("what"), waiting.get("id")
    if not what:
        return await m.answer("/start dabao")
    val = m.text.strip()
    off = val.lower() == "off"
    try:
        if what == "new":
            chats = [await check(bot, x) for x in val.split()]
            if len(chats) < 2 or chats[0].id in [x.id for x in chats[1:]]:
                raise ValueError("1 source aur kam se kam 1 alag target chahiye")
            i = str(time.time_ns())
            tasks[i] = dict(
                name=f"{chats[0].title} → {', '.join(x.title for x in chats[1:])}",
                source=chats[0].id, targets=[x.id for x in chats[1:]], active=True,
                bold=False, quote=0, nolinks=False, nocaption=False,
                header="", footer="", replace=[], black=[], types=TYPES[:])
        elif what == "targets":
            ids = [(await check(bot, x)).id for x in val.split()]
            if tasks[i]["source"] in ids:
                raise ValueError("Source ko target nahi bana sakte")
            tasks[i]["targets"] = ids
        elif what in ("header", "footer"):
            tasks[i][what] = "" if off else m.html_text
        elif what == "replace":
            tasks[i][what] = [] if off else [
                [p.strip() for p in r.split(":", 1)] for r in val.split("|")
                if ":" in r and r.split(":", 1)[0].strip()]
        elif what == "black":
            tasks[i][what] = [] if off else [w.strip() for w in val.split("|") if w.strip()]
    except Exception as e:
        return await m.answer(f"❌ {e}\nDobara bhejo ya /cancel", parse_mode=None)
    waiting.clear()
    save()
    await show(m, panel(i), False)

async def main():
    logging.basicConfig(level=logging.INFO)
    bot = Bot(TOKEN)
    dp = Dispatcher()
    dp.include_router(router)
    job = asyncio.create_task(worker(bot))
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
