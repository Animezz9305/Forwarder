import asyncio, copy, html, json, logging, os, re, time, unicodedata
from pathlib import Path

from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import (CallbackQuery, FSInputFile, InlineKeyboardButton as Btn,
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
    pass
DEFAULT = dict(bold=False, quote=0, nolinks=False, nocaption=False, nouser=False,
    noemoji=False, nodup=False, template="", header="", footer="", suffix="",
    linkbot="", remove=[], replace=[], black=[], symbols="", repuser="", maxmb=0, ext=[],
    types=TYPES, seen=[])
for t in tasks.values():
    for k, v in DEFAULT.items():
        t.setdefault(k, list(v) if isinstance(v, list) else v)
BANNER = Path(__file__).with_name("banner.jpg")
waiting = {}   # owner kya type karne wala hai
albums = {}    # (chat, media_group_id) -> messages
queue = asyncio.Queue()  # posts ka order same rehta hai
router = Router()
QUOTE = ["OFF", "ON", "Expandable"]
CAPTIONABLE = {"photo", "video", "document", "audio", "voice", "animation"}
ASK = {  # key: (title, kya karta hai)
    "template": ("📝 CAPTION", "Naya caption bhejo. {caption} = purana caption, {filename}, {size}\nExample: <b>{caption}</b>"),
    "remove": ("✂️ REMOVE WORDS", "Ye words hata diye jayenge. Format: word1 | word2"),
    "replace": ("🔁 REPLACE WORDS", "Format: Old:New | Old2:New2\nExample: day:night | You:Me"),
    "black": ("🚫 BLACKLIST", "In words wali post forward nahi hogi. Format: word1 | word2"),
    "symbols": ("🔣 SYMBOLS", "Jo symbols hatane hain wo bhejo. Example: #*~"),
    "suffix": ("➕ SUFFIX", "Caption ke aakhir me judne wala text bhejo."),
    "maxmb": ("📏 SIZE LIMIT", "Max file size MB me bhejo. Is se badi file skip hogi. 0 = no limit"),
    "ext": ("📁 EXTENSIONS", "In extensions ki files skip hongi. Format: zip | exe | apk"),
    "linkbot": ("🤖 LINK BOT", "t.me/XYZbot?start=... wale links me is bot ka username lagega. Example: @Diyaexclusivebot"),
    "repuser": ("👤 REP USERNAME", "Har @username ki jagah lagane wala username bhejo. Example: @mychannel"),
}
def save():
    tmp = DB.with_suffix(".tmp")
    tmp.write_text(json.dumps(tasks, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(DB)

def kind(m):
    t = str(getattr(m.content_type, "value", m.content_type))
    return t if t in TYPES else "other"

# ---------- formatting ----------
EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]+")

def file_of(m):
    return m.document or m.video or m.audio or m.animation or m.voice

LINK = re.compile(r"((?:t|telegram)\.me/)\w+(?=\?start=)", re.I)

def relink(t, s):  # sirf bot username badle, start code wahi rahe
    return LINK.sub(lambda x: x[1] + t["linkbot"], s) if t["linkbot"] else s

def for_target(t, target):  # is channel ka apna link bot ho to wahi
    own = (t.get("linkbots") or {}).get(str(target))
    return {**t, "linkbot": own} if own else t

def link_menu(i):
    t = tasks[i]
    own = t.get("linkbots") or {}
    names = t.get("tgt") or [str(x) for x in t["targets"]]
    rows = [[b(f"🌐 Sab Channel: {t['linkbot'] or 'off'}", f"s:linkbot:{i}")]]
    for n, (name, x) in enumerate(zip(names, t["targets"])):
        label = f"📤 {name[:25]}: {own.get(str(x)) or 'default'}"
        rows.append([Btn(text=label, callback_data=f"lt:{n}:{i}")])  # naam jaisa hai waisa
    return (head("🤖 Link Bot") + ui("Har channel ka alag bot username laga sakte ho. Jisme alag set nahi, usme Sab Channel wala lagega."),
            kb(*rows, [b("🔙 𝐁𝐀𝐂𝐊", f"v::{i}")]))

def buttons(t, m):  # post ke URL buttons bhi saath jayein
    kbd = getattr(m.reply_markup, "inline_keyboard", None) or []
    rows = [[Btn(text=x.text, url=relink(t, x.url)) for x in row if x.url] for row in kbd]
    rows = [r for r in rows if r]
    return Kb(inline_keyboard=rows) if rows else None

def transform(t, body, m=None, extras=True):
    if t["nocaption"]:
        body = ""
    if t["nolinks"]:
        body = re.sub(r"</?a\b[^>]*>", "", body)
    if t["noemoji"]:
        body = re.sub(r"</?tg-emoji[^>]*>", "", body)
    parts = re.split(r"(<[^>]+>)", body)
    for i in range(0, len(parts), 2):  # sirf text, tags nahi
        s = html.unescape(parts[i])
        for old, new in t["replace"]:
            s = s.replace(old, new)
        for w in t["remove"]:
            s = s.replace(w, "")
        if t["nolinks"]:
            s = re.sub(r"(https?://|www\.|t\.me/)\S+", "", s)
        if t["repuser"]:
            s = re.sub(r"@\w{4,}", lambda _: t["repuser"], s)
        elif t["nouser"]:
            s = re.sub(r"@\w{4,}", "", s)
        if t["noemoji"]:
            s = EMOJI.sub("", s)
        s = s.translate(str.maketrans("", "", t["symbols"]))
        parts[i] = html.escape(s, False)
    body = "".join(parts).strip()
    if extras and t["template"]:
        f = file_of(m) if m else None
        size = f"{(f.file_size or 0) / 1048576:.1f} MB" if f else ""
        name = html.escape(getattr(f, "file_name", None) or "")
        body = (t["template"].replace("<spoiler>", "<tg-spoiler>").replace("</spoiler>", "</tg-spoiler>")
                .replace("{filename}", name).replace("{size}", size).replace("{caption}", body))
    if body:
        if t["bold"]:
            body = f"<b>{body}</b>"
        if t["quote"]:
            body = re.sub(r"</?blockquote[^>]*>", "", body)
            tag = "blockquote expandable" if t["quote"] == 2 else "blockquote"
            body = f"<{tag}>{body}</blockquote>"
    if extras:
        body = "\n\n".join(x for x in (t["header"], body, t["footer"], html.escape(t["suffix"])) if x)
    return relink(t, body)

def changed(t):
    return any(t[k] for k in ("bold", "quote", "nolinks", "nocaption", "nouser", "noemoji",
        "template", "header", "footer", "suffix", "remove", "replace", "symbols", "repuser", "linkbot"))

def uid(m):
    f = m.photo[-1] if m.photo else file_of(m) or m.sticker
    return f.file_unique_id if f else str(m.text or m.message_id)

def allowed(t, m):
    text = (m.text or m.caption or "").lower()
    f = file_of(m)
    if f and t["maxmb"] and (f.file_size or 0) > t["maxmb"] * 1048576:
        return False
    name = (getattr(f, "file_name", None) or "").lower()
    if any(name.endswith("." + x) for x in t["ext"]):
        return False
    if t["nodup"] and uid(m) in t["seen"]:
        return False
    return kind(m) in t["types"] and not any(w.lower() in text for w in t["black"])

# ---------- font: small caps + bold ----------
CAPS = str.maketrans("abcdefghijklmnopqrstuvwxyz", "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀsᴛᴜᴠᴡxʏᴢ")
KEEP = re.compile(r"(<code>.*?</code>|<pre>.*?</pre>|<[^>]+>|&#?\w+;|\{\w+\}|@\w+|https?://\S+|/\w+)", re.S)

def sc(text):  # small caps, tags/ID/variables ko chhod kar
    parts = KEEP.split(text)
    parts[::2] = [p.translate(CAPS) for p in parts[::2]]
    return "".join(parts)

def ui(text):
    return f"<b>{sc(text)}</b>"

def head(title):
    return f"<blockquote><b>{sc(title)}</b></blockquote>\n\n"

NEW = (head("➕ Create Task") + ui("📝 Send message in format:") + "\n<code>[SOURCE ID] [TARGET ID]</code>\n"
       + ui("10 target tak: aage aur ID likho") + "\n\n" + ui("🎟 Example:")
       + " <code>-10012345678 -1009876542</code>\n\n<blockquote>⏳ ᴛɪᴍᴇᴏᴜᴛ ɪɴ 2ᴍɪɴ</blockquote>")

# ---------- dikkat batana ----------
told = {}  # same dikkat baar baar na bheje

def explain(e):
    s = str(e).lower()
    for keys, msg in (
        (("chat not found", "not a member", "kicked", "member list is inaccessible"),
         "Bot channel me nahi hai ya ID galat hai. Bot ko channel me admin banao."),
        (("not enough rights", "need administrator", "admin_required", "have no rights"),
         "Bot ke paas permission nahi. Admin banao aur 'Post Messages' ON karo."),
        (("can't be copied", "protected", "forwards_restricted"),
         "Is post/channel par copy karna band hai (Restrict saving content)."),
        (("too long",), "Text/caption Telegram ki limit se lamba hai. Header, footer ya template chhota karo."),
        (("parse entities",), "HTML tag galat hai. Caption, header aur footer ke tags check karo."),
        (("message to copy not found",), "Source post delete ho chuki hai."),
    ):
        if any(k in s for k in keys):
            return msg
    return str(e)[:300]

async def tell(bot, text):
    if time.monotonic() - told.get(text, -9999) < 600:
        return
    told[text] = time.monotonic()
    try:
        await bot.send_message(OWNER, ui(html.escape(f"⚠️ {text}")), parse_mode="HTML")
    except Exception:
        logging.exception("owner ko message nahi gaya")

async def problems(bot, t):
    found = []
    for role, chat_id in [("Source", t["source"])] + [("Target", x) for x in t["targets"]]:
        try:
            chat = await bot.get_chat(chat_id)
            me = await bot.get_chat_member(chat_id, bot.id)
            if me.status != "administrator":
                found.append(f"{role} '{chat.title}': bot admin nahi hai")
            elif role == "Target" and me.can_post_messages is False:
                found.append(f"{role} '{chat.title}': 'Post Messages' permission OFF hai")
        except Exception as e:
            found.append(f"{role} {chat_id}: {explain(e)}")
    return found

@router.my_chat_member()
async def rights_changed(event, bot: Bot):
    for t in list(tasks.values()):
        if event.chat.id in [t["source"], *t["targets"]]:
            me = event.new_chat_member
            if me.status != "administrator":
                await tell(bot, f"'{event.chat.title}' me bot ab admin nahi hai. Task ruk sakta hai: {t['name']}")
            elif event.chat.id in t["targets"] and me.can_post_messages is False:
                await tell(bot, f"'{event.chat.title}' me 'Post Messages' permission OFF ho gayi.")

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
        out = transform(t, m.html_text, m)
        if out:
            lp = LinkPreviewOptions(is_disabled=True) if t["nolinks"] else m.link_preview_options
            await retry(bot.send_message, target, out, parse_mode="HTML", link_preview_options=lp, reply_markup=buttons(t, m))
        return
    extra = {"reply_markup": buttons(t, m)}
    if changed(t) and ct in CAPTIONABLE:
        extra.update(caption=transform(t, m.html_text, m), parse_mode="HTML")
    await retry(bot.copy_message, target, m.chat.id, m.message_id, **extra)

async def send_album(bot, t, msgs, target):
    if not changed(t):
        return await retry(bot.copy_messages, target, msgs[0].chat.id,
                           [m.message_id for m in msgs])
    # header/footer sirf ek caption par lagega
    main = next((i for i, m in enumerate(msgs) if m.caption), 0)
    media = []
    for i, m in enumerate(msgs):
        kw = {"caption": transform(t, m.html_text, m, i == main or bool(m.caption)), "parse_mode": "HTML"}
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
                if t["source"] != msgs[0].chat.id or not t["active"] or (t.get("drip") or {}).get("on"):
                    continue
                ok = [m for m in msgs if allowed(t, m)]
                # blacklist word mila to poora album skip
                if not ok or any(w.lower() in (m.caption or "").lower()
                                 for m in msgs for w in t["black"]):
                    continue
                for target in t["targets"]:
                    s = for_target(t, target)
                    try:
                        if len(ok) > 1:
                            await send_album(bot, s, ok, target)
                        else:
                            await send_one(bot, s, ok[0], target)
                    except Exception as e:
                        logging.exception("send failed")
                        await tell(bot, f"Post nahi gayi\nTask: {t['name']}\nTarget: {target}\nWajah: {explain(e)}")
                    else:
                        if t["nodup"]:
                            t["seen"] = (t["seen"] + [uid(m) for m in ok])[-500:]
                            save()
                    await asyncio.sleep(1)
        except Exception:
            logging.exception("worker error")
            await tell(bot, "Bot me error aaya, ek post chhoot gayi. Terminal ka log check karo.")

# ---------- auto post (timer) ----------
def drip_of(t):
    if not t.get("drip"):
        t["drip"] = {"on": False, "every": 3600, "cursor": 0, "next": 0}
    return t["drip"]

WORD = "Here is your link"

def plain(s):  # 𝐇𝐞𝐫𝐞 aur Here ko same mane
    return " ".join(unicodedata.normalize("NFKC", s or "").lower().split())

def span(sec):
    return f"{sec // 3600}h {sec % 3600 // 60}m" if sec >= 3600 else f"{sec // 60}m"

async def peek(bot, source, mid):  # post padhne ke liye owner chat me forward
    try:
        return await retry(bot.forward_message, OWNER, source, mid, disable_notification=True)
    except Exception as e:
        s = str(e).lower()
        if any(x in s for x in ("to forward not found", "can't be forwarded", "message_id_invalid")):
            return None  # delete hui ya service post
        raise

async def drip_once(bot, t):
    d, source, last = drip_of(t), t["source"], t.get("last", 0)
    if (await bot.get_chat(source)).has_protected_content:
        raise ValueError("Source channel me 'Restrict saving content' ON hai")
    mid, misses = d["cursor"], 0
    while misses < 30 or mid < last:
        mid += 1
        m = await peek(bot, source, mid)
        if m is None:
            misses += 1
            continue
        msgs = [m]
        try:
            while m.media_group_id and len(msgs) < 10:
                n = await peek(bot, source, mid + 1)
                if n is None:
                    break
                if n.media_group_id != m.media_group_id:
                    await bot.delete_message(OWNER, n.message_id)
                    break
                msgs.append(n)
                mid += 1
            word = plain(d.get("word", WORD))
            found = not word or any(word in plain(x.text or x.caption) for x in msgs)
            ok = [x for x in msgs if allowed(t, x)] if found else []
            if not ok:  # filter wali post chhod kar agli dekho
                d["cursor"], misses = mid, 0
                continue
            sent = 0
            for target in t["targets"]:
                s = for_target(t, target)
                try:
                    if len(ok) > 1:
                        await send_album(bot, s, ok, target)
                    else:
                        await send_one(bot, s, ok[0], target)
                    sent += 1
                except Exception as e:
                    await tell(bot, f"Auto post nahi gayi\nTask: {t['name']}\nTarget: {target}\nWajah: {explain(e)}")
            if sent:
                d["cursor"] = mid
                t["seen"] = (t["seen"] + [uid(x) for x in ok])[-500:]
            return
        finally:
            for x in msgs:
                try:
                    await bot.delete_message(OWNER, x.message_id)
                except Exception:
                    pass
    d["cursor"] = max(d["cursor"], min(mid, last))

async def dripper(bot):
    while True:
        for t in list(tasks.values()):
            d = t.get("drip")
            if not (d and d["on"] and t["active"] and time.time() >= d["next"]):
                continue
            d["next"] = time.time() + d["every"]
            try:
                await drip_once(bot, t)
            except Exception as e:
                logging.exception("auto post failed")
                await tell(bot, f"Auto post ruk rahi hai\nTask: {t['name']}\nWajah: {explain(e)}")
            save()
        await asyncio.sleep(10)

def drip_menu(i):
    d = drip_of(tasks[i])
    text = (head("⏱ Auto Post") + ui("Source channel ki post mujhe forward karo, uske neeche wali posts ek-ek karke jayengi.")
            + f"\n\n{ui('Status:')} {'✅ ON' if d['on'] else '❌ OFF'}\n{ui('Time:')} {span(d['every'])}\n"
            + f"{ui('Detect word:')} <code>{html.escape(d.get('word', WORD) or 'OFF (sab post)')}</code>\n"
            + f"{ui('Aakhri bheji post ID:')} <code>{d['cursor'] or '-'}</code>")
    return text, kb(
        [b("📌 Set Start Post", f"ds::{i}")],
        [b("🔎 Detect Word", f"dw::{i}")],
        [b("⏰ Set Time", f"dt::{i}"), b("⏹ Stop" if d["on"] else "▶️ Start", f"da::{i}")],
        [b("🔙 𝐁𝐀𝐂𝐊", f"v::{i}")])

@router.message(F.forward_origin, F.from_user.id == OWNER, F.chat.type == "private")
async def forwarded(m: Message):
    o = m.forward_origin
    chat = getattr(o, "chat", None)
    found = [i for i, t in tasks.items() if chat and t["source"] == chat.id]
    if waiting.get("what") == "drip":
        found = [i for i in found if i == waiting["id"]]
    if not found:
        return await m.answer(ui("❌ Ye post kisi task ke source channel ki nahi hai."), parse_mode="HTML")
    waiting.clear()
    for i in found:
        d = drip_of(tasks[i])
        album = m.media_group_id and d.get("album") == m.media_group_id
        d["cursor"] = max(d["cursor"], o.message_id) if album else o.message_id
        d.update(on=True, next=time.time() + 5, album=m.media_group_id)
    save()
    if not album:
        await show(m, drip_menu(found[0]), False)

@router.channel_post()
async def on_post(m: Message):
    mine = [t for t in tasks.values() if t["source"] == m.chat.id]
    for t in mine:
        t["last"] = max(t.get("last", 0), m.message_id)
    if mine:
        save()
    if not any(t["active"] and not (t.get("drip") or {}).get("on") for t in mine):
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

# ---------- menu (video jaisa) ----------
MONO = str.maketrans({chr(65 + i): chr(0x1D670 + i) for i in range(26)})

def font(text):  # sabhi buttons ka ek jaisa font
    text = unicodedata.normalize("NFKC", text)
    if "BACK" in text or "CANCEL" in text:
        return text.translate(MONO)
    return text.lower().translate(CAPS)

def b(text, data, style=None):
    return Btn(text=font(text), callback_data=data, style=style)

def kb(*rows):
    return Kb(inline_keyboard=list(rows))

def settings():
    return head("⚙️ Settings Menu") + ui("Niche se option chuno"), kb([b("📋 ʟɪᴠᴇ ꜰᴡᴅ ᴛᴀsᴋs", "tasks")], [b("✖️ ᴄʟᴏsᴇ", "close")])

def task_list():
    rows = [[Btn(text=t["name"][:60], callback_data=f"v::{i}")] for i, t in tasks.items()]
    return head("📋 Your Tasks") + ui("Task chuno ya naya banao"), kb(*rows, [b("➕ ᴄʀᴇᴀᴛᴇ ᴛᴀsᴋ ➕", "new")], [b("🔙 𝐁𝐀𝐂𝐊", "home")])

def panel(i):
    t = tasks[i]
    src = t.get("src", "")
    tgt = t.get("tgt") or [""] * len(t["targets"])
    targets = ", ".join(f"{html.escape(n[:40])} (<code>{x}</code>)" for n, x in zip(tgt, t["targets"]))
    text = (f"📊 <b>Task Details:</b> {html.escape(t['name'][:150])}\n\n"
            f"📥 <b>Source:</b> {html.escape(src[:60])} (<code>{t['source']}</code>)\n"
            f"📤 <b>Target:</b> {targets}\n"
            f"🚦 <b>Status:</b> {'✅ Active' if t['active'] else '⏸ Paused'}")
    s = lambda label, key: b(label, f"s:{key}:{i}")
    return text, kb(
        [s("📝 Caption", "template"), b("🎨 HTML", f"html::{i}")],
        [b("🔘 Toggles", f"tg::{i}"), b("🎛 Filters", f"fl::{i}")],
        [s("✂️ Remove Words", "remove"), s("🔁 Replace Words", "replace")],
        [s("🚫 Blacklist", "black"), s("🔣 Symbols", "symbols")],
        [s("➕ Suffix", "suffix"), s("📏 Size Limit", "maxmb")],
        [s("📁 Extensions", "ext"), s("👤 Rep Username", "repuser")],
        [b("➕ Add Target", f"at::{i}", "success"), b("➖ Delete Target", f"rt::{i}", "danger")],
        [b("🤖 Link Bot", f"lb::{i}")],
        [b("⏱ Auto Post", f"dm::{i}", "success")],
        [b("🩺 Check Task", f"chk::{i}")],
        [b("⏸ ᴘᴀᴜsᴇ ᴛᴀsᴋ" if t["active"] else "▶️ ʀᴇsᴜᴍᴇ ᴛᴀsᴋ", f"a:active:{i}"), b("🗑 ᴅᴇʟᴇᴛᴇ ᴛᴀsᴋ", f"d::{i}")],
        [b("🔙 𝐁𝐀𝐂𝐊 𝐓𝐎 𝐌𝐄𝐍𝐔", "tasks")])

def toggles(i):
    t = tasks[i]
    items = [("👤 Remove Username", "nouser"), ("🔗 Remove Links", "nolinks"), ("😀 Remove Emoji", "noemoji"),
             ("♻️ Skip Duplicate", "nodup"), ("🅱️ Bold", "bold"), ("🗑 Remove Caption", "nocaption")]
    rows = [[b(n, f"a:{k}:{i}"), b("✅" if t[k] else "❌", f"a:{k}:{i}")] for n, k in items]
    q = f"a:quote:{i}"
    rows.append([b("❝ Quote", q), b(["❌", "✅", "✅ Expandable"][t["quote"]], q)])
    return head("🔘 Toggles") + ui(html.escape(t["name"][:150])), kb(*rows, [b("🔙 𝐁𝐀𝐂𝐊", f"v::{i}")])

def filters_menu(i):
    t = tasks[i]
    rows = [[b(x.title(), f"f:{x}:{i}"), b("✅" if x in t["types"] else "❌", f"f:{x}:{i}")] for x in TYPES]
    return head("🎛 Filters") + ui("✅ wali post forward hogi"), kb(*rows, [b("🔙 𝐁𝐀𝐂𝐊", f"v::{i}")])

def code(*lines):
    return "\n".join(f"• <code>{html.escape(x)}</code>" for x in lines)

HTML_HELP = ("<blockquote><b><u>🎨 HTML TAGS STYLING</u></b></blockquote>\n\n"
    "<b><i>You can use the following HTML tags to format your caption:</i></b>\n\n"
    "<blockquote><b><u>🪧 SUPPORTED FORMATTING:</u></b></blockquote>\n"
    + code("<b>Bold</b>", "<i>Italic</i>", "<u>Underline</u>", "<code>Monospace</code>", "<s>Strike</s>",
           "<blockquote>Blockquote</blockquote>", "<spoiler>Spoiler</spoiler>", "<pre>Pre</pre>",
           "<a href='Add link'>Text</a>", "<a href='Add link'>{caption}</a>")
    + "\n\n<blockquote><b><u>📌 𝐄𝐗𝐀𝐌𝐏𝐋𝐄𝐒:</u></b></blockquote>\n<code>"
    + html.escape("<b>{filename}</b>\n<i>Join: <a href='https://t.me/yourchannel'>Click Here</a></i>\n<code>{size}</code>")
    + "</code>")

def value_of(t, key):
    v = t[key]
    if key == "replace":
        return " | ".join(":".join(x) for x in v)
    return " | ".join(v) if isinstance(v, list) else str(v or "")

def setting(i, key):
    title, desc = ASK[key]
    emoji, name = title.split(" ", 1)
    name = name.title()
    if key == "template":
        body = (ui("You can set your custom caption here using below variables.") + "\n\n"
                "<blockquote expandable><b>📚 ᴠᴀʀɪᴀʙʟᴇs:</b>\n<code>{caption}</code> - Original caption\n"
                "<code>{filename}</code> - File name\n<code>{size}</code> - File size</blockquote>")
        title = "📝 Caption Settings"
    else:
        body, title = ui(html.escape(desc)), f"{emoji} {name} Settings"
    short = sc(name)
    return head(title) + body, kb(
        [b(f"✏️ ᴇᴅɪᴛ {short}", f"e:{key}:{i}")],
        [b(f"📋 sʜᴏᴡ {short}", f"w:{key}:{i}"), b(f"🗑 ᴅᴇʟᴇᴛᴇ {short}", f"c:{key}:{i}")],
        [b("🔙 𝐁𝐀𝐂𝐊", f"v::{i}")])

async def show(msg, view, edit=True):
    text, markup = view
    if BANNER.exists():
        if edit and msg.photo:
            return await msg.edit_caption(caption=text, reply_markup=markup, parse_mode="HTML")
        return await msg.answer_photo(FSInputFile(BANNER), caption=text, reply_markup=markup, parse_mode="HTML")
    fn = msg.edit_text if edit else msg.answer
    await fn(text, reply_markup=markup, parse_mode="HTML")

def ask(what, i):
    waiting.update(what=what, id=i, until=time.monotonic() + 120)

CANCEL = kb([b("❌ 𝐂𝐀𝐍𝐂𝐄𝐋", "tasks", "danger")])

@router.message(Command("start", "cancel"), F.from_user.id == OWNER, F.chat.type == "private")
async def start(m: Message):
    waiting.clear()
    await show(m, settings(), False)

@router.callback_query(F.from_user.id == OWNER)
async def click(c: CallbackQuery, bot: Bot):
    await c.answer()
    cmd, arg, i = (c.data.split(":") + ["", ""])[:3]
    msg = c.message
    waiting.clear()
    if cmd == "close":
        return await msg.delete()
    if cmd == "home":
        return await show(msg, settings())
    if cmd == "new":
        ask("new", None)
        return await show(msg, (NEW, CANCEL))
    if i not in tasks:
        return await show(msg, task_list())
    t = tasks[i]
    if cmd == "lb":
        return await show(msg, link_menu(i))
    if cmd == "lt":
        ask("lt", i)
        waiting["target"] = str(t["targets"][int(arg)])
        return await show(msg, (head("🤖 Link Bot") + ui("Is channel ke liye bot username bhejo. Default par wapas: off"), CANCEL))
    if cmd == "at":
        ask("addt", i)
        return await show(msg, (head("➕ Add Target") + ui("Naye target channel ki ID bhejo. Ek se zyada ho to space dekar. Bot ko pehle us channel me admin banao."), CANCEL))
    if cmd in ("rt", "rc", "ry"):
        names = t.get("tgt") or [str(x) for x in t["targets"]]
        if cmd == "rt":
            rows = [[Btn(text=f"🗑 {n[:40]}", callback_data=f"rc:{x}:{i}")] for n, x in zip(names, t["targets"])]
            return await show(msg, (head("➖ Delete Target") + ui("Jis channel ko hatana hai use dabao."),
                                    kb(*rows, [b("🔙 𝐁𝐀𝐂𝐊", f"v::{i}")])))
        target = int(arg)
        if target not in t["targets"]:
            return await show(msg, panel(i))
        if len(t["targets"]) == 1:
            return await msg.answer(ui("❌ Aakhri target hai. Poora task hatana ho to Delete Task dabao."), parse_mode="HTML")
        n = t["targets"].index(target)
        if cmd == "rc":
            return await show(msg, (head("➖ Delete Target") + ui(html.escape(f"{names[n]} ko hata du?")),
                                    kb([b("Haan", f"ry:{target}:{i}", "danger"), b("Nahi", f"rt::{i}")])))
        t["targets"] = [x for x in t["targets"] if x != target]
        t["tgt"] = names[:n] + names[n + 1:]
        (t.get("linkbots") or {}).pop(str(target), None)
        t["name"] = f"{t['name'].split(' ➜ ')[0]} ➜ {', '.join(t['tgt'])}"
        save()
        return await show(msg, panel(i))
    if cmd == "dm":
        return await show(msg, drip_menu(i))
    if cmd == "ds":
        ask("drip", i)
        return await show(msg, (head("📌 Start Post") + ui("Source channel ki wo post forward karo jiske neeche se bhejna hai."), CANCEL))
    if cmd == "dt":
        ask("every", i)
        return await show(msg, (head("⏰ Set Time") + ui("Kitne time me ek post? Bhejo: 30m, 1h, 6h, 1d"), CANCEL))
    if cmd == "dw":
        ask("word", i)
        return await show(msg, (head("🔎 Detect Word") + ui("Jis post me ye likha hoga wahi jayegi. Word bhejo, ya sab post ke liye: off"), CANCEL))
    if cmd == "da":
        d = drip_of(t)
        if not d["on"] and not d["cursor"]:
            return await msg.answer(ui("❌ Pehle Set Start Post karo."), parse_mode="HTML")
        d.update(on=not d["on"], next=0)
        save()
        return await show(msg, drip_menu(i))
    if cmd == "chk":
        found = await problems(bot, t)
        text = "\n".join("❌ " + x for x in found) or "✅ Sab theek hai, bot sabhi channels me admin hai."
        return await msg.answer(ui(html.escape(text)), parse_mode="HTML")
    if cmd == "html":
        return await show(msg, (HTML_HELP, kb([b("🔙 𝐁𝐀𝐂𝐊", f"v::{i}")])))
    if cmd == "tg":
        return await show(msg, toggles(i))
    if cmd == "fl":
        return await show(msg, filters_menu(i))
    if cmd == "s":
        return await show(msg, setting(i, arg))
    if cmd == "w":
        now = html.escape(value_of(t, arg)[:3000]) or "-"
        return await msg.answer(head("📋 Abhi Set Hai") + f"<code>{now}</code>", parse_mode="HTML")
    if cmd == "e":
        ask(arg, i)
        text = head(ASK[arg][0]) + ui(html.escape(ASK[arg][1])) + "\n\n<blockquote>⏳ ᴛɪᴍᴇᴏᴜᴛ ɪɴ 2ᴍɪɴ</blockquote>"
        return await show(msg, (text, CANCEL))
    if cmd == "d":
        return await show(msg, (head("🗑 Delete Task") + ui("Pakka delete karna hai?"),
                                kb([b("Haan", f"x::{i}", "danger"), b("Nahi", f"v::{i}")])))
    if cmd == "x":
        del tasks[i]
        save()
        return await show(msg, task_list())
    if cmd == "c":
        t[arg] = type(DEFAULT[arg])()
        save()
        return await show(msg, setting(i, arg))
    if cmd == "a":
        t[arg] = (t[arg] + 1) % 3 if arg == "quote" else not t[arg]
    if cmd == "f":
        t["types"] = list(set(t["types"]) ^ {arg})
    save()
    view = filters_menu if cmd == "f" else toggles if cmd == "a" and arg != "active" else panel
    await show(msg, view(i))

async def check(bot, ref):
    chat = await bot.get_chat(int(ref) if ref.lstrip("-").isdigit() else ref)
    me = await bot.get_chat_member(chat.id, bot.id)
    if me.status != "administrator":
        raise ValueError(f"{chat.title} me bot admin nahi hai")
    return chat

@router.message(Command("start"), F.chat.type == "private", F.from_user.id != OWNER)
async def stranger(m: Message):
    await m.answer(ui(f"Ye private bot hai. Aapki ID: <code>{m.from_user.id}</code>\nAgar bot aapka hai to OWNER_ID me yahi ID daalo."), parse_mode="HTML")

@router.message(F.text, F.from_user.id == OWNER, F.chat.type == "private")
async def typed(m: Message, bot: Bot):
    if not waiting or time.monotonic() > waiting["until"]:
        waiting.clear()
        return await m.answer(ui("⏳ Time khatam ya kuch pucha nahi gaya. /start dabao"), parse_mode="HTML")
    what, i, val = waiting["what"], waiting["id"], m.text.strip()
    words = [w.strip() for w in val.split("|") if w.strip()]
    try:
        if what == "new":
            chats = []
            for x in val.split():
                try:
                    chats.append(await check(bot, x))
                except Exception as e:
                    raise ValueError(f"{x}: {explain(e)}")
            ids = [x.id for x in chats[1:]]
            for chat in chats[1:]:
                me = await bot.get_chat_member(chat.id, bot.id)
                if me.can_post_messages is False:
                    raise ValueError(f"{chat.title} me 'Post Messages' permission ON karo")
            if not ids or len(ids) > 10 or chats[0].id in ids:
                raise ValueError("1 source aur 1 se 10 alag target chahiye")
            if any(t["source"] == chats[0].id and set(t["targets"]) & set(ids) for t in tasks.values()):
                raise ValueError("Duplicate Task! Ye source → target pehle se hai")
            i = str(time.time_ns())
            tasks[i] = {k: list(v) if isinstance(v, list) else v for k, v in DEFAULT.items()}
            tasks[i].update(name=f"{chats[0].title} ➜ {', '.join(x.title for x in chats[1:])}",
                            source=chats[0].id, targets=ids, active=True,
                            src=chats[0].title, tgt=[x.title for x in chats[1:]])
        elif what == "every":
            x = re.fullmatch(r"(\d+)\s*([mhd])", val.lower())
            if not x or not int(x[1]):
                raise ValueError("Aise bhejo: 30m, 1h ya 1d")
            drip_of(tasks[i]).update(every=int(x[1]) * {"m": 60, "h": 3600, "d": 86400}[x[2]], next=0)
        elif what == "word":
            drip_of(tasks[i])["word"] = "" if val.lower() == "off" else val
        elif what == "drip":
            raise ValueError("Text nahi, source channel ki post forward karo")
        elif what == "lt":
            name = val.lstrip("@")
            own = tasks[i].setdefault("linkbots", {})
            if val.lower() == "off":
                own.pop(waiting["target"], None)
            elif re.fullmatch(r"\w{2,29}bot", name, re.I):
                own[waiting["target"]] = name
            else:
                raise ValueError("Bot ka username bhejo, jaise @Diyaexclusivebot")
        elif what == "addt":
            t = tasks[i]
            new = {}
            for x in val.split():
                try:
                    chat = await check(bot, x)
                    me = await bot.get_chat_member(chat.id, bot.id)
                except Exception as e:
                    raise ValueError(f"{x}: {explain(e)}")
                if me.can_post_messages is False:
                    raise ValueError(f"{chat.title} me 'Post Messages' permission ON karo")
                if chat.id == t["source"] or chat.id in t["targets"]:
                    raise ValueError(f"{chat.title} is task me pehle se hai")
                new[chat.id] = chat.title
            if len(t["targets"]) + len(new) > 10:
                raise ValueError("Ek task me 10 target tak hi ho sakte hain")
            t["tgt"] = (t.get("tgt") or [str(x) for x in t["targets"]]) + list(new.values())
            t["targets"] = t["targets"] + list(new)
            t["name"] += ", " + ", ".join(new.values())
        elif what == "linkbot":
            name = val.lstrip("@")
            if not re.fullmatch(r"\w{2,29}bot", name, re.I):
                raise ValueError("Bot ka username bhejo, jaise @Diyaexclusivebot")
            tasks[i][what] = name
        elif what == "template":
            tasks[i][what] = m.text  # tags jaise likhe waise
        elif what == "replace":
            tasks[i][what] = [[p.strip() for p in w.split(":", 1)] for w in words
                              if ":" in w and w.split(":", 1)[0].strip()]
        elif what in ("remove", "black"):
            tasks[i][what] = words
        elif what == "ext":
            tasks[i][what] = [w.lower().lstrip(".") for w in words]
        elif what == "maxmb":
            tasks[i][what] = max(0, int(val))
        else:
            tasks[i][what] = val
    except Exception as e:
        return await m.answer(ui(html.escape(f"❌ {e}\nDobara bhejo")), reply_markup=CANCEL, parse_mode="HTML")
    waiting.clear()
    save()
    await show(m, drip_menu(i) if what in ("every", "word") else link_menu(i) if what == "lt" else panel(i), False)

async def main():
    logging.basicConfig(level=logging.INFO)
    bot = Bot(TOKEN)
    dp = Dispatcher()
    dp.include_router(router)
    job = asyncio.create_task(worker(bot))
    timer = asyncio.create_task(dripper(bot))
    try:
        await bot.send_message(OWNER, f"<blockquote>{ui('🤖 Bot Restarted ♻️')}</blockquote>", parse_mode="HTML")
    except Exception:
        logging.exception("restart message nahi gaya")
    for t in list(tasks.values()):  # start hote hi sab check
        for x in await problems(bot, t):
            await tell(bot, f"{t['name']}\n{x}")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
