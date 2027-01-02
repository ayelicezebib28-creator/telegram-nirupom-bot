import atexit
import base64
import copy
import io
import os
import queue
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pyzipper
import requests
import telebot
from flask import Flask, request
from requests.adapters import HTTPAdapter
from telebot import types

# Load credentials strictly from Environment Variables (Safe for GitHub)
TOKEN = os.environ.get("BOT_TOKEN")
FIREBASE_URL = os.environ.get("FIREBASE_URL")
RENDER_URL = os.environ.get("RENDER_EXTERNAL_URL")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", TOKEN)
TELEGRAM_WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET")

if not TOKEN:
    raise ValueError("BOT_TOKEN environment variable is missing!")
if not FIREBASE_URL:
    raise ValueError("FIREBASE_URL environment variable is missing!")

FIREBASE_URL = FIREBASE_URL.rstrip("/")

bot = telebot.TeleBot(TOKEN, threaded=False)
state_lock = threading.Lock()

# Super-fast async worker pool for webhook updates & broadcasts
UPDATE_WORKERS = int(os.environ.get("BOT_WORKERS", "16"))
update_executor = ThreadPoolExecutor(max_workers=UPDATE_WORKERS, thread_name_prefix="tg_worker")

# HTTP session with connection pooling for Firebase & Telegram
http_session = requests.Session()
_adapter = HTTPAdapter(pool_connections=32, pool_maxsize=64, max_retries=1)
http_session.mount("https://", _adapter)
http_session.mount("http://", _adapter)

# Background non-blocking Firebase write queue
_fb_write_queue = queue.Queue(maxsize=5000)
_fb_stop_event = threading.Event()


def _fb_writer_loop():
    while not _fb_stop_event.is_set() or not _fb_write_queue.empty():
        try:
            op, path, data = _fb_write_queue.get(timeout=0.25)
        except queue.Empty:
            continue
        try:
            if op == "put":
                http_session.put(f"{FIREBASE_URL}/{path}.json", json=data, timeout=12)
            elif op == "delete":
                http_session.delete(f"{FIREBASE_URL}/{path}.json", timeout=10)
        except Exception as e:
            print(f"Firebase Async {op.upper()} Error ({path}): {e}")
        finally:
            _fb_write_queue.task_done()


_fb_writer_thread = threading.Thread(target=_fb_writer_loop, name="fb_writer", daemon=True)
_fb_writer_thread.start()


def _flush_fb_queue():
    _fb_stop_event.set()
    try:
        _fb_write_queue.join()
    except Exception:
        pass


atexit.register(_flush_fb_queue)

# Support Usernames, Channel, Admin & Dev IDs
SUPPORT_USERNAMES = ["@yanzu555888", "@btc88oo"]
CHANNEL_USERNAME = "@TG_WS_bulk"
FORCE_JOIN_CHANNEL = os.environ.get("FORCE_JOIN_CHANNEL", CHANNEL_USERNAME).strip()
ADMIN_IDS = [8851006535]
DEV_IDS = [6911427937]
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "N1010")
USDT_TRC20_ADDRESS = os.environ.get("USDT_TRC20_ADDRESS", "TW3gYi4JW1Hdux7osirWetpcbgJfyrng5J")
USDT_BEP20_ADDRESS = os.environ.get("USDT_BEP20_ADDRESS", "0xa3c93bd81ef7a6d47164a437fd357662aa8c0341")
MIN_DEPOSIT_TRC20 = float(os.environ.get("MIN_DEPOSIT_TRC20", os.environ.get("MIN_DEPOSIT", "2.00")))
MIN_DEPOSIT_BEP20 = float(os.environ.get("MIN_DEPOSIT_BEP20", os.environ.get("MIN_DEPOSIT", "2.00")))

# Dev-only Panel & Deposit Control states
ADMIN_PANEL_ENABLED = True
ADMIN_PANEL_NOTE = "Admin panel is temporarily locked."
USER_DEPOSIT_ENABLED = True
USER_DEPOSIT_NOTE = "Deposit is temporarily paused for maintenance."

# Optional Stars Banner & Unit Price
STARS_BANNER_URL = os.environ.get("STARS_BANNER_URL", "").strip()
STARS_UNIT_PRICE = float(os.environ.get("STARS_UNIT_PRICE", "0.018"))

# Editable Stars & Premium Packages (USDT)
PREMIUM_PLANS = {
    "p1": {"months": 3, "price": 13.00},
    "p2": {"months": 6, "price": 18.00},
    "p3": {"months": 12, "price": 32.00},
}
STARS_PLANS = {
    "s1": {"stars": 50, "price": 0.900},
    "s2": {"stars": 100, "price": 1.800},
    "s3": {"stars": 200, "price": 3.600},
    "s4": {"stars": 500, "price": 9.000},
    "s5": {"stars": 1000, "price": 18.000},
}

# Editable Stars & Premium Media (photo | animation)
PREMIUM_MEDIA = {"type": None, "file_id": None}
STARS_MEDIA = {"type": None, "file_id": None}

# Others folder (VPN with duration, Google Voice, Gmail -> Old Gmail / New Gmail) with .txt / text stock
OTHERS_CATEGORIES = {
    "vpn": {
        "title_en": "VPN",
        "title_zh": "VPN",
        "items": {
            "v1": {"name": "ExpressVPN", "duration": "30 days", "price": 3.50, "stock_entries": []},
            "v2": {"name": "NordVPN", "duration": "30 days", "price": 3.00, "stock_entries": []},
        },
    },
    "gv": {
        "title_en": "Google Voice",
        "title_zh": "Google Voice",
        "items": {
            "g1": {"name": "GV USA Fresh", "price": 4.50, "stock_entries": []},
        },
    },
    "gmail": {
        "title_en": "Gmail",
        "title_zh": "Gmail",
        "subfolders": {
            "old_gmail": {
                "title_en": "Old Gmail",
                "title_zh": "老号 Gmail",
                "items": {
                    "og1": {"name": "Old Gmail", "price": 2.20, "stock_entries": []},
                },
            },
            "new_gmail": {
                "title_en": "New Gmail",
                "title_zh": "新号 Gmail",
                "items": {
                    "ng1": {"name": "New Gmail", "price": 0.80, "stock_entries": []},
                },
            },
        },
        "items": {},
    },
}

# Button display toggles
SHOW_REGION_STOCK = True
SHOW_REGION_PRICE = True
SHOW_COUNTRY_PRICE = True

# In-memory Database & State Management
user_amounts = {}
user_states = {}
user_balances = {}
user_purchases = {}
user_deposits = {}
user_reg_dates = {}
pending_deposits = {}
used_txids = set()
user_languages = {}
all_users = set()
temp_admin_data = {}

# Short-lived UI stats cache (TTL in seconds)
_stats_cache = {"ts": 0.0, "data": {}}
STATS_CACHE_TTL = 1.5

REGION_COLOR_BADGES = {
    "reg_asia": "🔴",
    "reg_europe": "🔵",
    "reg_africa": "🟢",
    "reg_america": "🟡",
    "reg_oceania": "🟣",
    "reg_vpn": "🟠",
    "reg_gv": "🩵",
    "reg_gmail": "🟤",
}

# Styled Unicode font & colored badge helpers (never mutates callbacks, keys, or secrets)
_FANCY_MAP = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
    "𝗔𝗕𝗖𝗗𝗘𝗙𝗚𝗛𝗜𝗝𝗞𝗟𝗠𝗡𝗢𝗣𝗤𝗥𝗦𝗧𝗨𝗩𝗪𝗫𝗬𝗭𝗮𝗯𝗰𝗱𝗲𝗳𝗴𝗵𝗶𝗷𝗸𝗹𝗺𝗻𝗼𝗽𝗾𝗿𝘀𝘁𝘂𝘃𝘄𝘅𝘆𝘇",
)
_BTN_COLOR_CYCLE = ("🟦", "🟩", "🟥")


def fancy_text(text: str) -> str:
    if not text:
        return ""
    return str(text).translate(_FANCY_MAP)


def colored_btn(label: str, index: int = 0) -> str:
    badge = _BTN_COLOR_CYCLE[index % len(_BTN_COLOR_CYCLE)]
    clean = str(label).strip()
    if clean.startswith(("🟦", "🟩", "🟥")):
        return clean
    return f"{badge} {fancy_text(clean)}"


def menu_label_variants(key: str, index: int) -> set:
    variants = set()
    for lang_code in ("en", "zh"):
        raw = LANG[lang_code][key]
        variants.add(raw)
        variants.add(colored_btn(raw, index))
    return variants


def is_dev(user_id):
    return int(user_id) in DEV_IDS


def is_admin(user_id):
    uid = int(user_id)
    return uid in ADMIN_IDS or uid in DEV_IDS


def can_access_admin_panel(user_id):
    if is_dev(user_id):
        return True
    return is_admin(user_id) and ADMIN_PANEL_ENABLED


def get_all_admin_notify_ids():
    return list(dict.fromkeys(ADMIN_IDS + DEV_IDS))


def stock_badge(stock_count):
    if stock_count <= 0:
        return "🔴"
    if stock_count < 10:
        return "🟡"
    return "🟢"


def get_min_deposit_any():
    return min(MIN_DEPOSIT_TRC20, MIN_DEPOSIT_BEP20)


def format_support_channel_block(lang_code="en"):
    ch_clean = str(CHANNEL_USERNAME).strip().lstrip("@")
    ch_url = f"https://t.me/{ch_clean}"
    support_lines = []
    for u in SUPPORT_USERNAMES:
        u_clean = str(u).strip().lstrip("@")
        if u_clean:
            support_lines.append(f'🎧 Support: <a href="https://t.me/{u_clean}">@{u_clean}</a>')
    joined_support = "\n".join(support_lines)
    if lang_code == "zh":
        return (
            f"👤 <b>客服与频道</b>\n"
            f"{joined_support}\n"
            f'📣 Channel: <a href="{ch_url}">@{ch_clean}</a>'
        )
    return (
        f"👤 <b>Support</b>\n"
        f"{joined_support}\n"
        f'📣 Channel: <a href="{ch_url}">@{ch_clean}</a>'
    )


def get_panel_deposit_control_text():
    p_status = "🟢 Enabled" if ADMIN_PANEL_ENABLED else "🔴 Disabled"
    d_status = "🟢 Enabled" if USER_DEPOSIT_ENABLED else "🔴 Disabled"
    return (
        "━━━━━━━━━━━━━━━━━━\n"
        "Dev IDs always bypass Admin Panel lock.\n"
        f"🛠️ Admin Panel: <b>{p_status}</b>\n"
        f"📝 Panel Note: <code>{ADMIN_PANEL_NOTE}</code>\n"
        f"💳 User Deposit: <b>{d_status}</b>\n"
        f"📝 Deposit Note: <code>{USER_DEPOSIT_NOTE}</code>"
    )


def get_panel_deposit_control_keyboard():
    p_btn = "🔴 Disable Admin Panel" if ADMIN_PANEL_ENABLED else "🟢 Enable Admin Panel"
    d_btn = "🔴 Disable User Deposit" if USER_DEPOSIT_ENABLED else "🟢 Enable User Deposit"
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton(colored_btn(p_btn, 0), callback_data="dev_toggle_admin_panel"),
        types.InlineKeyboardButton(colored_btn("✏️ Edit Admin Panel Note", 1), callback_data="dev_edit_panel_note"),
        types.InlineKeyboardButton(colored_btn(d_btn, 2), callback_data="dev_toggle_user_deposit"),
        types.InlineKeyboardButton(colored_btn("✏️ Edit User Deposit Note", 0), callback_data="dev_edit_deposit_note"),
        types.InlineKeyboardButton(f"🟦 < {fancy_text('Back')}", callback_data="admin_back"),
    )
    return markup


def save_panel_deposit_control():
    fb_put("panel_deposit_control", {
        "admin_panel_enabled": bool(ADMIN_PANEL_ENABLED),
        "admin_panel_note": ADMIN_PANEL_NOTE,
        "user_deposit_enabled": bool(USER_DEPOSIT_ENABLED),
        "user_deposit_note": USER_DEPOSIT_NOTE,
    })


# ----------------- OTHERS (.txt & TEXT) STOCK HELPERS -----------------
def _split_cred_line(line):
    raw = line.strip()
    if not raw:
        return []
    for sep in (":", "|", ";", "\t"):
        if sep in raw:
            return [p.strip() for p in raw.split(sep)]
    parts = raw.split()
    return [p.strip() for p in parts if p.strip()]


def parse_others_txt_entries(cat_key, raw_text):
    entries = []
    for line in raw_text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = _split_cred_line(line)
        if len(parts) < 2:
            continue
        email = parts[0]
        password = parts[1]
        if cat_key == "vpn":
            entries.append({
                "email": email,
                "password": password,
                "recovery": "",
                "two_fa": "",
                "raw": f"{email}:{password}",
            })
        else:
            recovery = parts[2] if len(parts) >= 3 else ""
            two_fa = parts[3] if len(parts) >= 4 else ""
            formatted = ":".join([p for p in (email, password, recovery, two_fa) if p != ""])
            entries.append({
                "email": email,
                "password": password,
                "recovery": recovery,
                "two_fa": two_fa,
                "raw": formatted,
            })
    return entries


def get_others_item_ref(cat_key, item_key, sub_key=None):
    cat = OTHERS_CATEGORIES.get(cat_key)
    if not isinstance(cat, dict):
        return None
    if sub_key:
        sub = (cat.get("subfolders") or {}).get(sub_key)
        if not isinstance(sub, dict):
            return None
        return (sub.get("items") or {}).get(item_key)
    return (cat.get("items") or {}).get(item_key)


def get_others_item_stock(item):
    if not isinstance(item, dict):
        return 0
    entries = item.get("stock_entries")
    return len(entries) if isinstance(entries, list) else 0


def _append_others_txt_stock(target, raw_text):
    parts = target.split("__")
    if len(parts) == 3:
        cat_key, sub_key, item_key = parts
    else:
        cat_key, item_key = parts
        sub_key = None
    parsed = parse_others_txt_entries(cat_key, raw_text)
    if not parsed:
        return 0, 0, cat_key, sub_key, item_key
    with state_lock:
        item = get_others_item_ref(cat_key, item_key, sub_key=sub_key)
        if not isinstance(item, dict):
            return 0, 0, cat_key, sub_key, item_key
        item.setdefault("stock_entries", []).extend(parsed)
        total_stock = len(item["stock_entries"])
    save_others_shop_settings()
    return len(parsed), total_stock, cat_key, sub_key, item_key


def _handle_others_stock_text_input(message, user_id, target_key, raw_text):
    clean_text = (raw_text or "").strip()
    if not clean_text:
        bot.send_message(message.chat.id, "❌ Empty text. Send a `.txt` file or `email:password` lines (or /cancel).")
        return True

    added_cnt, total_stk, cat_key, sub_key, item_key = _append_others_txt_stock(target_key, clean_text)
    if added_cnt == 0:
        fmt = "gmail:password" if cat_key == "vpn" else "gmail:password:recovery:2fa (recovery & 2fa optional)"
        bot.send_message(
            message.chat.id,
            f"⚠️ No valid lines found.\nFormat per line: <code>{fmt}</code>\nSend another line / `.txt` file or /cancel.",
            parse_mode="HTML",
        )
        return True

    bot.send_message(
        message.chat.id,
        f"✅ Added <b>{added_cnt}</b> items! Total Stock: <b>{total_stk}</b>\nSend more lines or another <code>.txt</code> file, or tap Back / /cancel.",
        parse_mode="HTML",
        reply_markup=get_admin_others_edit_keyboard(cat_key, item_key, user_id, sub_key=sub_key),
    )
    return True


# ----------------- COUNTRY FLAG, CHINESE NAME & REGION HELPER -----------------
COUNTRY_ZH_NAMES = {
    "afghanistan": "阿富汗", "albania": "阿尔巴尼亚", "algeria": "阿尔及利亚", "andorra": "安道尔",
    "angola": "安哥拉", "argentina": "阿根廷", "armenia": "亚美尼亚", "australia": "澳大利亚",
    "austria": "奥地利", "azerbaijan": "阿塞拜疆", "bahamas": "巴哈马", "bahrain": "巴林",
    "bangladesh": "孟加拉国", "barbados": "巴巴多斯", "belarus": "白俄罗斯", "belgium": "比利时",
    "belize": "伯利兹", "benin": "贝宁", "bhutan": "不丹", "bolivia": "玻利维亚",
    "bosnia": "波斯尼亚", "botswana": "博茨瓦纳", "brazil": "巴西", "brunei": "文莱",
    "bulgaria": "保加利亚", "burkina faso": "布基纳法索", "burundi": "布隆迪", "cambodia": "柬埔寨",
    "cameroon": "喀麦隆", "canada": "加拿大", "chad": "乍得", "chile": "智利",
    "china": "中国", "colombia": "哥伦比亚", "congo": "刚果", "costa rica": "哥斯达黎加",
    "croatia": "克罗地亚", "cuba": "古巴", "cyprus": "塞浦路斯", "czech republic": "捷克",
    "czechia": "捷克", "denmark": "丹麦", "djibouti": "吉布提", "dominican republic": "多米尼加",
    "ecuador": "厄瓜多尔", "egypt": "埃及", "el salvador": "萨尔瓦多", "estonia": "爱沙尼亚",
    "ethiopia": "埃塞俄比亚", "fiji": "斐济", "finland": "芬兰", "france": "法国",
    "gabon": "加蓬", "gambia": "冈比亚", "georgia": "格鲁吉亚", "germany": "德国",
    "ghana": "加纳", "greece": "希腊", "guatemala": "危地马拉", "guinea": "几内亚",
    "haiti": "海地", "honduras": "洪都拉斯", "hong kong": "中国香港", "hungary": "匈牙利",
    "iceland": "冰岛", "india": "印度", "indonesia": "印度尼西亚", "iran": "伊朗",
    "iraq": "伊拉克", "ireland": "爱尔兰", "israel": "以色列", "italy": "意大利",
    "ivory coast": "科特迪瓦", "jamaica": "牙买加", "japan": "日本", "jordan": "约旦",
    "kazakhstan": "哈萨克斯坦", "kenya": "肯尼亚", "kuwait": "科威特", "kyrgyzstan": "吉尔吉斯斯坦",
    "laos": "老挝", "latvia": "拉脱维亚", "lebanon": "黎巴嫩", "liberia": "利比里亚",
    "libya": "利比亚", "lithuania": "立陶宛", "luxembourg": "卢森堡", "macau": "中国澳门",
    "madagascar": "马达加斯加", "malawi": "马拉维", "malaysia": "马来西亚", "maldives": "马尔代夫",
    "mali": "马里", "malta": "马耳他", "mauritania": "毛里塔尼亚", "mauritius": "毛里求斯",
    "mexico": "墨西哥", "moldova": "摩尔多瓦", "monaco": "摩纳哥", "mongolia": "蒙古",
    "montenegro": "黑山", "morocco": "摩洛哥", "mozambique": "莫桑比克", "myanmar": "缅甸",
    "burma": "缅甸", "namibia": "纳米比亚", "nepal": "尼泊尔", "netherlands": "荷兰",
    "new zealand": "新西兰", "nicaragua": "尼加拉瓜", "niger": "尼日尔", "nigeria": "尼日利亚",
    "north korea": "朝鲜", "north macedonia": "北马其顿", "norway": "挪威", "oman": "阿曼",
    "pakistan": "巴基斯坦", "palestine": "巴勒斯坦", "panama": "巴拿马", "papua new guinea": "巴布亚新几内亚",
    "paraguay": "巴拉圭", "peru": "秘鲁", "philippines": "菲律宾", "poland": "波兰",
    "portugal": "葡萄牙", "puerto rico": "波多黎各", "qatar": "卡塔尔", "romania": "罗马尼亚",
    "russia": "俄罗斯", "rwanda": "卢旺达", "saudi arabia": "沙特阿拉伯", "senegal": "塞内加尔",
    "serbia": "塞尔维亚", "sierra leone": "塞拉利昂", "singapore": "新加坡", "slovakia": "斯洛伐克",
    "slovenia": "斯洛文尼亚", "somalia": "索马里", "south africa": "南非", "south korea": "韩国",
    "korea": "韩国", "south sudan": "南苏丹", "spain": "西班牙", "sri lanka": "斯里兰卡",
    "sudan": "苏丹", "sweden": "瑞典", "switzerland": "瑞士", "syria": "叙利亚",
    "taiwan": "中国台湾", "tajikistan": "塔吉克斯坦", "tanzania": "坦桑尼亚", "thailand": "泰国",
    "togo": "多哥", "trinidad and tobago": "特立尼达和多巴哥", "tunisia": "突尼斯", "turkey": "土耳其",
    "turkmenistan": "土库曼斯坦", "uganda": "乌干达", "ukraine": "乌克兰", "uae": "阿联酋",
    "united arab emirates": "阿联酋", "uk": "英国", "united kingdom": "英国",
    "usa": "美国", "united states": "美国", "uruguay": "乌拉圭", "uzbekistan": "乌兹别克斯坦",
    "venezuela": "委内瑞拉", "vietnam": "越南", "yemen": "也门", "zambia": "赞比亚",
    "zimbabwe": "津巴布韦"
}

COUNTRY_FLAGS_BY_NAME = {
    "afghanistan": "🇦🇫", "albania": "🇦🇱", "algeria": "🇩🇿", "andorra": "🇦🇩",
    "angola": "🇦🇴", "argentina": "🇦🇷", "armenia": "🇦🇲", "australia": "🇦🇺",
    "austria": "🇦🇹", "azerbaijan": "🇦🇿", "bahamas": "🇧🇸", "bahrain": "🇧🇭",
    "bangladesh": "🇧🇩", "barbados": "🇧🇧", "belarus": "🇧🇾", "belgium": "🇧🇪",
    "belize": "🇧🇿", "benin": "🇧🇯", "bhutan": "🇧🇹", "bolivia": "🇧🇴",
    "bosnia": "🇧🇦", "botswana": "🇧🇼", "brazil": "🇧🇷", "brunei": "🇧🇳",
    "bulgaria": "🇧🇬", "burkina faso": "🇧🇫", "burundi": "🇧🇮", "cambodia": "🇰🇭",
    "cameroon": "🇨🇲", "canada": "🇨🇦", "chad": "🇹🇩", "chile": "🇨🇱",
    "china": "🇨🇳", "colombia": "🇨🇴", "congo": "🇨🇬", "costa rica": "🇨🇷",
    "croatia": "🇭🇷", "cuba": "🇨🇺", "cyprus": "🇨🇾", "czech republic": "🇨🇿",
    "czechia": "🇨🇿", "denmark": "🇩🇰", "djibouti": "🇩🇯", "dominican republic": "🇩🇴",
    "ecuador": "🇪🇨", "egypt": "🇪🇬", "el salvador": "🇸🇻", "estonia": "🇪🇪",
    "ethiopia": "🇪🇹", "fiji": "🇫🇯", "finland": "🇫🇮", "france": "🇫🇷",
    "gabon": "🇬🇦", "gambia": "🇬🇲", "georgia": "🇬🇪", "germany": "🇩🇪",
    "ghana": "🇬🇭", "greece": "🇬🇷", "guatemala": "🇬🇹", "guinea": "🇬🇳",
    "haiti": "🇭🇹", "honduras": "🇭🇳", "hong kong": "🇭🇰", "hungary": "🇭🇺",
    "iceland": "🇮🇸", "india": "🇮🇳", "indonesia": "🇮🇩", "iran": "🇮🇷",
    "iraq": "🇮🇶", "ireland": "🇮🇪", "israel": "🇮🇱", "italy": "🇮🇹",
    "ivory coast": "🇨🇮", "jamaica": "🇯🇲", "japan": "🇯🇵", "jordan": "🇯🇴",
    "kazakhstan": "🇰🇿", "kenya": "🇰🇪", "kuwait": "🇰🇼", "kyrgyzstan": "🇰🇬",
    "laos": "🇱🇦", "latvia": "🇱🇻", "lebanon": "🇱🇧", "liberia": "🇱🇷",
    "libya": "🇱🇾", "lithuania": "🇱🇹", "luxembourg": "🇱🇺", "macau": "🇲🇴",
    "madagascar": "🇲🇬", "malawi": "🇲🇼", "malaysia": "🇲🇾", "maldives": "🇲🇻",
    "mali": "🇲🇱", "malta": "🇲🇹", "mauritania": "🇲🇷", "mauritius": "🇲🇺",
    "mexico": "🇲🇽", "moldova": "🇲🇩", "monaco": "🇲🇨", "mongolia": "🇲🇳",
    "montenegro": "🇲🇪", "morocco": "🇲🇦", "mozambique": "🇲🇿", "myanmar": "🇲🇲",
    "burma": "🇲🇲", "namibia": "🇳🇦", "nepal": "🇳🇵", "netherlands": "🇳🇱",
    "new zealand": "🇳🇿", "nicaragua": "🇳🇮", "niger": "🇳🇪", "nigeria": "🇳🇬",
    "north korea": "🇰🇵", "north macedonia": "🇲🇰", "norway": "🇳🇴", "oman": "🇴🇲",
    "pakistan": "🇵🇰", "palestine": "🇵🇸", "panama": "🇵🇦", "papua new guinea": "🇵🇬",
    "paraguay": "🇵🇾", "peru": "🇵🇪", "philippines": "🇵🇭", "poland": "🇵🇱",
    "portugal": "🇵🇹", "puerto rico": "🇵🇷", "qatar": "🇶🇦", "romania": "🇷🇴",
    "russia": "🇷🇺", "rwanda": "🇷🇼", "saudi arabia": "🇸🇦", "senegal": "🇸🇳",
    "serbia": "🇷🇸", "sierra leone": "🇸🇱", "singapore": "🇸🇬", "slovakia": "🇸🇰",
    "slovenia": "🇸🇮", "somalia": "🇸🇴", "south africa": "🇿🇦", "south korea": "🇰🇷",
    "korea": "🇰🇷", "south sudan": "🇸🇸", "spain": "🇪🇸", "sri lanka": "🇱🇰",
    "sudan": "🇸🇩", "sweden": "🇸🇪", "switzerland": "🇨🇭", "syria": "🇸🇾",
    "taiwan": "🇹🇼", "tajikistan": "🇹🇯", "tanzania": "🇹🇿", "thailand": "🇹🇭",
    "togo": "🇹🇬", "trinidad and tobago": "🇹🇹", "tunisia": "🇹🇳", "turkey": "🇹🇷",
    "turkmenistan": "🇹🇲", "uganda": "🇺🇬", "ukraine": "🇺🇦", "uae": "🇦🇪",
    "united arab emirates": "🇦🇪", "uk": "🇬🇧", "united kingdom": "🇬🇧",
    "usa": "🇺🇸", "united states": "🇺🇸", "uruguay": "🇺🇾", "uzbekistan": "🇺🇿",
    "venezuela": "🇻🇪", "vietnam": "🇻🇳", "yemen": "🇾🇪", "zambia": "🇿🇲",
    "zimbabwe": "🇿🇼"
}

COUNTRY_FLAGS_BY_CODE = {
    "+93": "🇦🇫", "+355": "🇦🇱", "+213": "🇩🇿", "+376": "🇦🇩", "+244": "🇦🇴",
    "+54": "🇦🇷", "+374": "🇦🇲", "+61": "🇦🇺", "+43": "🇦🇹", "+994": "🇦🇿",
    "+973": "🇧🇭", "+880": "🇧🇩", "+375": "🇧🇾", "+32": "🇧🇪", "+501": "🇧🇿",
    "+229": "🇧🇯", "+975": "🇧🇹", "+591": "🇧🇴", "+387": "🇧🇦", "+267": "🇧🇼",
    "+55": "🇧🇷", "+673": "🇧🇳", "+359": "🇧🇬", "+226": "🇧🇫", "+257": "🇧🇮",
    "+855": "🇰🇭", "+237": "🇨🇲", "+235": "🇹🇩", "+56": "🇨🇱", "+86": "🇨🇳",
    "+57": "🇨🇴", "+506": "🇨🇷", "+385": "🇭🇷", "+53": "🇨🇺", "+357": "🇨🇾",
    "+420": "🇨🇿", "+45": "🇩🇰", "+253": "🇩🇯", "+593": "🇪🇨", "+20": "🇪🇬",
    "+503": "🇸🇻", "+372": "🇪🇪", "+251": "🇪🇹", "+679": "🇫🇯", "+358": "🇫🇮",
    "+33": "🇫🇷", "+241": "🇬🇦", "+220": "🇬🇲", "+995": "🇬🇪", "+49": "🇩🇪",
    "+233": "🇬🇭", "+30": "🇬🇷", "+502": "🇬🇹", "+224": "🇬🇳", "+509": "🇭🇹",
    "+504": "🇭🇳", "+852": "🇭🇰", "+36": "🇭🇺", "+354": "🇮🇸", "+91": "🇮🇳",
    "+62": "🇮🇩", "+98": "🇮🇷", "+964": "🇮🇶", "+353": "🇮🇪", "+972": "🇮🇱",
    "+39": "🇮🇹", "+225": "🇨🇮", "+81": "🇯🇵", "+962": "🇯🇴", "+7": "🇷🇺",
    "+254": "🇰🇪", "+965": "🇰🇼", "+996": "🇰🇬", "+856": "🇱🇦", "+371": "🇱🇻",
    "+961": "🇱🇧", "+231": "🇱🇷", "+218": "🇱🇾", "+370": "🇱🇹", "+352": "🇱🇺",
    "+853": "🇲🇴", "+261": "🇲🇬", "+265": "🇲🇼", "+60": "🇲🇾", "+960": "🇲🇻",
    "+223": "🇲🇱", "+356": "🇲🇹", "+222": "🇲🇷", "+230": "🇲🇺", "+52": "🇲🇽",
    "+373": "🇲🇩", "+377": "🇲🇨", "+976": "🇲🇳", "+382": "🇲🇪", "+212": "🇲🇦",
    "+258": "🇲🇿", "+95": "🇲🇲", "+264": "🇳🇦", "+977": "🇳🇵", "+31": "🇳🇱",
    "+64": "🇳🇿", "+505": "🇳🇮", "+227": "🇳🇪", "+234": "🇳🇬", "+850": "🇰🇵",
    "+389": "🇲🇰", "+47": "🇳🇴", "+968": "🇴🇲", "+92": "🇵🇰", "+970": "🇵🇸",
    "+507": "🇵🇦", "+675": "🇵🇬", "+595": "🇵🇾", "+51": "🇵🇪", "+63": "🇵🇭",
    "+48": "🇵🇱", "+351": "🇵🇹", "+974": "🇶🇦", "+40": "🇷🇴", "+250": "🇷🇼",
    "+966": "🇸🇦", "+221": "🇸🇳", "+381": "🇷🇸", "+232": "🇸🇱", "+65": "🇸🇬",
    "+421": "🇸🇰", "+386": "🇸🇮", "+252": "🇸🇴", "+27": "🇿🇦", "+82": "🇰🇷",
    "+211": "🇸🇸", "+34": "🇪🇸", "+94": "🇱🇰", "+249": "🇸🇩", "+46": "🇸🇪",
    "+41": "🇨🇭", "+963": "🇸🇾", "+886": "🇹🇼", "+992": "🇹🇯", "+255": "🇹🇿",
    "+66": "🇹🇭", "+228": "🇹🇬", "+216": "🇹🇳", "+90": "🇹🇷", "+993": "🇹🇲",
    "+256": "🇺🇬", "+380": "🇺🇦", "+971": "🇦🇪", "+44": "🇬🇧", "+1": "🇺🇸",
    "+598": "🇺🇾", "+998": "🇺🇿", "+58": "🇻🇪", "+84": "🇻🇳", "+967": "🇾🇪",
    "+260": "🇿🇲", "+263": "🇿🇼"
}

COUNTRY_TO_REGION = {
    "afghanistan": "reg_asia", "armenia": "reg_asia", "azerbaijan": "reg_asia",
    "bahrain": "reg_asia", "bangladesh": "reg_asia", "bhutan": "reg_asia",
    "brunei": "reg_asia", "cambodia": "reg_asia", "china": "reg_asia",
    "cyprus": "reg_asia", "georgia": "reg_asia", "hong kong": "reg_asia",
    "india": "reg_asia", "indonesia": "reg_asia", "iran": "reg_asia",
    "iraq": "reg_asia", "israel": "reg_asia", "japan": "reg_asia",
    "jordan": "reg_asia", "kazakhstan": "reg_asia", "kuwait": "reg_asia",
    "kyrgyzstan": "reg_asia", "laos": "reg_asia", "lebanon": "reg_asia",
    "macau": "reg_asia", "malaysia": "reg_asia", "maldives": "reg_asia",
    "mongolia": "reg_asia", "myanmar": "reg_asia", "burma": "reg_asia",
    "nepal": "reg_asia", "north korea": "reg_asia", "oman": "reg_asia",
    "pakistan": "reg_asia", "palestine": "reg_asia", "philippines": "reg_asia",
    "qatar": "reg_asia", "saudi arabia": "reg_asia", "singapore": "reg_asia",
    "south korea": "reg_asia", "korea": "reg_asia", "sri lanka": "reg_asia",
    "syria": "reg_asia", "taiwan": "reg_asia", "tajikistan": "reg_asia",
    "tanzania": "reg_africa", "thailand": "reg_asia", "turkey": "reg_asia",
    "turkmenistan": "reg_asia", "uae": "reg_asia", "united arab emirates": "reg_asia",
    "uzbekistan": "reg_asia", "vietnam": "reg_asia", "yemen": "reg_asia",
    "albania": "reg_europe", "andorra": "reg_europe", "austria": "reg_europe",
    "belarus": "reg_europe", "belgium": "reg_europe", "bosnia": "reg_europe",
    "bulgaria": "reg_europe", "croatia": "reg_europe", "czech republic": "reg_europe",
    "czechia": "reg_europe", "denmark": "reg_europe", "estonia": "reg_europe",
    "finland": "reg_europe", "france": "reg_europe", "germany": "reg_europe",
    "greece": "reg_europe", "hungary": "reg_europe", "iceland": "reg_europe",
    "ireland": "reg_europe", "italy": "reg_europe", "latvia": "reg_europe",
    "liechtenstein": "reg_europe", "lithuania": "reg_europe", "luxembourg": "reg_europe",
    "malta": "reg_europe", "moldova": "reg_europe", "monaco": "reg_europe",
    "montenegro": "reg_europe", "morocco": "reg_africa", "mozambique": "reg_africa",
    "netherlands": "reg_europe", "north macedonia": "reg_europe", "norway": "reg_europe",
    "poland": "reg_europe", "portugal": "reg_europe", "romania": "reg_europe",
    "russia": "reg_europe", "san marino": "reg_europe", "serbia": "reg_europe",
    "slovakia": "reg_europe", "slovenia": "reg_europe", "spain": "reg_europe",
    "sweden": "reg_europe", "switzerland": "reg_europe", "ukraine": "reg_europe",
    "uk": "reg_europe", "united kingdom": "reg_europe", "vatican city": "reg_europe",
    "algeria": "reg_africa", "angola": "reg_africa", "benin": "reg_africa",
    "botswana": "reg_africa", "burkina faso": "reg_africa", "burundi": "reg_africa",
    "cameroon": "reg_africa", "cape verde": "reg_africa", "central african republic": "reg_africa",
    "chad": "reg_africa", "comoros": "reg_africa", "congo": "reg_africa",
    "djibouti": "reg_africa", "egypt": "reg_africa", "equatorial guinea": "reg_africa",
    "eritrea": "reg_africa", "eswatini": "reg_africa", "ethiopia": "reg_africa",
    "gabon": "reg_africa", "gambia": "reg_africa", "ghana": "reg_africa",
    "guinea": "reg_africa", "guinea-bissau": "reg_africa", "ivory coast": "reg_africa",
    "kenya": "reg_africa", "lesotho": "reg_africa", "liberia": "reg_africa",
    "libya": "reg_africa", "madagascar": "reg_africa", "malawi": "reg_africa",
    "mali": "reg_africa", "mauritania": "reg_africa", "mauritius": "reg_africa",
    "namibia": "reg_africa", "niger": "reg_africa", "nigeria": "reg_africa",
    "rwanda": "reg_africa", "sao tome and principe": "reg_africa", "senegal": "reg_africa",
    "seychelles": "reg_africa", "sierra leone": "reg_africa", "somalia": "reg_africa",
    "south africa": "reg_africa", "south sudan": "reg_africa", "sudan": "reg_africa",
    "swaziland": "reg_africa", "togo": "reg_africa", "tunisia": "reg_africa",
    "uganda": "reg_africa", "zambia": "reg_africa", "zimbabwe": "reg_africa",
    "antigua and barbuda": "reg_america", "argentina": "reg_america", "bahamas": "reg_america",
    "barbados": "reg_america", "belize": "reg_america", "bolivia": "reg_america",
    "brazil": "reg_america", "canada": "reg_america", "chile": "reg_america",
    "colombia": "reg_america", "costa rica": "reg_america", "cuba": "reg_america",
    "dominica": "reg_america", "dominican republic": "reg_america", "ecuador": "reg_america",
    "el salvador": "reg_america", "grenada": "reg_america", "guatemala": "reg_america",
    "guyana": "reg_america", "haiti": "reg_america", "honduras": "reg_america",
    "jamaica": "reg_america", "mexico": "reg_america", "nicaragua": "reg_america",
    "panama": "reg_america", "paraguay": "reg_america", "peru": "reg_america",
    "puerto rico": "reg_america", "saint kitts and nevis": "reg_america",
    "saint lucia": "reg_america", "saint vincent and the grenadines": "reg_america",
    "suriname": "reg_america", "trinidad and tobago": "reg_america",
    "usa": "reg_america", "united states": "reg_america", "uruguay": "reg_america",
    "venezuela": "reg_america",
    "australia": "reg_oceania", "fiji": "reg_oceania", "new zealand": "reg_oceania",
    "papua new guinea": "reg_oceania",
}


def strip_leading_flag(text):
    s = str(text).strip()
    if len(s) >= 2 and 0x1F1E6 <= ord(s[0]) <= 0x1F1FF and 0x1F1E6 <= ord(s[1]) <= 0x1F1FF:
        return s[2:].strip()
    return s


def format_country_display_name(country_key, raw_name, lang_code="en"):
    clean_en = strip_leading_flag(country_key)
    clean_raw = strip_leading_flag(raw_name if raw_name else country_key)
    if lang_code == "zh":
        if clean_raw and clean_raw.lower() != clean_en.lower() and any("\u4e00" <= ch <= "\u9fff" for ch in clean_raw):
            return clean_raw
        key_lower = clean_en.lower()
        if key_lower in COUNTRY_ZH_NAMES:
            return COUNTRY_ZH_NAMES[key_lower]
        for k, zh_val in COUNTRY_ZH_NAMES.items():
            if k in key_lower:
                return zh_val
        return clean_raw
    if clean_raw:
        return clean_raw[0].upper() + clean_raw[1:]
    return clean_en


def get_country_flag(country_name, country_code=""):
    clean_name = strip_leading_flag(country_name).lower()
    if clean_name in COUNTRY_FLAGS_BY_NAME:
        return COUNTRY_FLAGS_BY_NAME[clean_name]
    for key, flg in COUNTRY_FLAGS_BY_NAME.items():
        if key in clean_name:
            return flg
    code_clean = str(country_code).strip()
    if not code_clean.startswith("+") and code_clean:
        code_clean = "+" + code_clean
    if code_clean in COUNTRY_FLAGS_BY_CODE:
        return COUNTRY_FLAGS_BY_CODE[code_clean]
    return "🌐"


def detect_region_for_country(country_name, country_code="", fallback_region="reg_asia"):
    clean = strip_leading_flag(country_name).strip().lower()
    if clean in COUNTRY_TO_REGION:
        return COUNTRY_TO_REGION[clean]
    for en_key, zh_val in COUNTRY_ZH_NAMES.items():
        if zh_val == clean and en_key in COUNTRY_TO_REGION:
            return COUNTRY_TO_REGION[en_key]
    for key, reg in COUNTRY_TO_REGION.items():
        if key in clean:
            return reg
    code = str(country_code).strip()
    if code and not code.startswith("+"):
        code = "+" + code
    if code == "+1":
        return "reg_america"
    if code in {"+880", "+91", "+92", "+62", "+86", "+81", "+82", "+65", "+60", "+84", "+66", "+971", "+966"}:
        return "reg_asia"
    if code in {"+44", "+49", "+33", "+39", "+34", "+7", "+48", "+31", "+46", "+41"}:
        return "reg_europe"
    if code in {"+234", "+27", "+254", "+20", "+233", "+212", "+251", "+255", "+256"}:
        return "reg_africa"
    if code in {"+61", "+64", "+679", "+675"}:
        return "reg_oceania"
    return fallback_region


def get_region_display_text(r_key, r_data, lang_code="en"):
    badge = REGION_COLOR_BADGES.get(r_key, "🌈")
    title = ""
    if isinstance(r_data, dict):
        custom_title = (r_data.get("title") or "").strip()
        if custom_title:
            title = custom_title
        else:
            fallback = r_data.get("label_zh" if lang_code == "zh" else "label_en")
            if fallback:
                title = str(fallback).strip()
    if not title:
        title = str(r_key).strip()
    if title.startswith(("🔴", "🔵", "🟢", "🟡", "🟣", "🟠", "🩵", "🟤", "🌈")):
        return title
    return f"{badge} {title}"


def get_region_stock_and_price(r_key, r_data):
    now = time.monotonic()
    with state_lock:
        if now - _stats_cache["ts"] < STATS_CACHE_TTL and r_key in _stats_cache["data"]:
            return _stats_cache["data"][r_key]

    total_stock = 0
    prices = []
    if isinstance(r_data, dict):
        items = r_data.get("items", {})
        if isinstance(items, dict):
            for c_data in items.values():
                if not isinstance(c_data, dict):
                    continue
                if c_data.get("is_others"):
                    total_stock += len(c_data.get("stock_entries", []))
                else:
                    zip_list = c_data.get("zip_files", [])
                    zip_cnt = sum(len(zf.get("extracted_files", [])) for zf in zip_list if isinstance(zf, dict))
                    acc_cnt = len(c_data.get("accounts", [])) if isinstance(c_data.get("accounts"), list) else 0
                    total_stock += acc_cnt + zip_cnt
                try:
                    prices.append(float(c_data.get("price", 0.0)))
                except (TypeError, ValueError):
                    pass

    if not prices:
        price_label = "$0.00"
    else:
        min_p, max_p = min(prices), max(prices)
        price_label = f"${min_p:.2f}" if abs(min_p - max_p) < 1e-9 else f"${min_p:.2f}-${max_p:.2f}"

    result = (total_stock, price_label)
    with state_lock:
        _stats_cache["data"][r_key] = result
        _stats_cache["ts"] = now
    return result


def invalidate_stats_cache():
    with state_lock:
        _stats_cache["ts"] = 0.0
        _stats_cache["data"].clear()


def get_user_purchase_stats(user_id):
    purchases = user_purchases.get(user_id, [])
    total_qty = 0
    total_amount = 0.0
    if isinstance(purchases, list):
        for p in purchases:
            if isinstance(p, dict):
                total_qty += int(p.get("qty", 1))
                try:
                    total_amount += float(p.get("amount", 0.0))
                except (TypeError, ValueError):
                    pass
    return total_qty, round(total_amount, 3)


def get_account_text(user, user_id, lang_code="en"):
    reg_date = user_reg_dates.get(user_id)
    if not reg_date:
        reg_date = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        user_reg_dates[user_id] = reg_date

    username = f"@{user.username}" if getattr(user, "username", None) else ("无" if lang_code == "zh" else "N/A")
    full_name = getattr(user, "first_name", "") or ""
    if getattr(user, "last_name", None):
        full_name = f"{full_name} {user.last_name}".strip()
    if not full_name:
        full_name = "User"

    balance_val = float(user_balances.get(user_id, 0.00))
    total_qty, total_amount = get_user_purchase_stats(user_id)

    if lang_code == "zh":
        return (
            f"🌈✨ <b>{fancy_text('个人中心')}</b> ✨🌈\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"🆔 TG ID: <code>{user.id}</code>\n"
            f"👤 用户名: <b>{username}</b>\n"
            f"📛 姓名: <b>{full_name}</b>\n"
            f"🕒 注册时间: <code>{reg_date}</code>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"📦 购买总数: <b>{total_qty}</b>\n"
            f"💸 消费总额: <b>{total_amount:.2f} USDT</b>\n"
            f"💎 当前余额: <b>{balance_val:.2f} USDT</b>"
        )

    return (
        f"🌈✨ <b>{fancy_text('Personal Center')}</b> ✨🌈\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🆔 TG ID: <code>{user.id}</code>\n"
        f"👤 Username: <b>{username}</b>\n"
        f"📛 Name: <b>{full_name}</b>\n"
        f"🕒 Registered: <code>{reg_date}</code>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📦 Total Qty: <b>{total_qty}</b>\n"
        f"💸 Total Spent: <b>{total_amount:.2f} USDT</b>\n"
        f"💎 Balance: <b>{balance_val:.2f} USDT</b>"
    )


# ----------------- FLASK WEB SERVER & WEBHOOK ROUTE -----------------
app = Flask(__name__)


@app.route("/")
def home():
    return "⚡ Colorful Super-Fast Telegram Bot Running!"


@app.route(f"/{WEBHOOK_SECRET}", methods=["POST"])
def webhook():
    if TELEGRAM_WEBHOOK_SECRET:
        if request.headers.get("X-Telegram-Bot-Api-Secret-Token") != TELEGRAM_WEBHOOK_SECRET:
            return "", 403
    if request.headers.get("content-type") == "application/json":
        json_string = request.get_data().decode("utf-8")
        update_executor.submit(_process_update_async, json_string)
        return "", 200
    return "", 403


def _process_update_async(json_string):
    try:
        update = telebot.types.Update.de_json(json_string)
        bot.process_new_updates([update])
    except Exception as e:
        print(f"Async update error: {e}")


# --------------------------------------------------------------------------
DEFAULT_REGIONS = {
    "reg_asia": {
        "title": "🔴⚡ Asian Countries ⚡ Direct Login + Agreement",
        "label_en": "Asian countries", "label_zh": "亚洲国家", "subtitle": "Direct login + agreement",
        "items": {
            "Bangladesh": {"code": "+880", "price": 1.50, "names": {"en": "Bangladesh", "zh": "孟加拉国"}, "accounts": [], "zip_files": []},
            "India": {"code": "+91", "price": 1.20, "names": {"en": "India", "zh": "印度"}, "accounts": [], "zip_files": []},
            "Pakistan": {"code": "+92", "price": 1.50, "names": {"en": "Pakistan", "zh": "巴基斯坦"}, "accounts": [], "zip_files": []},
            "Indonesia": {"code": "+62", "price": 2.20, "names": {"en": "Indonesia", "zh": "印度尼西亚"}, "accounts": [], "zip_files": []},
        },
    },
    "reg_europe": {"title": "🔵⚡ European Countries ⚡ Direct Login + Agreement", "label_en": "European countries", "label_zh": "欧洲国家", "subtitle": "Direct login + agreement", "items": {}},
    "reg_africa": {"title": "🟢⚡ African Countries ⚡ Direct Login + Agreement", "label_en": "African countries", "label_zh": "非洲国家", "subtitle": "Direct login + agreement", "items": {}},
    "reg_america": {
        "title": "🟡⚡ American Countries ⚡ Direct Login + Agreement",
        "label_en": "American Countries", "label_zh": "美洲国家", "subtitle": "Direct Login + Agreement",
        "items": {
            "Usa": {"code": "+1", "price": 3.00, "names": {"en": "USA", "zh": "美国"}, "accounts": [], "zip_files": []},
            "Brazil": {"code": "+55", "price": 2.00, "names": {"en": "Brazil", "zh": "巴西"}, "accounts": [], "zip_files": []},
        },
    },
    "reg_oceania": {"title": "🟣⚡ Oceania Countries ⚡ Direct Login + Agreement", "label_en": "Oceania countries", "label_zh": "大洋洲国家", "subtitle": "Direct login + agreement", "items": {}},
}


def make_default_regions_copy():
    return {
        r_key: {
            "title": r_val["title"], "label_en": r_val["label_en"], "label_zh": r_val["label_zh"], "subtitle": r_val["subtitle"],
            "items": {k: copy.deepcopy(v) for k, v in r_val["items"].items()},
        }
        for r_key, r_val in DEFAULT_REGIONS.items()
    }


product_inventory = {"Regions": make_default_regions_copy()}


def sync_others_to_regions():
    """Mirror Others (VPN with duration, Google Voice, Gmail -> Old/New Gmail) & live .txt stock into Select a Region."""
    regions = get_regions_dict(create_if_missing=True)
    mapping = [
        ("reg_vpn", "vpn", "🟠 VPN"),
        ("reg_gv", "gv", "🩵 Google Voice"),
        ("reg_gmail", "gmail", "🟤 Gmail"),
    ]
    for r_key, cat_key, title in mapping:
        cat = OTHERS_CATEGORIES.get(cat_key, {})
        region_items = {}
        if cat_key == "gmail" and isinstance(cat.get("subfolders"), dict):
            for s_key, s_data in cat["subfolders"].items():
                if not isinstance(s_data, dict):
                    continue
                s_title = s_data.get("title_en", s_key)
                for ik, iv in (s_data.get("items") or {}).items():
                    if not isinstance(iv, dict):
                        continue
                    iv.setdefault("stock_entries", [])
                    label = s_title
                    region_items[f"{s_key}__{ik}"] = {
                        "code": "",
                        "duration": "",
                        "price": float(iv.get("price", 0.0)),
                        "names": {"en": label, "zh": label},
                        "accounts": [],
                        "zip_files": [],
                        "stock_entries": iv["stock_entries"],
                        "is_others": True,
                        "others_cat": cat_key,
                        "others_sub": s_key,
                        "others_item_key": ik,
                    }
        else:
            for ik, iv in (cat.get("items") or {}).items():
                if not isinstance(iv, dict):
                    continue
                iv.setdefault("stock_entries", [])
                dur = iv.get("duration", "") if cat_key == "vpn" else ""
                label = iv.get("name", ik)
                region_items[ik] = {
                    "code": "",
                    "duration": dur,
                    "price": float(iv.get("price", 0.0)),
                    "names": {"en": label, "zh": label},
                    "accounts": [],
                    "zip_files": [],
                    "stock_entries": iv["stock_entries"],
                    "is_others": True,
                    "others_cat": cat_key,
                    "others_sub": None,
                    "others_item_key": ik,
                }
        regions[r_key] = {
            "title": title,
            "label_en": title,
            "label_zh": title,
            "subtitle": "Others category",
            "items": region_items,
            "is_others_region": True,
            "others_cat": cat_key,
        }
    invalidate_stats_cache()


def get_regions_dict(create_if_missing=False):
    global product_inventory
    if not isinstance(product_inventory, dict):
        if not create_if_missing:
            return {}
        product_inventory = {}
    regions = product_inventory.get("Regions")
    if not isinstance(regions, dict):
        if not create_if_missing:
            return {}
        regions = {}
        product_inventory["Regions"] = regions
    return regions


def get_region_items(region_key, create_if_missing=False):
    regions = get_regions_dict(create_if_missing=create_if_missing)
    region = regions.get(region_key)
    if not isinstance(region, dict):
        if not create_if_missing:
            return {}
        region = {"title": region_key, "label_en": region_key, "label_zh": region_key, "subtitle": "", "items": {}}
        regions[region_key] = region
    items = region.get("items")
    if not isinstance(items, dict):
        if not create_if_missing:
            return {}
        items = {}
        region["items"] = items
    return items


def find_country_in_regions(country_key, preferred_region=None):
    regions = get_regions_dict(create_if_missing=False)
    if preferred_region and preferred_region in regions:
        items = get_region_items(preferred_region, create_if_missing=False)
        if country_key in items and isinstance(items[country_key], dict):
            return preferred_region, items[country_key]
    for r_key in regions:
        items = get_region_items(r_key, create_if_missing=False)
        if country_key in items and isinstance(items[country_key], dict):
            return r_key, items[country_key]
    return None, None


def reorganize_inventory_by_region(inv):
    regions = inv.get("Regions")
    if not isinstance(regions, dict):
        return inv
    for r_key, r_def in DEFAULT_REGIONS.items():
        if r_key not in regions or not isinstance(regions[r_key], dict):
            regions[r_key] = {"title": r_def["title"], "label_en": r_def["label_en"], "label_zh": r_def["label_zh"], "subtitle": r_def["subtitle"], "items": {}}
        regions[r_key].setdefault("items", {})
    for r_key, r_data in list(regions.items()):
        if r_key in {"reg_vpn", "reg_gv", "reg_gmail"} or (isinstance(r_data, dict) and r_data.get("is_others_region")):
            continue
        items = r_data.get("items")
        if not isinstance(items, dict):
            continue
        for c_key, c_val in list(items.items()):
            c_code = c_val.get("code", "") if isinstance(c_val, dict) else ""
            target_region = detect_region_for_country(c_key, c_code, fallback_region=r_key)
            if target_region != r_key and target_region in regions:
                target_items = regions[target_region].setdefault("items", {})
                src_obj = items.pop(c_key)
                if c_key not in target_items:
                    target_items[c_key] = src_obj
                else:
                    dst = target_items[c_key]
                    if isinstance(dst, dict) and isinstance(src_obj, dict):
                        dst.setdefault("accounts", []).extend(src_obj.get("accounts", []))
                        dst.setdefault("zip_files", []).extend(src_obj.get("zip_files", []))
    invalidate_stats_cache()
    return inv


def normalize_inventory_structure(inv):
    if not isinstance(inv, dict):
        return reorganize_inventory_by_region({"Regions": make_default_regions_copy()})
    if "Regions" not in inv and "Countries" in inv and isinstance(inv["Countries"], dict):
        legacy_items = inv["Countries"].get("items", {})
        regions = make_default_regions_copy()
        if isinstance(legacy_items, dict):
            regions["reg_asia"]["items"].update(legacy_items)
        inv = {"Regions": regions}
    regions = inv.get("Regions")
    if not isinstance(regions, dict):
        regions = make_default_regions_copy()
        inv["Regions"] = regions
    for r_key, r_val in list(regions.items()):
        if not isinstance(r_val, dict):
            r_val = {"title": r_key, "items": {}}
            regions[r_key] = r_val
        r_val.setdefault("title", r_val.get("label_en") or r_key)
        items = r_val.get("items")
        if not isinstance(items, dict):
            items = {}
            r_val["items"] = items
        for c_key, c_val in list(items.items()):
            if not isinstance(c_val, dict):
                c_val = {"code": "", "price": 1.00, "names": {"en": c_key, "zh": format_country_display_name(c_key, c_key, "zh")}, "accounts": [], "zip_files": []}
                items[c_key] = c_val
            c_val.setdefault("accounts", [])
            c_val.setdefault("zip_files", [])
    return reorganize_inventory_by_region(inv)


# ----------------- FIREBASE HELPER FUNCTIONS -----------------
def fb_get(path):
    try:
        response = http_session.get(f"{FIREBASE_URL}/{path}.json", timeout=12)
        if response.status_code == 200:
            return response.json()
    except Exception as e:
        print(f"Firebase GET Error ({path}): {e}")
    return None


def fb_put(path, data, sync=False):
    if sync:
        try:
            response = http_session.put(f"{FIREBASE_URL}/{path}.json", json=data, timeout=15)
            return response.status_code == 200
        except Exception as e:
            print(f"Firebase PUT Error ({path}): {e}")
            return False
    try:
        _fb_write_queue.put_nowait(("put", path, copy.deepcopy(data)))
        return True
    except queue.Full:
        return fb_put(path, data, sync=True)


def fb_delete(path, sync=False):
    if sync:
        try:
            response = http_session.delete(f"{FIREBASE_URL}/{path}.json", timeout=12)
            return response.status_code == 200
        except Exception as e:
            print(f"Firebase DELETE Error ({path}): {e}")
            return False
    try:
        _fb_write_queue.put_nowait(("delete", path, None))
        return True
    except queue.Full:
        return fb_delete(path, sync=True)


def save_telegram_shop_settings():
    fb_put("telegram_shop_settings", {
        "premium_plans": PREMIUM_PLANS,
        "stars_plans": STARS_PLANS,
        "premium_media": PREMIUM_MEDIA,
        "stars_media": STARS_MEDIA,
    })


def save_others_shop_settings():
    sync_others_to_regions()
    fb_put("others_shop_settings", OTHERS_CATEGORIES)


def load_others_shop_settings():
    global OTHERS_CATEGORIES
    data = fb_get("others_shop_settings")
    if isinstance(data, dict):
        for cat_key, default_cat in OTHERS_CATEGORIES.items():
            loaded = data.get(cat_key)
            if isinstance(loaded, dict):
                default_cat["title_en"] = loaded.get("title_en", default_cat["title_en"])
                default_cat["title_zh"] = loaded.get("title_zh", default_cat["title_zh"])
                if isinstance(loaded.get("items"), dict):
                    for ik, iv in loaded["items"].items():
                        if isinstance(iv, dict):
                            iv.setdefault("stock_entries", [])
                            if cat_key == "vpn":
                                iv.setdefault("duration", "30 days")
                    default_cat["items"] = loaded["items"]
                if "subfolders" in default_cat and isinstance(loaded.get("subfolders"), dict):
                    for s_key, s_def in default_cat["subfolders"].items():
                        s_loaded = loaded["subfolders"].get(s_key)
                        if isinstance(s_loaded, dict) and isinstance(s_loaded.get("items"), dict):
                            for ik, iv in s_loaded["items"].items():
                                if isinstance(iv, dict):
                                    iv.setdefault("stock_entries", [])
                            s_def["items"] = s_loaded["items"]
    sync_others_to_regions()


def _safe_int_dict(raw, caster):
    out = {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        if v is None:
            continue
        try:
            out[int(k)] = caster(v)
        except (TypeError, ValueError):
            continue
    return out


def load_data_from_firebase():
    global user_balances, user_purchases, user_deposits, user_reg_dates, user_languages, all_users
    global product_inventory, SUPPORT_USERNAMES, CHANNEL_USERNAME, pending_deposits, used_txids
    global USDT_TRC20_ADDRESS, USDT_BEP20_ADDRESS, MIN_DEPOSIT_TRC20, MIN_DEPOSIT_BEP20
    global PREMIUM_PLANS, STARS_PLANS, PREMIUM_MEDIA, STARS_MEDIA
    global ADMIN_PANEL_ENABLED, ADMIN_PANEL_NOTE, USER_DEPOSIT_ENABLED, USER_DEPOSIT_NOTE

    user_balances = _safe_int_dict(fb_get("user_balances"), float)
    user_purchases = _safe_int_dict(fb_get("user_purchases"), lambda v: v)
    user_deposits = _safe_int_dict(fb_get("user_deposits"), lambda v: v)
    user_reg_dates = _safe_int_dict(fb_get("user_reg_dates"), str)
    user_languages = _safe_int_dict(fb_get("user_languages"), str)

    u = fb_get("all_users")
    if isinstance(u, dict):
        parsed_users = set()
        for k, v in u.items():
            if v:
                try:
                    parsed_users.add(int(k))
                except (TypeError, ValueError):
                    continue
        all_users = parsed_users

    pd = fb_get("pending_deposits")
    if isinstance(pd, dict):
        pending_deposits = pd
    tx = fb_get("used_txids")
    if isinstance(tx, list):
        used_txids = set(str(x).lower() for x in tx if x)
    elif isinstance(tx, dict):
        used_txids = set(str(v["txid"] if isinstance(v, dict) and v.get("txid") else k).lower() for k, v in tx.items())
    inv = fb_get("product_inventory")
    if isinstance(inv, dict):
        product_inventory = normalize_inventory_structure(inv)
    sup_list = fb_get("support_usernames")
    if isinstance(sup_list, list) and sup_list:
        SUPPORT_USERNAMES = [u if str(u).startswith("@") else f"@{u}" for u in sup_list if u]
    ch = fb_get("channel_username")
    if isinstance(ch, str) and ch.strip():
        CHANNEL_USERNAME = ch.strip() if ch.strip().startswith("@") else f"@{ch.strip()}"
    pay_cfg = fb_get("payment_settings")
    if isinstance(pay_cfg, dict):
        if isinstance(pay_cfg.get("trc20_address"), str) and pay_cfg["trc20_address"].strip():
            USDT_TRC20_ADDRESS = pay_cfg["trc20_address"].strip()
        if isinstance(pay_cfg.get("bep20_address"), str) and pay_cfg["bep20_address"].strip():
            USDT_BEP20_ADDRESS = pay_cfg["bep20_address"].strip()
        for key_name, attr_name in [("min_deposit_trc20", "MIN_DEPOSIT_TRC20"), ("min_deposit_bep20", "MIN_DEPOSIT_BEP20")]:
            raw_v = pay_cfg.get(key_name, pay_cfg.get("min_deposit"))
            if raw_v is not None:
                try:
                    val = float(raw_v)
                    if val > 0:
                        globals()[attr_name] = round(val, 2)
                except (TypeError, ValueError):
                    pass
    tg_cfg = fb_get("telegram_shop_settings")
    if isinstance(tg_cfg, dict):
        if isinstance(tg_cfg.get("premium_plans"), dict) and tg_cfg["premium_plans"]:
            PREMIUM_PLANS = tg_cfg["premium_plans"]
        if isinstance(tg_cfg.get("stars_plans"), dict) and tg_cfg["stars_plans"]:
            STARS_PLANS = tg_cfg["stars_plans"]
        if isinstance(tg_cfg.get("premium_media"), dict):
            PREMIUM_MEDIA = {"type": tg_cfg["premium_media"].get("type"), "file_id": tg_cfg["premium_media"].get("file_id")}
        if isinstance(tg_cfg.get("stars_media"), dict):
            STARS_MEDIA = {"type": tg_cfg["stars_media"].get("type"), "file_id": tg_cfg["stars_media"].get("file_id")}
    ctrl = fb_get("panel_deposit_control")
    if isinstance(ctrl, dict):
        if "admin_panel_enabled" in ctrl:
            ADMIN_PANEL_ENABLED = bool(ctrl["admin_panel_enabled"])
        if isinstance(ctrl.get("admin_panel_note"), str) and ctrl["admin_panel_note"].strip():
            ADMIN_PANEL_NOTE = ctrl["admin_panel_note"].strip()
        if "user_deposit_enabled" in ctrl:
            USER_DEPOSIT_ENABLED = bool(ctrl["user_deposit_enabled"])
        if isinstance(ctrl.get("user_deposit_note"), str) and ctrl["user_deposit_note"].strip():
            USER_DEPOSIT_NOTE = ctrl["user_deposit_note"].strip()

    load_others_shop_settings()


def ensure_user_registered(user_id):
    is_new = user_id not in all_users
    all_users.add(user_id)
    user_balances.setdefault(user_id, 0.00)
    user_purchases.setdefault(user_id, [])
    user_deposits.setdefault(user_id, [])
    if user_id not in user_reg_dates or not user_reg_dates[user_id]:
        user_reg_dates[user_id] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    if is_new:
        save_user_data(user_id)


def save_user_data(user_id, sync=False):
    fb_put(f"user_balances/{user_id}", user_balances.get(user_id, 0.0), sync=sync)
    fb_put(f"user_purchases/{user_id}", user_purchases.get(user_id, []), sync=sync)
    fb_put(f"user_deposits/{user_id}", user_deposits.get(user_id, []), sync=sync)
    fb_put(f"user_reg_dates/{user_id}", user_reg_dates.get(user_id, ""), sync=sync)
    fb_put(f"user_languages/{user_id}", user_languages.get(user_id, "en"), sync=sync)
    fb_put(f"all_users/{user_id}", True, sync=sync)


def save_inventory(sync=False):
    invalidate_stats_cache()
    return fb_put("product_inventory", product_inventory, sync=sync)


def save_support():
    fb_put("support_usernames", SUPPORT_USERNAMES)
    fb_put("channel_username", CHANNEL_USERNAME)


def save_payment_settings():
    return fb_put("payment_settings", {
        "trc20_address": USDT_TRC20_ADDRESS,
        "bep20_address": USDT_BEP20_ADDRESS,
        "min_deposit_trc20": float(MIN_DEPOSIT_TRC20),
        "min_deposit_bep20": float(MIN_DEPOSIT_BEP20),
    })


def save_pending_deposit(dep_id, data):
    fb_put(f"pending_deposits/{dep_id}", data)


def remove_pending_deposit(dep_id):
    fb_delete(f"pending_deposits/{dep_id}")


def _txid_key(txid: str) -> str:
    return base64.urlsafe_b64encode(txid.strip().lower().encode("utf-8")).decode("ascii").rstrip("=")


def mark_txid_used(txid: str):
    clean = txid.strip().lower()
    used_txids.add(clean)
    fb_put(f"used_txids/{_txid_key(clean)}", {"txid": txid.strip(), "ts": time.time()})


def unmark_txid_used(txid: str):
    clean = txid.strip().lower()
    used_txids.discard(clean)
    fb_delete(f"used_txids/{_txid_key(clean)}")


print("Initializing & Loading data from Firebase...")
load_data_from_firebase()


def setup_bot_startup():
    try:
        commands = [telebot.types.BotCommand("/start", "⚡ Restart Bot & Open Menu")]
        bot.set_my_commands(commands)
        if RENDER_URL and os.environ.get("SKIP_WEBHOOK_SETUP", "0") != "1":
            clean_render_url = RENDER_URL.rstrip("/")
            current_webhook = bot.get_webhook_info().url
            target_webhook = f"{clean_render_url}/{WEBHOOK_SECRET}"
            if current_webhook != target_webhook:
                bot.remove_webhook()
                time.sleep(0.3)
                kwargs = {"url": target_webhook, "max_connections": 80}
                if TELEGRAM_WEBHOOK_SECRET:
                    kwargs["secret_token"] = TELEGRAM_WEBHOOK_SECRET
                bot.set_webhook(**kwargs)
                print(f"Webhook set to: {target_webhook}")
    except Exception as e:
        print(f"Startup webhook/command setup warning: {e}")


setup_bot_startup()


def format_premium_showcase_text(lang_code="en"):
    lines = []
    for key in ["p1", "p2", "p3"]:
        plan = PREMIUM_PLANS.get(key, {})
        m = int(plan.get("months", 3))
        pr = float(plan.get("price", 0.0))
        m_txt = f"{m} 个月" if lang_code == "zh" else f"{m} months"
        lines.append(f"🔥 {fancy_text(m_txt)} · {pr:.3f} USDT")
    footer = (
        "请选择接收对象，订单由团队人工处理。"
        if lang_code == "zh"
        else "Choose a recipient. Orders are fulfilled manually by our team."
    )
    return f"💎 <b>{fancy_text('Telegram Premium')}</b>\n\n" + "\n".join(lines) + f"\n\n{footer}"


def format_stars_showcase_text(lang_code="en", recipient_label=None):
    if STARS_PLANS.get("s1") and int(STARS_PLANS["s1"].get("stars", 0)) > 0:
        unit_price = float(STARS_PLANS["s1"]["price"]) / int(STARS_PLANS["s1"]["stars"])
    else:
        unit_price = STARS_UNIT_PRICE

    lines = []
    for key in sorted(STARS_PLANS.keys(), key=lambda k: int(STARS_PLANS[k].get("stars", 0))):
        plan = STARS_PLANS.get(key, {})
        st = int(plan.get("stars", 0))
        pr = float(plan.get("price", 0.0))
        lines.append(f"🌟 {st} = {pr:.3f} USDT")

    rec_line = f"\n👤 Recipient: <code>{recipient_label}</code>" if recipient_label else ""
    footer = (
        "请选择接收对象，订单由团队人工处理。"
        if lang_code == "zh"
        else "Choose a recipient. Orders are fulfilled manually by our team."
    )
    return (
        f"🌟 <b>{fancy_text('Telegram Stars')}</b>\n"
        f"{unit_price:.3f} USDT / Star\n\n"
        + "\n".join(lines)
        + f"{rec_line}\n\n{footer}"
    )


LANG = {
    "en": {
        "welcome": (
            "🌈⚡ <b>TURBO STORE V2</b> ⚡🌈\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "✅🟢 <b>Our store business</b>\n\n"
            "Aircraft number, agreement number, direct landing number (tdata) wholesale/retail! Wholesale price for one ❗️ Open an airplane membership\n"
            "One-month membership, three-month membership, half-year membership, one-year membership\n\n"
            "❗️🟡 For unused products from our store, please purchase a small amount for testing first to avoid unnecessary disputes! Thank you for your cooperation!\n\n"
            "❗️🔴 <b>Disclaimer:</b> All products in this store are for entertainment testing only and may not be used for illegal activities! Please comply with local laws and regulations!\n\n"
            "✅🔵 <b>Recent risk control has been serious, special friendly reminder</b>\n\n"
            "‼️🟣 Batch pickup is completed, please check the account status according to the proportion\n"
            "‼️🟠 If there is any problem with your account, please leave a message within two hours and I will handle it. It will not expire soon.\n"
            "    Do not accept after-sales service after use\n"
            "All accounts,‼️🟢 <b>After-sales time: First login completed within one hour after purchase</b>‼️\n\n"
            "After-sales standards: include first sign-in, two-way, dead account, frozen. Regarding the situation where the number is lost within seconds after the account is added, please pick up a small amount to test first. If it is normal, you can continue to purchase‼️\n"
            "----------&gt;&gt;&lt;&lt;------------\n"
            "👤 <b>{user_name}</b>\n"
            "{contact_block}"
        ),
        "products": "🛍️🌈 <b>Select a Region</b> 🌈🛍️\n━━━━━━━━━━━━━━━━━━\n🟢 In Stock   🟡 Low Stock   🔴 Sold Out\n⚠️ <i>Test a small quantity first; no post-use refund.</i>",
        "region_countries": "📁 {region_name}\n━━━━━━━━━━━━━━━━━━\n🌍 <b>Select a country / item:</b>",
        "deposit": "💎💳 <b>Select Deposit Amount (USDT):</b>",
        "support": "🎧💙 <b>Support Center</b>\n━━━━━━━━━━━━━━━━━━\n{contact_block}",
        "stars": "🌈🌈 <b>Shop balance synced</b> 🌈🌈\n\n🎁 <b>24/7 activation</b> 🎁 <b>Official delivery</b>",
        "buy_premium_btn": "💎 Buy Premium",
        "buy_stars_btn": "🌟 Buy Stars",
        "language": "🌐💜 <b>Language Settings</b>\n\nTap below to switch language:",
        "menu_products": "🛍️ Products", "menu_account": "👤 Account", "menu_lang": "🌐 Language",
        "menu_balance": "💰 Balance", "menu_support": "💬 Support", "menu_stars": "⭐ Stars & Premium",
        "menu_admin": "🛠️ Admin Panel", "back": "◀️ Back", "main_menu": "🏠 Main Menu",
        "other_amt": "✏️ Other Amount", "other_qty": "✏️ Other Qty", "cancel": "✖️ Cancel",
        "insufficient_stock": "❌ Insufficient stock! Available: <b>{stock}</b>",
        "insufficient_balance": "❌ Insufficient balance!\nRequired: <b>${required:.2f}</b>\nBalance: <b>${balance:.2f}</b>",
        "deposit_select_amt": "💎 Enter custom deposit (USDT, Min <b>${min_limit:.2f}</b>):",
        "min_network": "❌ Minimum deposit for this network is ${min_limit:.2f}!",
        "min_deposit_err": "❌ Minimum deposit is ${min_limit:.2f}. Try again:",
        "invalid_amount": "❌ Invalid number (e.g., 2 or 10):",
        "selected_amount_pay": "💎 Selected: <b>${amount:.2f} USDT</b>\n\nChoose payment network:",
        "pay_trc20": "🟢 USDT (TRC20) · Min ${min_limit:.2f}",
        "pay_bep20": "🟡 USDT (BEP20) · Min ${min_limit:.2f}",
        "send_txid_btn": "📤 Send Order ID / TxID",
        "txid_prompt": "📤 Send payment TxID / Order ID or screenshot:\n\nOrder: <code>{order_id}</code>",
        "proof_sent": "✅ Proof sent to admin! Verification in progress.",
        "txid_used": "❌ This TxID / Order ID was already used!",
        "country_detail": "{badge} {flag} <b>{name}</b>{code_part}\n━━━━━━━━━━━━━━━━━━\n💵 Price: <b>${price:.2f}</b>\n📦 Stock: <b>{stock}</b>{duration_line}\n━━━━━━━━━━━━━━━━━━",
        "select_qty_btn": "🛒 Select Quantity", "qty_header": "🔢 {flag} <b>{name}</b> — Choose quantity:",
        "enter_custom_qty": "🔢 Enter quantity (e.g., 4, 15):", "invalid_qty_zero": "❌ Enter a number greater than 0:",
        "invalid_qty_num": "❌ Invalid integer!", "product_not_found": "❌ Product not found.",
        "deliver_zip_caption": "✅🎉 <b>Purchase Successful!</b>\n━━━━━━━━━━━━━━━━━━\n{flag} Country: <b>{name}</b>\n📦 File: <code>{file}</code>\n🔐 2FA / ZIP Pass: <code>{tfa}</code>\n💵 Paid: <b>${price:.2f}</b>\n💎 Balance: <b>${balance:.2f}</b>",
        "deliver_acc_text": "✅🎉 <b>Purchase Successful!</b>\n━━━━━━━━━━━━━━━━━━\n{flag} Country: <b>{name}</b>\n📱 Number: <code>{num}</code>\n🔐 2FA: <code>{tfa}</code>\n💵 Paid: <b>${price:.2f}</b>\n💎 Balance: <b>${balance:.2f}</b>",
        "deliver_err": "❌ Delivery error: {err}", "cancel_op": "✖️ Operation cancelled.",
        "dep_accepted_user": "✅🎉 Deposit approved! <b>${amount:.2f} USDT</b> credited.",
        "dep_rejected_user": "❌ Deposit rejected. Order: <code>{order_id}</code>",
        "order_box": "🟢⚡ <b>ORDER CREATED</b> · <code>{currency}</code>\n━━━━━━━━━━━━━━━━━━\n💸 Send    · <code>{send_num}</code> USDT\n💎 Credit  · <b>{credit}</b>\n🧾 Order   · <code>{order_id}</code>\n🌐 Network · <b>{network}</b>\n🏦 Address · <code>{address}</code>\n🕒 Time    · <code>{expires}</code>\n━━━━━━━━━━━━━━━━━━\nSend exact <b>{send_val}</b> on <b>{network}</b> only.",
    },
    "zh": {
        "welcome": (
            "🌈⚡ <b>极速商城 V2</b> ⚡🌈\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "✅🟢 <b>本店业务</b>\n\n"
            "飞机号、协议号、直登号（tdata）批发/零售！单件批发价 ❗️ 开通飞机会员\n"
            "月度会员、季度会员、半年会员、年度会员\n\n"
            "❗️🟡 本店未使用商品请先少量购买测试，以避免不必要的纠纷！感谢您的配合！\n\n"
            "❗️🔴 <b>免责声明：</b>本店所有商品仅限娱乐测试，不得用于任何违法活动！请遵守当地法律法规！\n\n"
            "✅🔵 <b>近期风控较严，特别友情提醒</b>\n\n"
            "‼️🟣 批次提取完成后，请按比例检查账号状态\n"
            "‼️🟠 账号如有问题请在两小时内留言处理，不会很快过期。\n"
            "    使用后不接受售后服务\n"
            "所有账号，‼️🟢 <b>售后时间：购买后一小时内完成首次登录</b>‼️\n\n"
            "售后标准：包括首登、双重验证、死号、冻结。如出现加号后几秒掉号的情况，请先少量提取测试，正常后再继续购买‼️\n"
            "----------&gt;&gt;&lt;&lt;------------\n"
            "👤 <b>{user_name}</b>\n"
            "{contact_block}"
        ),
        "products": "🛍️🌈 <b>请选择地区</b> 🌈🛍️\n━━━━━━━━━━━━━━━━━━\n🟢 库存充足   🟡 库存偏少   🔴 已售罄\n⚠️ <i>请先少量测试，使用后不退换。</i>",
        "region_countries": "📁 {region_name}\n━━━━━━━━━━━━━━━━━━\n🌍 <b>请选择国家 / 商品：</b>",
        "deposit": "💎💳 <b>请选择充值金额 (USDT)：</b>",
        "support": "🎧💙 <b>支持中心</b>\n━━━━━━━━━━━━━━━━━━\n{contact_block}",
        "stars": "🌈🌈 <b>商城余额已同步</b> 🌈🌈\n\n🎁 <b>24/7 自动激活</b> 🎁 <b>官方直充</b>",
        "buy_premium_btn": "💎 Buy Premium",
        "buy_stars_btn": "🌟 Buy Stars",
        "language": "🌐💜 <b>语言设置</b>\n\n点击下方按钮切换语言：",
        "menu_products": "🛍️ 产品", "menu_account": "👤 账户", "menu_lang": "🌐 语言",
        "menu_balance": "💰 余额", "menu_support": "💬 客服", "menu_stars": "⭐ 星星与会员",
        "menu_admin": "🛠️ 管理面板", "back": "◀️ 返回", "main_menu": "🏠 主菜单",
        "other_amt": "✏️ 其他金额", "other_qty": "✏️ 其他数量", "cancel": "✖️ 取消",
        "insufficient_stock": "❌ 库存不足！剩余：<b>{stock}</b>",
        "insufficient_balance": "❌ 余额不足！\n需要：<b>${required:.2f}</b>\n当前：<b>${balance:.2f}</b>",
        "deposit_select_amt": "💎 输入自定义充值金额 (USDT，最低 <b>${min_limit:.2f}</b>)：",
        "min_network": "❌ 该网络最低充值 ${min_limit:.2f}！",
        "min_deposit_err": "❌ 最低充值 ${min_limit:.2f}，请重新输入：",
        "invalid_amount": "❌ 数字无效（如 2 或 10）：",
        "selected_amount_pay": "💎 已选：<b>${amount:.2f} USDT</b>\n\n请选择付款网络：",
        "pay_trc20": "🟢 USDT (TRC20) · 最低 ${min_limit:.2f}",
        "pay_bep20": "🟡 USDT (BEP20) · 最低 ${min_limit:.2f}",
        "send_txid_btn": "📤 发送订单号 / TxID",
        "txid_prompt": "📤 请发送交易单号 (TxID) 或截图：\n\n订单：<code>{order_id}</code>",
        "proof_sent": "✅ 凭证已提交，请等待管理员审核。",
        "txid_used": "❌ 该 TxID / 订单号已被使用！",
        "country_detail": "{badge} {flag} <b>{name}</b>{code_part}\n━━━━━━━━━━━━━━━━━━\n💵 单价：<b>${price:.2f}</b>\n📦 库存：<b>{stock}</b>{duration_line}\n━━━━━━━━━━━━━━━━━━",
        "select_qty_btn": "🛒 选择数量", "qty_header": "🔢 {flag} <b>{name}</b> — 选择数量：",
        "enter_custom_qty": "🔢 请输入数量（如 4、15）：", "invalid_qty_zero": "❌ 请输入大于 0 的整数：",
        "invalid_qty_num": "❌ 数字无效！", "product_not_found": "❌ 未找到该产品。",
        "deliver_zip_caption": "✅🎉 <b>购买成功！</b>\n━━━━━━━━━━━━━━━━━━\n{flag} 国家：<b>{name}</b>\n📦 文件：<code>{file}</code>\n🔐 2FA / 密码：<code>{tfa}</code>\n💵 实付：<b>${price:.2f}</b>\n💎 余额：<b>${balance:.2f}</b>",
        "deliver_acc_text": "✅🎉 <b>购买成功！</b>\n━━━━━━━━━━━━━━━━━━\n{flag} 国家：<b>{name}</b>\n📱 号码：<code>{num}</code>\n🔐 2FA：<code>{tfa}</code>\n💵 实付：<b>${price:.2f}</b>\n💎 余额：<b>${balance:.2f}</b>",
        "deliver_err": "❌ 发货失败：{err}", "cancel_op": "✖️ 已取消。",
        "dep_accepted_user": "✅🎉 充值已到账：<b>${amount:.2f} USDT</b>！",
        "dep_rejected_user": "❌ 充值被拒绝，订单：<code>{order_id}</code>",
        "order_box": "🟢⚡ <b>订单已创建</b> · <code>{currency}</code>\n━━━━━━━━━━━━━━━━━━\n💸 转账金额 · <code>{send_num}</code> USDT\n💎 到账金额 · <b>{credit}</b>\n🧾 订单编号 · <code>{order_id}</code>\n🌐 网络类型 · <b>{network}</b>\n🏦 收款地址 · <code>{address}</code>\n🕒 创建时间 · <code>{expires}</code>\n━━━━━━━━━━━━━━━━━━\n请仅通过 <b>{network}</b> 转账 <b>{send_val}</b>。",
    },
}


# ----------------- FORCE JOIN HELPERS (en / zh only) -----------------
def _normalize_channel_target(channel_value):
    val = str(channel_value or "").strip()
    if not val:
        return None, None
    if val.startswith("https://t.me/") or val.startswith("http://t.me/"):
        slug = val.split("/", 3)[-1].split("?")[0].strip("/")
        if slug.startswith("+"):
            return None, val
        return f"@{slug}", val
    if val.startswith("@"):
        return val, f"https://t.me/{val[1:]}"
    if val.lstrip("-").isdigit():
        return int(val), None
    return f"@{val}", f"https://t.me/{val}"


def is_user_joined_channel(user_id):
    if is_admin(user_id):
        return True
    chat_target, _ = _normalize_channel_target(FORCE_JOIN_CHANNEL)
    if not chat_target:
        return True
    try:
        member = bot.get_chat_member(chat_target, user_id)
        return member.status in {"creator", "administrator", "member", "restricted"}
    except Exception as e:
        print(f"Force-join check warning ({chat_target}, {user_id}): {e}")
        return False


def get_force_join_keyboard(user_id):
    lang_code = get_lang(user_id)
    _, join_url = _normalize_channel_target(FORCE_JOIN_CHANNEL)
    markup = types.InlineKeyboardMarkup(row_width=1)
    if join_url:
        join_txt = "📢 加入频道" if lang_code == "zh" else "📢 Join Channel"
        markup.add(types.InlineKeyboardButton(colored_btn(join_txt, 0), url=join_url))
    check_txt = "✅ 已加入（验证）" if lang_code == "zh" else "✅ Joined — Verify"
    markup.add(types.InlineKeyboardButton(colored_btn(check_txt, 1), callback_data="verify_channel_join"))
    return markup


def send_force_join_prompt(chat_id, user_id):
    lang_code = get_lang(user_id)
    display_ch = FORCE_JOIN_CHANNEL if FORCE_JOIN_CHANNEL.startswith("@") else CHANNEL_USERNAME
    if lang_code == "zh":
        text = f"🔒 <b>请先加入频道</b>\n━━━━━━━━━━━━━━━━━━\n使用机器人前必须先加入 <code>{display_ch}</code>。\n加入后点击下方按钮验证。"
    else:
        text = f"🔒 <b>Channel Membership Required</b>\n━━━━━━━━━━━━━━━━━━\nPlease join <code>{display_ch}</code> before using this bot, then tap Verify."
    bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=get_force_join_keyboard(user_id))


def get_lang(user_id):
    return user_languages.get(user_id, "en")


def send_welcome_to(chat_id, tg_user):
    user_id = tg_user.id
    with state_lock:
        user_states.pop(user_id, None)
    ensure_user_registered(user_id)
    if not is_user_joined_channel(user_id):
        send_force_join_prompt(chat_id, user_id)
        return
    lang_code = get_lang(user_id)
    user_name = tg_user.first_name or ("用户" if lang_code == "zh" else "User")
    welcome_text = LANG[lang_code]["welcome"].format(
        user_name=fancy_text(user_name),
        contact_block=format_support_channel_block(lang_code),
    )
    bot.send_message(
        chat_id,
        welcome_text,
        parse_mode="HTML",
        disable_web_page_preview=True,
        reply_markup=get_main_menu_keyboard(user_id),
    )


def get_stars_premium_keyboard(user_id):
    t = LANG[get_lang(user_id)]
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton(colored_btn(t["buy_premium_btn"], 0), callback_data="sp_premium_showcase"),
        types.InlineKeyboardButton(colored_btn(t["buy_stars_btn"], 1), callback_data="sp_stars_menu"),
    )
    return markup


def get_premium_recipient_keyboard(user_id):
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton(colored_btn("💎 For myself", 0), callback_data="prem_rec_self"),
        types.InlineKeyboardButton(colored_btn("🎁 For others", 1), callback_data="prem_rec_other"),
    )
    markup.add(types.InlineKeyboardButton(colored_btn("⛔ Close", 2), callback_data="sp_close"))
    return markup


def get_stars_recipient_keyboard(user_id):
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton(colored_btn("💎 For myself", 0), callback_data="stars_rec_self"),
        types.InlineKeyboardButton(colored_btn("🎁 For others", 1), callback_data="stars_rec_other"),
    )
    markup.add(types.InlineKeyboardButton(colored_btn("⛔ Close", 2), callback_data="sp_close"))
    return markup


def get_premium_plan_select_keyboard(recipient_label, user_id):
    lang_code = get_lang(user_id)
    markup = types.InlineKeyboardMarkup(row_width=1)
    for idx, key in enumerate(["p1", "p2", "p3"]):
        plan = PREMIUM_PLANS.get(key, {})
        m = int(plan.get("months", 3))
        pr = float(plan.get("price", 0.0))
        label = f"{m} 个月" if lang_code == "zh" else f"{m} months"
        markup.add(types.InlineKeyboardButton(colored_btn(f"🔥 {label} · {pr:.3f} USDT", idx), callback_data=f"prem_buy_{key}"))
    markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text(LANG[lang_code]['back'])}", callback_data="sp_premium_showcase"))
    return markup


def get_stars_packages_keyboard(user_id):
    t = LANG[get_lang(user_id)]
    markup = types.InlineKeyboardMarkup(row_width=1)
    for idx, key in enumerate(sorted(STARS_PLANS.keys(), key=lambda k: int(STARS_PLANS[k].get("stars", 0)))):
        plan = STARS_PLANS.get(key, {})
        st = int(plan.get("stars", 100))
        pr = float(plan.get("price", 0.0))
        markup.add(types.InlineKeyboardButton(colored_btn(f"🌟 {st} · {pr:.3f} USDT", idx), callback_data=f"sp_buy_stars_{key}"))
    markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text(t['back'])}", callback_data="sp_stars_menu"))
    return markup


def _send_or_edit_shop_media(chat_id, user_id, text, reply_markup, media_cfg, fallback_banner="", edit_message=None):
    m_type = (media_cfg or {}).get("type")
    m_fid = (media_cfg or {}).get("file_id")

    if edit_message is not None:
        try:
            if m_type == "animation" and m_fid:
                media = types.InputMediaAnimation(media=m_fid, caption=text, parse_mode="HTML")
                bot.edit_message_media(media=media, chat_id=edit_message.chat.id, message_id=edit_message.message_id, reply_markup=reply_markup)
                return
            if m_type == "photo" and m_fid:
                media = types.InputMediaPhoto(media=m_fid, caption=text, parse_mode="HTML")
                bot.edit_message_media(media=media, chat_id=edit_message.chat.id, message_id=edit_message.message_id, reply_markup=reply_markup)
                return
            if getattr(edit_message, "content_type", None) in {"photo", "animation"}:
                bot.edit_message_caption(caption=text, chat_id=edit_message.chat.id, message_id=edit_message.message_id, parse_mode="HTML", reply_markup=reply_markup)
                return
            bot.edit_message_text(text, edit_message.chat.id, edit_message.message_id, parse_mode="HTML", reply_markup=reply_markup)
            return
        except Exception:
            try:
                bot.delete_message(edit_message.chat.id, edit_message.message_id)
            except Exception:
                pass

    if m_type == "animation" and m_fid:
        bot.send_animation(chat_id, m_fid, caption=text, parse_mode="HTML", reply_markup=reply_markup)
        return
    if m_type == "photo" and m_fid:
        bot.send_photo(chat_id, m_fid, caption=text, parse_mode="HTML", reply_markup=reply_markup)
        return
    if fallback_banner:
        try:
            bot.send_photo(chat_id, fallback_banner, caption=text, parse_mode="HTML", reply_markup=reply_markup)
            return
        except Exception:
            pass
    bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=reply_markup)


def get_admin_tg_premium_keyboard(user_id):
    t = LANG[get_lang(user_id)]
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton(colored_btn("💎 Buy Premium (Months & Price Edit)", 0), callback_data="admin_tg_prem_menu"),
        types.InlineKeyboardButton(colored_btn("🎬 Upload Premium GIF/Photo", 1), callback_data="admin_upload_prem_media"),
        types.InlineKeyboardButton(colored_btn("🗑️ Clear Premium Media", 2), callback_data="admin_clear_prem_media"),
        types.InlineKeyboardButton(colored_btn("🌟 Buy Stars (Star & Price Edit)", 0), callback_data="admin_tg_stars_menu"),
        types.InlineKeyboardButton(colored_btn("🎬 Upload Stars GIF/Photo", 1), callback_data="admin_upload_stars_media"),
        types.InlineKeyboardButton(colored_btn("🗑️ Clear Stars Media", 2), callback_data="admin_clear_stars_media"),
        types.InlineKeyboardButton(f"🟦 < {fancy_text(t['back'])}", callback_data="admin_back"),
    )
    return markup


def get_admin_tg_prem_plans_keyboard(user_id):
    markup = types.InlineKeyboardMarkup(row_width=1)
    for idx, key in enumerate(["p1", "p2", "p3"]):
        plan = PREMIUM_PLANS.get(key, {})
        m = int(plan.get("months", 3))
        pr = float(plan.get("price", 0.0))
        markup.add(
            types.InlineKeyboardButton(colored_btn(f"✏️ Edit Months ({m}m)", idx), callback_data=f"adm_edit_pm_{key}"),
            types.InlineKeyboardButton(colored_btn(f"💵 Edit Price (${pr:.2f})", idx + 1), callback_data=f"adm_edit_pp_{key}"),
        )
    markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text('Back')}", callback_data="admin_tg_premium"))
    return markup


def get_admin_tg_stars_plans_keyboard(user_id):
    markup = types.InlineKeyboardMarkup(row_width=1)
    for idx, key in enumerate(sorted(STARS_PLANS.keys(), key=lambda k: int(STARS_PLANS[k].get("stars", 0)))):
        plan = STARS_PLANS.get(key, {})
        st = int(plan.get("stars", 100))
        pr = float(plan.get("price", 0.0))
        markup.add(
            types.InlineKeyboardButton(colored_btn(f"✏️ Edit Stars ({st})", idx), callback_data=f"adm_edit_ss_{key}"),
            types.InlineKeyboardButton(colored_btn(f"💵 Edit Star Price (${pr:.3f})", idx + 1), callback_data=f"adm_edit_sp_{key}"),
        )
    markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text('Back')}", callback_data="admin_tg_premium"))
    return markup


def get_admin_others_folder_keyboard(user_id):
    t = LANG[get_lang(user_id)]
    markup = types.InlineKeyboardMarkup(row_width=1)
    for idx, (cat_key, cat_data) in enumerate(OTHERS_CATEGORIES.items()):
        if cat_key == "gmail" and isinstance(cat_data.get("subfolders"), dict):
            total_gm = sum(len(s.get("items", {})) for s in cat_data["subfolders"].values() if isinstance(s, dict))
            markup.add(types.InlineKeyboardButton(colored_btn(f"📂 Gmail ({total_gm})", idx), callback_data="adm_oth_gmail_subs"))
        else:
            count = len(cat_data.get("items", {}))
            markup.add(types.InlineKeyboardButton(colored_btn(f"📂 {cat_data['title_en']} ({count})", idx), callback_data=f"adm_oth_cat_{cat_key}"))
    markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text(t['back'])}", callback_data="admin_back"))
    return markup


def get_admin_gmail_subfolders_keyboard(user_id):
    t = LANG[get_lang(user_id)]
    subs = OTHERS_CATEGORIES.get("gmail", {}).get("subfolders", {})
    markup = types.InlineKeyboardMarkup(row_width=1)
    for idx, (sub_key, sub_data) in enumerate(subs.items()):
        count = len(sub_data.get("items", {}))
        markup.add(types.InlineKeyboardButton(colored_btn(f"📁 {sub_data.get('title_en', sub_key)} ({count})", idx), callback_data=f"adm_oth_sub_gmail__{sub_key}"))
    markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text(t['back'])}", callback_data="admin_others_folder"))
    return markup


def get_admin_others_items_keyboard(cat_key, user_id, sub_key=None):
    t = LANG[get_lang(user_id)]
    cat = OTHERS_CATEGORIES.get(cat_key, {"items": {}})
    if sub_key:
        sub_obj = (cat.get("subfolders") or {}).get(sub_key, {})
        items = sub_obj.get("items", {})
        title = f"{cat.get('title_en', cat_key)} / {sub_obj.get('title_en', sub_key)}"
        add_cb = f"adm_oth_add_{cat_key}__{sub_key}"
        back_cb = "adm_oth_gmail_subs"
    else:
        items = cat.get("items", {})
        title = cat.get("title_en", cat_key)
        add_cb = f"adm_oth_add_{cat_key}"
        back_cb = "admin_others_folder"

    markup = types.InlineKeyboardMarkup(row_width=1)
    for idx, (item_key, item) in enumerate(items.items()):
        name = item.get("name", item_key)
        stk = get_others_item_stock(item)
        price = float(item.get("price", 0.0))
        dur_tag = f" | {item.get('duration')}" if cat_key == "vpn" and item.get("duration") else ""
        cb_target = f"{cat_key}__{sub_key}__{item_key}" if sub_key else f"{cat_key}__{item_key}"
        markup.add(types.InlineKeyboardButton(colored_btn(f"✏️ {name}{dur_tag} | Stock: {stk} | ${price:.2f}", idx), callback_data=f"adm_oth_edit_menu_{cb_target}"))
    markup.add(
        types.InlineKeyboardButton(colored_btn(f"➕ Add {title}", 1), callback_data=add_cb),
        types.InlineKeyboardButton(f"🟦 < {fancy_text(t['back'])}", callback_data=back_cb),
    )
    return markup


def get_admin_others_edit_keyboard(cat_key, item_key, user_id, sub_key=None):
    t = LANG[get_lang(user_id)]
    item = get_others_item_ref(cat_key, item_key, sub_key=sub_key) or {}
    target = f"{cat_key}__{sub_key}__{item_key}" if sub_key else f"{cat_key}__{item_key}"
    back_cb = f"adm_oth_sub_{cat_key}__{sub_key}" if sub_key else f"adm_oth_cat_{cat_key}"
    stk = get_others_item_stock(item)

    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton(colored_btn(f"🏷️ Edit Name ({item.get('name', '')})", 0), callback_data=f"adm_oth_ef_name_{target}"),
    )
    if cat_key == "vpn":
        dur_val = item.get("duration") or "Not set"
        markup.add(types.InlineKeyboardButton(colored_btn(f"⏳ Edit Duration ({dur_val})", 1), callback_data=f"adm_oth_ef_duration_{target}"))
    markup.add(
        types.InlineKeyboardButton(colored_btn(f"💵 Edit Price (${float(item.get('price', 0.0)):.2f})", 2), callback_data=f"adm_oth_ef_price_{target}"),
        types.InlineKeyboardButton(colored_btn(f"📤 Upload .txt Stock ({stk})", 0), callback_data=f"adm_oth_upload_txt_{target}"),
        types.InlineKeyboardButton(colored_btn("🗑️ Delete Item", 2), callback_data=f"adm_oth_del_{target}"),
        types.InlineKeyboardButton(f"🟦 < {fancy_text(t['back'])}", callback_data=back_cb),
    )
    return markup


def get_main_menu_keyboard(user_id):
    lang_code = get_lang(user_id)
    t = LANG[lang_code]
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    markup.add(
        types.KeyboardButton(colored_btn(t["menu_products"], 0)),
        types.KeyboardButton(colored_btn(t["menu_balance"], 1)),
    )
    markup.add(
        types.KeyboardButton(colored_btn(t["menu_support"], 2)),
        types.KeyboardButton(colored_btn(t["menu_account"], 0)),
    )
    markup.add(
        types.KeyboardButton(colored_btn(t["menu_lang"], 1)),
        types.KeyboardButton(colored_btn(t["menu_stars"], 2)),
    )
    if is_admin(user_id):
        markup.add(types.KeyboardButton(colored_btn(t["menu_admin"], 0)))
    return markup


def get_products_regions_keyboard(user_id):
    lang_code = get_lang(user_id)
    t = LANG[lang_code]
    markup = types.InlineKeyboardMarkup(row_width=1)
    for idx, (r_key, r_data) in enumerate(get_regions_dict(create_if_missing=False).items()):
        if not isinstance(r_data, dict):
            continue
        label = fancy_text(get_region_display_text(r_key, r_data, lang_code))
        total_stock, price_label = get_region_stock_and_price(r_key, r_data)
        parts = [label]
        if SHOW_REGION_STOCK:
            parts.append(f"{stock_badge(total_stock)} [{total_stock}]")
        if SHOW_REGION_PRICE:
            parts.append(f"💎 {price_label}")
        badge = _BTN_COLOR_CYCLE[idx % len(_BTN_COLOR_CYCLE)]
        markup.add(types.InlineKeyboardButton(f"{badge} " + " · ".join(parts), callback_data=f"select_region_{r_key}"))
    markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text(t['main_menu'])}", callback_data="go_main_menu"))
    return markup


def get_region_countries_keyboard(region_key, user_id):
    lang_code = get_lang(user_id)
    t = LANG[lang_code]
    markup = types.InlineKeyboardMarkup(row_width=1)
    for idx, (country, data) in enumerate(get_region_items(region_key, create_if_missing=False).items()):
        if not isinstance(data, dict):
            continue
        c_code = data.get("code", "")
        raw_name = data.get("names", {}).get(lang_code, country) if isinstance(data.get("names"), dict) else country
        clean_name = fancy_text(format_country_display_name(country, raw_name, lang_code))
        flag = "📦" if data.get("is_others") else get_country_flag(country, c_code)
        if data.get("is_others"):
            total_stock = len(data.get("stock_entries", []))
            code_part = ""
        else:
            zip_stock_count = sum(len(zf.get("extracted_files", [])) for zf in data.get("zip_files", []) if isinstance(zf, dict))
            acc_count = len(data.get("accounts", [])) if isinstance(data.get("accounts"), list) else 0
            total_stock = acc_count + zip_stock_count
            code_part = f" ({c_code})" if c_code else ""
        price_val = float(data.get("price", 0.0))
        dur_part = f" · ⏳ {fancy_text(data['duration'])}" if data.get("is_others") and data.get("others_cat") == "vpn" and data.get("duration") else ""
        row_badge = _BTN_COLOR_CYCLE[idx % len(_BTN_COLOR_CYCLE)]
        price_part = f" • ${price_val:.2f} | 📦 {total_stock}" if SHOW_COUNTRY_PRICE else f" | 📦 {total_stock}"
        btn_text = f"{row_badge} {flag} {clean_name}{code_part}{dur_part}{price_part}"
        markup.add(types.InlineKeyboardButton(btn_text, callback_data=f"select_country_{region_key}__{country}"))
    markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text(t['back'])}", callback_data="back_to_products_menu"))
    markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text(t['main_menu'])}", callback_data="go_main_menu"))
    return markup


def get_select_amount_keyboard(user_id):
    t = LANG[get_lang(user_id)]
    markup = types.InlineKeyboardMarkup(row_width=3)
    min_any = get_min_deposit_any()
    presets = [amt for amt in [2, 5, 10, 20, 50, 100] if amt >= min_any] or [min_any]
    markup.add(*[types.InlineKeyboardButton(colored_btn(f"💎 {amt:g}", i), callback_data=f"amt_{amt:g}") for i, amt in enumerate(presets)])
    markup.add(
        types.InlineKeyboardButton(colored_btn(t["other_amt"], 0), callback_data="amt_other"),
        types.InlineKeyboardButton(colored_btn(t["cancel"], 2), callback_data="dep_cancel"),
    )
    return markup


def get_payment_methods_keyboard(user_id):
    t = LANG[get_lang(user_id)]
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton(colored_btn(t["pay_trc20"].format(min_limit=MIN_DEPOSIT_TRC20), 1), callback_data="order_usdt_trc20"),
        types.InlineKeyboardButton(colored_btn(t["pay_bep20"].format(min_limit=MIN_DEPOSIT_BEP20), 0), callback_data="order_usdt_bep20"),
        types.InlineKeyboardButton(colored_btn(t["cancel"], 2), callback_data="dep_cancel"),
    )
    return markup


def get_order_created_keyboard(net_code, order_id, user_id):
    t = LANG[get_lang(user_id)]
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(types.InlineKeyboardButton(colored_btn(t["send_txid_btn"], 1), callback_data=f"send_order_id_{order_id}"))
    markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text(t['back'])}", callback_data="dep_confirm"))
    markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text(t['main_menu'])}", callback_data="go_main_menu"))
    return markup


def get_quantity_keyboard(region_key, item_key, user_id):
    t = LANG[get_lang(user_id)]
    markup = types.InlineKeyboardMarkup(row_width=3)
    token = f"{region_key}__{item_key}"
    markup.add(
        types.InlineKeyboardButton(colored_btn("1", 1), callback_data=f"qty_{token}_1"),
        types.InlineKeyboardButton(colored_btn("2", 0), callback_data=f"qty_{token}_2"),
        types.InlineKeyboardButton(colored_btn("3", 2), callback_data=f"qty_{token}_3"),
        types.InlineKeyboardButton(colored_btn("5", 0), callback_data=f"qty_{token}_5"),
        types.InlineKeyboardButton(colored_btn("10", 2), callback_data=f"qty_{token}_10"),
        types.InlineKeyboardButton(colored_btn(t["other_qty"], 1), callback_data=f"qty_other_{token}"),
        types.InlineKeyboardButton(f"🟦 < {fancy_text(t['back'])}", callback_data=f"select_region_{region_key}"),
    )
    return markup


def get_account_keyboard(user_id):
    lang_code = get_lang(user_id)
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton(colored_btn("💳 充值" if lang_code == "zh" else "💳 Recharge", 1), callback_data="btn_deposit_open"),
        types.InlineKeyboardButton(colored_btn("🧾 我的账单" if lang_code == "zh" else "🧾 My Bills", 0), callback_data="user_my_bills"),
    )
    markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text(LANG[lang_code]['main_menu'])}", callback_data="go_main_menu"))
    return markup


def get_language_keyboard(user_id):
    t = LANG[get_lang(user_id)]
    btn_text = "🇨🇳 切换到中文" if get_lang(user_id) == "en" else "🇬🇧 切换为英文"
    return types.InlineKeyboardMarkup(row_width=1).add(
        types.InlineKeyboardButton(colored_btn(btn_text, 2), callback_data="lang_toggle"),
        types.InlineKeyboardButton(f"🟦 < {fancy_text(t['main_menu'])}", callback_data="go_main_menu"),
    )


def get_admin_panel_keyboard(user_id):
    t = LANG[get_lang(user_id)]
    markup = types.InlineKeyboardMarkup(row_width=1)
    if is_dev(user_id):
        markup.add(types.InlineKeyboardButton(colored_btn("🔐 Panel & Deposit Control", 0), callback_data="dev_panel_deposit_control"))
    markup.add(
        types.InlineKeyboardButton(colored_btn("⭐ Telegram Premium & Stars", 1), callback_data="admin_tg_premium"),
        types.InlineKeyboardButton(colored_btn("📦 Others (VPN / GV / Gmail)", 2), callback_data="admin_others_folder"),
        types.InlineKeyboardButton(colored_btn("📢 Broadcast Message", 2), callback_data="admin_broadcast_start"),
        types.InlineKeyboardButton(colored_btn("👥 Management (Users & Balance)", 0), callback_data="admin_management"),
        types.InlineKeyboardButton(colored_btn("🏦 Address & Limits", 1), callback_data="admin_address_folder"),
        types.InlineKeyboardButton(colored_btn("📁 Region Folder", 0), callback_data="admin_region_folder"),
        types.InlineKeyboardButton(colored_btn("🌍 Country Folder", 1), callback_data="admin_country_folder"),
        types.InlineKeyboardButton(colored_btn("🗂️ Add Zip File Stock", 2), callback_data="admin_add_zip_region_menu"),
        types.InlineKeyboardButton(colored_btn("🎧 Change Support", 0), callback_data="admin_change_support"),
        types.InlineKeyboardButton(f"🟦 < {fancy_text(t['main_menu'])}", callback_data="go_main_menu"),
    )
    return markup


def get_admin_region_folder_keyboard(user_id):
    t = LANG[get_lang(user_id)]
    return types.InlineKeyboardMarkup(row_width=1).add(
        types.InlineKeyboardButton(colored_btn("➕ Add New Region [Exact Text]", 1), callback_data="admin_add_region"),
        types.InlineKeyboardButton(colored_btn("✏️ Edit / Delete Region", 0), callback_data="admin_edit_regions_menu"),
        types.InlineKeyboardButton(colored_btn("⚡ Auto-Sort Countries by Region", 2), callback_data="admin_resync_regions"),
        types.InlineKeyboardButton(f"🟦 < {fancy_text(t['back'])}", callback_data="admin_back"),
    )


def get_admin_country_folder_keyboard(user_id):
    t = LANG[get_lang(user_id)]
    return types.InlineKeyboardMarkup(row_width=1).add(
        types.InlineKeyboardButton(colored_btn("➕ Add Country (Auto Region)", 1), callback_data="admin_add_country_region_menu"),
        types.InlineKeyboardButton(colored_btn("✏️ Edit / Delete Countries", 0), callback_data="admin_edit_countries_region_menu"),
        types.InlineKeyboardButton(f"🟦 < {fancy_text(t['back'])}", callback_data="admin_back"),
    )


def get_admin_address_folder_keyboard():
    return types.InlineKeyboardMarkup(row_width=1).add(
        types.InlineKeyboardButton(colored_btn("🏦 Change TRC20 Address", 1), callback_data="admin_change_trc20"),
        types.InlineKeyboardButton(colored_btn("🏦 Change BEP20 Address", 0), callback_data="admin_change_bep20"),
        types.InlineKeyboardButton(colored_btn("💵 Change TRC20 Min USDT", 2), callback_data="admin_change_trc20_min"),
        types.InlineKeyboardButton(colored_btn("💵 Change BEP20 Min USDT", 0), callback_data="admin_change_bep20_min"),
        types.InlineKeyboardButton(f"🟦 < {fancy_text('Back to Admin Panel')}", callback_data="admin_back"),
    )


def get_admin_address_folder_text():
    return (
        f"🏦🌈 <b>{fancy_text('Address & Limits')}</b>\n━━━━━━━━━━━━━━━━━━\n"
        f"🟢 TRC20: <code>{USDT_TRC20_ADDRESS}</code> · Min <b>${MIN_DEPOSIT_TRC20:.2f}</b>\n"
        f"🟡 BEP20: <code>{USDT_BEP20_ADDRESS}</code> · Min <b>${MIN_DEPOSIT_BEP20:.2f}</b>\n━━━━━━━━━━━━━━━━━━"
    )


def get_management_keyboard(user_id):
    return types.InlineKeyboardMarkup(row_width=1).add(
        types.InlineKeyboardButton(colored_btn(f"👥 All Users ({len(all_users)})", 0), callback_data="mgmt_users_0"),
        types.InlineKeyboardButton(colored_btn("🔍 Search User by ID", 1), callback_data="mgmt_search_user"),
        types.InlineKeyboardButton(colored_btn("💎 Top Balance Users", 2), callback_data="mgmt_top_balance"),
        types.InlineKeyboardButton(f"🟦 < {fancy_text('Back to Admin Panel')}", callback_data="admin_back"),
    )


def get_users_list_keyboard(page=0, per_page=10):
    markup = types.InlineKeyboardMarkup(row_width=1)
    users_sorted = sorted(list(all_users), reverse=True)
    total = len(users_sorted)
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = max(0, min(page, total_pages - 1))
    for idx, uid in enumerate(users_sorted[page * per_page:(page + 1) * per_page]):
        bal = user_balances.get(int(uid), 0.0)
        badge = " 🧑‍💻" if is_dev(uid) else (" 👑" if is_admin(uid) else "")
        markup.add(types.InlineKeyboardButton(colored_btn(f"👤 {uid}{badge} · 💎 ${bal:.2f}", idx), callback_data=f"mgmt_user_{uid}"))
    nav = []
    if page > 0:
        nav.append(types.InlineKeyboardButton(colored_btn("⬅️ Prev", 0), callback_data=f"mgmt_users_{page - 1}"))
    if page < total_pages - 1:
        nav.append(types.InlineKeyboardButton(colored_btn("Next ➡️", 1), callback_data=f"mgmt_users_{page + 1}"))
    if nav:
        markup.add(*nav)
    markup.add(types.InlineKeyboardButton(f"📄 {page + 1}/{total_pages} · Total {total}", callback_data="noop"))
    markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text('Back to Management')}", callback_data="admin_management"))
    return markup, total_pages, total


def get_user_detail_keyboard(target_uid):
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton(colored_btn("➕ Add", 1), callback_data=f"mgmt_bal_add_{target_uid}"),
        types.InlineKeyboardButton(colored_btn("➖ Sub", 2), callback_data=f"mgmt_bal_sub_{target_uid}"),
        types.InlineKeyboardButton(colored_btn("✏️ Set", 0), callback_data=f"mgmt_bal_set_{target_uid}"),
        types.InlineKeyboardButton(colored_btn("🔄 Reset", 2), callback_data=f"mgmt_bal_reset_{target_uid}"),
    )
    markup.add(
        types.InlineKeyboardButton(colored_btn("📦 Purchases", 0), callback_data=f"mgmt_hist_pur_{target_uid}"),
        types.InlineKeyboardButton(colored_btn("💎 Deposits", 1), callback_data=f"mgmt_hist_dep_{target_uid}"),
    )
    markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text('Users List')}", callback_data="mgmt_users_0"))
    markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text('Admin Panel')}", callback_data="admin_back"))
    return markup


def get_user_detail_text(target_uid):
    bal = user_balances.get(int(target_uid), 0.0)
    pur = user_purchases.get(int(target_uid), [])
    dep = user_deposits.get(int(target_uid), [])
    lang = user_languages.get(int(target_uid), "en")
    role_str = "Dev 🧑‍💻" if is_dev(target_uid) else ("Admin 👑" if is_admin(target_uid) else "No")
    return (
        f"👤🌈 <b>{fancy_text('User Control')}</b>\n━━━━━━━━━━━━━━━━━━\n"
        f"🆔 ID: <code>{target_uid}</code>\n💎 Balance: <b>${bal:.2f}</b>\n🌐 Lang: <b>{lang}</b>\n"
        f"👑 Role: <b>{role_str}</b>\n📦 Purchases: <b>{len(pur)}</b> · 💰 Deposits: <b>{len(dep)}</b>"
    )


@bot.message_handler(commands=["start"])
def send_welcome(message):
    send_welcome_to(message.chat.id, message.from_user)


@bot.message_handler(commands=["admin"])
def admin_command(message):
    user_id = message.from_user.id
    if not is_admin(user_id):
        bot.send_message(message.chat.id, "❌ 您无权访问管理面板。" if get_lang(user_id) == "zh" else "❌ Unauthorized.")
        return
    if not can_access_admin_panel(user_id):
        bot.send_message(message.chat.id, f"🔒 <b>Admin Panel Locked</b>\n{ADMIN_PANEL_NOTE}", parse_mode="HTML")
        return
    if is_dev(user_id):
        with state_lock:
            user_states.pop(user_id, None)
        bot.send_message(message.chat.id, f"🛠️🌈 <b>{fancy_text('Admin Control Center (Dev Access)')}</b>", parse_mode="HTML", reply_markup=get_admin_panel_keyboard(user_id))
        return
    with state_lock:
        user_states[user_id] = "waiting_for_admin_password"
    bot.send_message(message.chat.id, "🔐 Enter Admin Panel password:")


@bot.message_handler(commands=["cancel"])
def cancel_operation(message):
    user_id = message.from_user.id
    with state_lock:
        user_states.pop(user_id, None)
        temp_admin_data.pop(f"oth_add_{user_id}", None)
    bot.send_message(message.chat.id, LANG[get_lang(user_id)]["cancel_op"], reply_markup=get_main_menu_keyboard(user_id))


@bot.message_handler(content_types=["document"])
def handle_document_uploads(message):
    user_id = message.from_user.id
    if not is_user_joined_channel(user_id):
        send_force_join_prompt(message.chat.id, user_id)
        return
    with state_lock:
        cur_state = user_states.get(user_id, "")
        target = temp_admin_data.get(user_id)

    if cur_state in {"waiting_for_prem_media", "waiting_for_stars_media"} and is_admin(user_id):
        handle_all_messages(message)
        return

    if cur_state.startswith("waiting_oth_txt_") and is_admin(user_id):
        target_key = cur_state.replace("waiting_oth_txt_", "", 1)
        fname = (message.document.file_name or "").lower()
        mime = (message.document.mime_type or "").lower()
        if not (fname.endswith(".txt") or mime.startswith("text/")):
            bot.send_message(message.chat.id, "❌ Please upload a <code>.txt</code> file or type/paste lines (or /cancel).", parse_mode="HTML")
            return
        try:
            file_info = bot.get_file(message.document.file_id)
            raw_bytes = bot.download_file(file_info.file_path)
            raw_text = raw_bytes.decode("utf-8", errors="ignore")
        except Exception as e:
            bot.send_message(message.chat.id, f"❌ Failed to read file: {e}")
            return

        added_cnt, total_stk, cat_key, sub_key, item_key = _append_others_txt_stock(target_key, raw_text)
        if added_cnt == 0:
            fmt = "gmail:password" if cat_key == "vpn" else "gmail:password:recovery:2fa"
            bot.send_message(message.chat.id, f"⚠️ No valid lines found.\nFormat: <code>{fmt}</code>", parse_mode="HTML")
            return
        bot.send_message(
            message.chat.id,
            f"✅ Added <b>{added_cnt}</b> items! Total Stock: <b>{total_stk}</b>\nSend another <code>.txt</code> file or type/paste lines, or tap Back / /cancel.",
            parse_mode="HTML",
            reply_markup=get_admin_others_edit_keyboard(cat_key, item_key, user_id, sub_key=sub_key),
        )
        return

    if cur_state == "waiting_for_zip_file" and is_admin(user_id):
        if isinstance(target, dict):
            _, c_obj = find_country_in_regions(target.get("country"), preferred_region=target.get("region"))
            if isinstance(c_obj, dict):
                file_info = bot.get_file(message.document.file_id)
                zip_bytes = bot.download_file(file_info.file_path)
                with state_lock:
                    temp_admin_data[f"zip_bytes_{user_id}"] = zip_bytes
                    user_states[user_id] = "waiting_for_zip_2fa"
                bot.send_message(message.chat.id, f"✅ ZIP uploaded for <b>{target.get('country')}</b>! Send password/2FA:", parse_mode="HTML")
                return
        bot.send_message(message.chat.id, "❌ Invalid country.")
        with state_lock:
            user_states.pop(user_id, None)
        return
    handle_all_messages(message)


@bot.message_handler(content_types=["text", "photo", "animation", "video", "audio"])
def handle_all_messages(message):
    global SUPPORT_USERNAMES, CHANNEL_USERNAME, USDT_TRC20_ADDRESS, USDT_BEP20_ADDRESS, MIN_DEPOSIT_TRC20, MIN_DEPOSIT_BEP20
    global ADMIN_PANEL_NOTE, USER_DEPOSIT_NOTE
    user_id = message.from_user.id
    ensure_user_registered(user_id)
    if not is_user_joined_channel(user_id):
        send_force_join_prompt(message.chat.id, user_id)
        return

    lang_code = get_lang(user_id)
    t = LANG[lang_code]
    text = message.text if message.text else ""

    with state_lock:
        state = user_states.get(user_id, "")

    if state.startswith("waiting_oth_txt_") and is_admin(user_id):
        if text.strip() == "/cancel":
            cancel_operation(message)
            return
        if message.content_type == "text":
            target_key = state.replace("waiting_oth_txt_", "", 1)
            _handle_others_stock_text_input(message, user_id, target_key, text)
            return

    if state == "dev_edit_panel_note" and is_dev(user_id):
        note = text.strip()
        if not note:
            bot.send_message(message.chat.id, "❌ Note cannot be empty.")
            return
        with state_lock:
            ADMIN_PANEL_NOTE = note
            user_states.pop(user_id, None)
        save_panel_deposit_control()
        bot.send_message(message.chat.id, "✅ Admin Panel Note updated!\n" + get_panel_deposit_control_text(), parse_mode="HTML", reply_markup=get_panel_deposit_control_keyboard())
        return

    if state == "dev_edit_deposit_note" and is_dev(user_id):
        note = text.strip()
        if not note:
            bot.send_message(message.chat.id, "❌ Note cannot be empty.")
            return
        with state_lock:
            USER_DEPOSIT_NOTE = note
            user_states.pop(user_id, None)
        save_panel_deposit_control()
        bot.send_message(message.chat.id, "✅ User Deposit Note updated!\n" + get_panel_deposit_control_text(), parse_mode="HTML", reply_markup=get_panel_deposit_control_keyboard())
        return

    if state == "waiting_oth_add_name" and is_admin(user_id):
        name = text.strip()
        if not name:
            bot.send_message(message.chat.id, "❌ Name cannot be empty.")
            return
        with state_lock:
            draft = temp_admin_data.setdefault(f"oth_add_{user_id}", {})
            draft["name"] = name
            if draft.get("cat") == "vpn":
                user_states[user_id] = "waiting_oth_add_duration"
                bot.send_message(message.chat.id, "⏳ Send VPN Duration (e.g., 30 days, 1 month, 1 year):")
                return
            user_states[user_id] = "waiting_oth_add_price"
        bot.send_message(message.chat.id, "💵 Send Price in USDT (e.g., 3.50):")
        return

    if state == "waiting_oth_add_duration" and is_admin(user_id):
        dur = text.strip()
        if not dur:
            bot.send_message(message.chat.id, "❌ Duration cannot be empty.")
            return
        with state_lock:
            temp_admin_data.setdefault(f"oth_add_{user_id}", {})["duration"] = dur
            user_states[user_id] = "waiting_oth_add_price"
        bot.send_message(message.chat.id, "💵 Send Price in USDT (e.g., 3.50):")
        return

    if state == "waiting_oth_add_price" and is_admin(user_id):
        try:
            price = float(text.strip())
            if price < 0:
                raise ValueError()
        except ValueError:
            bot.send_message(message.chat.id, "❌ Enter a valid price (e.g., 3.50):")
            return
        with state_lock:
            draft = temp_admin_data.pop(f"oth_add_{user_id}", {})
            cat_key = draft.get("cat", "vpn")
            sub_key = draft.get("sub")
            item_key = f"{cat_key[:1]}_{uuid.uuid4().hex[:6]}"
            entry = {
                "name": draft.get("name", "Item"),
                "duration": draft.get("duration", "30 days") if cat_key == "vpn" else "",
                "price": round(price, 3),
                "stock_entries": [],
            }
            cat = OTHERS_CATEGORIES.setdefault(cat_key, {"title_en": cat_key, "items": {}})
            if sub_key:
                cat.setdefault("subfolders", {}).setdefault(sub_key, {"title_en": sub_key, "items": {}})["items"][item_key] = entry
            else:
                cat.setdefault("items", {})[item_key] = entry
            user_states.pop(user_id, None)
        save_others_shop_settings()
        label = f"{cat.get('title_en', cat_key)} / {sub_key}" if sub_key else cat.get("title_en", cat_key)
        bot.send_message(
            message.chat.id,
            f"✅ Added to <b>{label}</b>! Now tap <b>Upload .txt Stock</b> to add accounts.",
            parse_mode="HTML",
            reply_markup=get_admin_others_edit_keyboard(cat_key, item_key, user_id, sub_key=sub_key),
        )
        return

    if state.startswith("waiting_oth_edit_") and is_admin(user_id):
        rem = state.replace("waiting_oth_edit_", "")
        field, target = rem.split("_", 1)
        parts = target.split("__")
        if len(parts) == 3:
            cat_key, sub_key, item_key = parts
        else:
            cat_key, item_key = parts
            sub_key = None

        with state_lock:
            item = get_others_item_ref(cat_key, item_key, sub_key=sub_key)
            if not item:
                user_states.pop(user_id, None)
                bot.send_message(message.chat.id, "❌ Item not found.")
                return
            if field == "price":
                try:
                    val = float(text.strip())
                    if val < 0:
                        raise ValueError()
                    item["price"] = round(val, 3)
                except ValueError:
                    bot.send_message(message.chat.id, "❌ Invalid price.")
                    return
            else:
                val = text.strip()
                if not val:
                    bot.send_message(message.chat.id, "❌ Value cannot be empty.")
                    return
                item[field] = val
            user_states.pop(user_id, None)
        save_others_shop_settings()
        bot.send_message(
            message.chat.id,
            f"✅ Updated <b>{field}</b> (synced to Select Region)!",
            parse_mode="HTML",
            reply_markup=get_admin_others_edit_keyboard(cat_key, item_key, user_id, sub_key=sub_key),
        )
        return

    is_products = text in menu_label_variants("menu_products", 0)
    is_account = text in menu_label_variants("menu_account", 0)
    is_lang = text in menu_label_variants("menu_lang", 1)
    is_balance = text in menu_label_variants("menu_balance", 1)
    is_support = text in menu_label_variants("menu_support", 2)
    is_stars = text in menu_label_variants("menu_stars", 2)
    is_admin_menu = text in menu_label_variants("menu_admin", 0)

    if any([is_products, is_account, is_lang, is_balance, is_support, is_stars, is_admin_menu]):
        with state_lock:
            user_states.pop(user_id, None)
        if is_lang:
            with state_lock:
                user_languages[user_id] = "zh" if user_languages.get(user_id, "en") == "en" else "en"
            save_user_data(user_id)
            bot.send_message(message.chat.id, "🌐 Switched to English" if get_lang(user_id) == "en" else "🌐 已切换为中文", reply_markup=get_main_menu_keyboard(user_id))
            return
        if is_admin_menu:
            admin_command(message)
            return
        if is_products:
            sync_others_to_regions()
            bot.send_message(message.chat.id, t["products"], parse_mode="HTML", reply_markup=get_products_regions_keyboard(user_id))
            return
        if is_balance:
            if not USER_DEPOSIT_ENABLED and not is_dev(user_id):
                bot.send_message(message.chat.id, f"🔒 <b>Deposit Locked</b>\n{USER_DEPOSIT_NOTE}", parse_mode="HTML")
                return
            with state_lock:
                user_states[user_id] = "waiting_for_deposit"
            bot.send_message(message.chat.id, t["deposit"], parse_mode="HTML", reply_markup=get_select_amount_keyboard(user_id))
            return
        if is_account:
            bot.send_message(message.chat.id, get_account_text(message.from_user, user_id, lang_code), parse_mode="HTML", reply_markup=get_account_keyboard(user_id))
            return
        if is_support:
            bot.send_message(message.chat.id, t["support"].format(contact_block=format_support_channel_block(lang_code)), parse_mode="HTML", disable_web_page_preview=True)
            return
        if is_stars:
            bot.send_message(message.chat.id, t["stars"], parse_mode="HTML", disable_web_page_preview=True, reply_markup=get_stars_premium_keyboard(user_id))
            return

    if state in {"waiting_for_prem_media", "waiting_for_stars_media"} and is_admin(user_id):
        target_name = "PREMIUM_MEDIA" if state == "waiting_for_prem_media" else "STARS_MEDIA"
        media_type = None
        file_id = None

        if message.content_type == "animation" and message.animation:
            media_type = "animation"
            file_id = message.animation.file_id
        elif message.content_type == "photo" and message.photo:
            media_type = "photo"
            file_id = message.photo[-1].file_id
        elif message.content_type == "video" and message.video:
            media_type = "animation"
            file_id = message.video.file_id
        elif message.content_type == "document" and message.document:
            mime = (message.document.mime_type or "").lower()
            fname = (message.document.file_name or "").lower()
            if mime in {"image/gif", "video/mp4"} or fname.endswith((".gif", ".mp4")):
                media_type = "animation"
                file_id = message.document.file_id
            elif mime.startswith("image/"):
                media_type = "photo"
                file_id = message.document.file_id

        if not media_type or not file_id:
            bot.send_message(message.chat.id, "❌ Please send a valid Photo, GIF, or Animation (or /cancel).")
            return

        with state_lock:
            if target_name == "PREMIUM_MEDIA":
                PREMIUM_MEDIA["type"] = media_type
                PREMIUM_MEDIA["file_id"] = file_id
            else:
                STARS_MEDIA["type"] = media_type
                STARS_MEDIA["file_id"] = file_id
            user_states.pop(user_id, None)
        save_telegram_shop_settings()

        label = "Buy Premium" if target_name == "PREMIUM_MEDIA" else "Buy Stars"
        bot.send_message(message.chat.id, f"✅ Saved <b>{media_type}</b> for <b>{label}</b>!", parse_mode="HTML", reply_markup=get_admin_tg_premium_keyboard(user_id))
        return

    if state.startswith("adm_edit_pm_") and is_admin(user_id):
        key = state.replace("adm_edit_pm_", "")
        try:
            months = int(text.strip())
            if months <= 0:
                raise ValueError()
        except ValueError:
            bot.send_message(message.chat.id, "❌ Enter valid months (e.g., 3, 6, 12):")
            return
        with state_lock:
            PREMIUM_PLANS.setdefault(key, {"months": 3, "price": 13.0})["months"] = months
            user_states.pop(user_id, None)
        save_telegram_shop_settings()
        bot.send_message(message.chat.id, f"✅ Updated months → <b>{months} months</b>", parse_mode="HTML", reply_markup=get_admin_tg_prem_plans_keyboard(user_id))
        return

    if state.startswith("adm_edit_pp_") and is_admin(user_id):
        key = state.replace("adm_edit_pp_", "")
        try:
            price = float(text.strip())
            if price <= 0:
                raise ValueError()
        except ValueError:
            bot.send_message(message.chat.id, "❌ Enter valid USDT price:")
            return
        with state_lock:
            PREMIUM_PLANS.setdefault(key, {"months": 3, "price": 13.0})["price"] = round(price, 3)
            user_states.pop(user_id, None)
        save_telegram_shop_settings()
        bot.send_message(message.chat.id, f"✅ Updated price → <b>{price:.3f} USDT</b>", parse_mode="HTML", reply_markup=get_admin_tg_prem_plans_keyboard(user_id))
        return

    if state.startswith("adm_edit_ss_") and is_admin(user_id):
        key = state.replace("adm_edit_ss_", "")
        try:
            stars = int(text.strip())
            if stars <= 0:
                raise ValueError()
        except ValueError:
            bot.send_message(message.chat.id, "❌ Enter valid stars count:")
            return
        with state_lock:
            STARS_PLANS.setdefault(key, {"stars": 100, "price": 1.8})["stars"] = stars
            user_states.pop(user_id, None)
        save_telegram_shop_settings()
        bot.send_message(message.chat.id, f"✅ Updated stars → <b>{stars}</b>", parse_mode="HTML", reply_markup=get_admin_tg_stars_plans_keyboard(user_id))
        return

    if state.startswith("adm_edit_sp_") and is_admin(user_id):
        key = state.replace("adm_edit_sp_", "")
        try:
            price = float(text.strip())
            if price <= 0:
                raise ValueError()
        except ValueError:
            bot.send_message(message.chat.id, "❌ Enter valid USDT price:")
            return
        with state_lock:
            STARS_PLANS.setdefault(key, {"stars": 100, "price": 1.8})["price"] = round(price, 3)
            user_states.pop(user_id, None)
        save_telegram_shop_settings()
        bot.send_message(message.chat.id, f"✅ Updated star price → <b>{price:.3f} USDT</b>", parse_mode="HTML", reply_markup=get_admin_tg_stars_plans_keyboard(user_id))
        return

    if state == "waiting_for_prem_recipient":
        recipient = text.strip()
        if not recipient:
            bot.send_message(message.chat.id, "❌ Enter @username or TG ID:")
            return
        with state_lock:
            temp_admin_data[f"prem_rec_{user_id}"] = recipient
            user_states.pop(user_id, None)
        _send_or_edit_shop_media(
            message.chat.id,
            user_id,
            f"🎁 Recipient: <code>{recipient}</code>\n\n" + format_premium_showcase_text(lang_code),
            get_premium_plan_select_keyboard(recipient, user_id),
            PREMIUM_MEDIA,
        )
        return

    if state == "waiting_for_stars_recipient":
        recipient = text.strip()
        if not recipient:
            bot.send_message(message.chat.id, "❌ Enter @username or TG ID:")
            return
        with state_lock:
            temp_admin_data[f"stars_rec_{user_id}"] = recipient
            user_states.pop(user_id, None)
        _send_or_edit_shop_media(
            message.chat.id,
            user_id,
            format_stars_showcase_text(lang_code, recipient_label=recipient),
            get_stars_packages_keyboard(user_id),
            STARS_MEDIA,
            fallback_banner=STARS_BANNER_URL,
        )
        return

    if state == "waiting_for_admin_password" and is_admin(user_id):
        if not can_access_admin_panel(user_id):
            with state_lock:
                user_states.pop(user_id, None)
            bot.send_message(message.chat.id, f"🔒 <b>Admin Panel Locked</b>\n{ADMIN_PANEL_NOTE}", parse_mode="HTML")
            return
        if text.strip() == ADMIN_PASSWORD:
            with state_lock:
                user_states.pop(user_id, None)
            bot.send_message(message.chat.id, f"🛠️🌈 <b>{fancy_text('Admin Control Center')}</b>", parse_mode="HTML", reply_markup=get_admin_panel_keyboard(user_id))
        else:
            bot.send_message(message.chat.id, "❌ Wrong password! Try again or /cancel:")
        return

    if state == "waiting_for_new_trc20" and is_admin(user_id):
        addr = text.strip()
        if len(addr) < 20:
            bot.send_message(message.chat.id, "❌ Invalid TRC20 address!")
            return
        with state_lock:
            USDT_TRC20_ADDRESS = addr
            user_states.pop(user_id, None)
        save_payment_settings()
        bot.send_message(message.chat.id, f"✅🟢 TRC20 updated: <code>{addr}</code>", parse_mode="HTML", reply_markup=get_admin_address_folder_keyboard())
        return

    if state == "waiting_for_new_bep20" and is_admin(user_id):
        addr = text.strip()
        if len(addr) < 20:
            bot.send_message(message.chat.id, "❌ Invalid BEP20 address!")
            return
        with state_lock:
            USDT_BEP20_ADDRESS = addr
            user_states.pop(user_id, None)
        save_payment_settings()
        bot.send_message(message.chat.id, f"✅🟡 BEP20 updated: <code>{addr}</code>", parse_mode="HTML", reply_markup=get_admin_address_folder_keyboard())
        return

    if state == "waiting_for_new_trc20_min" and is_admin(user_id):
        try:
            val = float(text.strip())
            if val <= 0:
                raise ValueError()
        except ValueError:
            bot.send_message(message.chat.id, "❌ Enter positive number:")
            return
        with state_lock:
            MIN_DEPOSIT_TRC20 = round(val, 2)
            user_states.pop(user_id, None)
        save_payment_settings()
        bot.send_message(message.chat.id, f"✅ TRC20 Min: <b>${MIN_DEPOSIT_TRC20:.2f}</b>", parse_mode="HTML", reply_markup=get_admin_address_folder_keyboard())
        return

    if state == "waiting_for_new_bep20_min" and is_admin(user_id):
        try:
            val = float(text.strip())
            if val <= 0:
                raise ValueError()
        except ValueError:
            bot.send_message(message.chat.id, "❌ Enter positive number:")
            return
        with state_lock:
            MIN_DEPOSIT_BEP20 = round(val, 2)
            user_states.pop(user_id, None)
        save_payment_settings()
        bot.send_message(message.chat.id, f"✅ BEP20 Min: <b>${MIN_DEPOSIT_BEP20:.2f}</b>", parse_mode="HTML", reply_markup=get_admin_address_folder_keyboard())
        return

    if state == "waiting_for_new_support_username" and is_admin(user_id):
        raw_items = [x.strip() for x in text.replace(",", " ").split() if x.strip()]
        if not raw_items:
            bot.send_message(message.chat.id, "❌ Enter valid username(s):")
            return
        with state_lock:
            SUPPORT_USERNAMES = [u if u.startswith("@") else f"@{u}" for u in raw_items]
            user_states.pop(user_id, None)
        save_support()
        bot.send_message(message.chat.id, f"✅ Updated:\n{format_support_channel_block('en')}", parse_mode="HTML", disable_web_page_preview=True, reply_markup=get_admin_panel_keyboard(user_id))
        return

    if state == "waiting_for_mgmt_search" and is_admin(user_id):
        with state_lock:
            user_states.pop(user_id, None)
        try:
            target = int(text.strip())
        except Exception:
            bot.send_message(message.chat.id, "❌ Invalid ID!", reply_markup=get_admin_panel_keyboard(user_id))
            return
        ensure_user_registered(target)
        bot.send_message(message.chat.id, get_user_detail_text(target), parse_mode="HTML", reply_markup=get_user_detail_keyboard(target))
        return

    if state.startswith("waiting_for_mgmt_bal_") and is_admin(user_id):
        parts = state.replace("waiting_for_mgmt_bal_", "").split("_")
        action, target_uid = parts[0], int(parts[1])
        try:
            amount = float(text.strip())
            if amount < 0:
                raise ValueError()
        except Exception:
            bot.send_message(message.chat.id, "❌ Invalid amount!")
            return
        with state_lock:
            old_bal = user_balances.get(target_uid, 0.0)
            new_bal = (old_bal + amount) if action == "add" else (max(0.0, old_bal - amount) if action == "sub" else (amount if action == "set" else old_bal))
            user_balances[target_uid] = round(new_bal, 3)
            user_states.pop(user_id, None)
        save_user_data(target_uid)
        bot.send_message(message.chat.id, f"✅ <b>{target_uid}</b>: ${old_bal:.2f} → <b>${new_bal:.2f}</b>", parse_mode="HTML", reply_markup=get_user_detail_keyboard(target_uid))
        return

    if state == "waiting_for_new_region" and is_admin(user_id):
        raw_title = text.strip()
        if not raw_title:
            return
        with state_lock:
            r_key = f"reg_{int(time.time())}_{uuid.uuid4().hex[:6]}"
            get_regions_dict(create_if_missing=True)[r_key] = {"title": raw_title, "label_en": raw_title, "label_zh": raw_title, "subtitle": "", "items": {}}
            user_states.pop(user_id, None)
        save_inventory()
        bot.send_message(message.chat.id, f"✅ Added: <b>{raw_title}</b>", parse_mode="HTML", reply_markup=get_admin_region_folder_keyboard(user_id))
        return

    if state.startswith("waiting_for_rename_region_") and is_admin(user_id):
        r_key = state.replace("waiting_for_rename_region_", "")
        raw_title = text.strip()
        if not raw_title:
            return
        with state_lock:
            regions = get_regions_dict(create_if_missing=True)
            if r_key in regions:
                regions[r_key].update({"title": raw_title, "label_en": raw_title, "label_zh": raw_title})
            user_states.pop(user_id, None)
        save_inventory()
        bot.send_message(message.chat.id, f"✅ Renamed to: <b>{raw_title}</b>", parse_mode="HTML", reply_markup=get_admin_region_folder_keyboard(user_id))
        return

    if state == "waiting_for_new_country" and is_admin(user_id):
        with state_lock:
            region_key = temp_admin_data.get(f"add_country_region_{user_id}", "reg_asia")
        c_name = strip_leading_flag(text.strip()).capitalize()
        if not c_name:
            return
        existing_region, _ = find_country_in_regions(c_name)
        if existing_region:
            bot.send_message(message.chat.id, f"⚠️ {c_name} already exists in {existing_region}.")
            with state_lock:
                user_states.pop(user_id, None)
            return
        with state_lock:
            temp_admin_data[user_id] = {"region": region_key, "country": c_name}
            user_states[user_id] = "waiting_for_country_code"
        bot.send_message(message.chat.id, f"📱 Enter phone code for <b>{c_name}</b>:", parse_mode="HTML")
        return

    if state == "waiting_for_country_code" and is_admin(user_id):
        c_code = text.strip()
        with state_lock:
            info = temp_admin_data.get(user_id)
        if isinstance(info, dict) and c_code:
            c_name = info["country"]
            target_region = detect_region_for_country(c_name, c_code, fallback_region=info.get("region", "reg_asia"))
            with state_lock:
                get_region_items(target_region, create_if_missing=True)[c_name] = {
                    "code": c_code, "price": 1.00, "names": {"en": c_name, "zh": format_country_display_name(c_name, c_name, "zh")},
                    "accounts": [], "zip_files": [],
                }
                reorganize_inventory_by_region(product_inventory)
                user_states.pop(user_id, None)
            save_inventory()
            bot.send_message(message.chat.id, f"✅ {get_country_flag(c_name, c_code)} <b>{c_name}</b> ({c_code}) → <code>{target_region}</code>", parse_mode="HTML", reply_markup=get_admin_country_folder_keyboard(user_id))
            return
        with state_lock:
            user_states.pop(user_id, None)
        return

    if state.startswith("waiting_for_edit_price_") and is_admin(user_id):
        region_key, country_name = state.replace("waiting_for_edit_price_", "").split("__", 1)
        try:
            new_price = float(text.strip())
            if new_price < 0:
                raise ValueError()
            with state_lock:
                _, c_obj = find_country_in_regions(country_name, preferred_region=region_key)
                if isinstance(c_obj, dict):
                    c_obj["price"] = new_price
                user_states.pop(user_id, None)
            save_inventory()
            bot.send_message(message.chat.id, f"✅ <b>{country_name}</b> → <b>${new_price:.2f}</b>", parse_mode="HTML", reply_markup=get_admin_country_folder_keyboard(user_id))
        except ValueError:
            bot.send_message(message.chat.id, "❌ Invalid price!")
            with state_lock:
                user_states.pop(user_id, None)
        return

    if state.startswith("waiting_for_rename_country_") and is_admin(user_id):
        region_key, old_country = state.replace("waiting_for_rename_country_", "").split("__", 1)
        new_country = strip_leading_flag(text.strip()).capitalize()
        with state_lock:
            items = get_region_items(region_key, create_if_missing=False)
            if old_country in items:
                country_obj = items.pop(old_country)
                c_code = country_obj.get("code", "") if isinstance(country_obj, dict) else ""
                target_region = detect_region_for_country(new_country, c_code, fallback_region=region_key)
                get_region_items(target_region, create_if_missing=True)[new_country] = country_obj
                reorganize_inventory_by_region(product_inventory)
            user_states.pop(user_id, None)
        save_inventory()
        bot.send_message(message.chat.id, f"✅ {old_country} → <b>{new_country}</b>", parse_mode="HTML", reply_markup=get_admin_country_folder_keyboard(user_id))
        return

    if state == "waiting_for_broadcast_message" and is_admin(user_id):
        with state_lock:
            user_states.pop(user_id, None)
            user_ids_snapshot = list(all_users)
        src_chat, src_msg = message.chat.id, message.message_id
        channel_target, _ = _normalize_channel_target(FORCE_JOIN_CHANNEL or CHANNEL_USERNAME)
        bot.send_message(src_chat, f"⚡ Broadcasting to <b>{len(user_ids_snapshot)}</b> users + channel...", parse_mode="HTML")

        def _run_broadcast():
            ok = fail = 0
            for uid in user_ids_snapshot:
                try:
                    bot.copy_message(chat_id=uid, from_chat_id=src_chat, message_id=src_msg)
                    ok += 1
                    time.sleep(0.04)
                except Exception:
                    fail += 1
            ch_status = "⏭️ Skipped"
            if channel_target:
                try:
                    bot.copy_message(chat_id=channel_target, from_chat_id=src_chat, message_id=src_msg)
                    ch_status = f"✅ Sent ({channel_target})"
                except Exception as e:
                    ch_status = f"❌ Failed ({e})"
            try:
                bot.send_message(src_chat, f"✅ Broadcast done\n👥 Users: 🟢 <b>{ok}</b> · 🔴 <b>{fail}</b>\n📣 Channel: <b>{ch_status}</b>", parse_mode="HTML", reply_markup=get_main_menu_keyboard(user_id))
            except Exception:
                pass

        update_executor.submit(_run_broadcast)
        return

    if state == "waiting_for_zip_2fa" and is_admin(user_id):
        tfa_code = text.strip()
        with state_lock:
            target = temp_admin_data.get(user_id)
            raw_zip_bytes = temp_admin_data.get(f"zip_bytes_{user_id}")
        if isinstance(target, dict) and raw_zip_bytes and tfa_code:
            _, c_obj = find_country_in_regions(target.get("country"), preferred_region=target.get("region"))
            if isinstance(c_obj, dict):
                try:
                    with pyzipper.AESZipFile(io.BytesIO(raw_zip_bytes), "r") as zf:
                        zf.setpassword(tfa_code.encode("utf-8"))
                        valid_files = [
                            f for f in zf.namelist()
                            if not f.endswith("/") and ".." not in f and not f.startswith("/")
                        ]
                        if valid_files:
                            with state_lock:
                                c_obj.setdefault("zip_files", []).append({
                                    "zip_b64": base64.b64encode(raw_zip_bytes).decode("utf-8"),
                                    "2fa": tfa_code,
                                    "extracted_files": valid_files,
                                })
                            save_inventory()
                            bot.send_message(message.chat.id, f"✅ Added <b>{len(valid_files)}</b> items!", parse_mode="HTML", reply_markup=get_admin_panel_keyboard(user_id))
                except Exception as e:
                    bot.send_message(message.chat.id, f"❌ ZIP error: {e}", reply_markup=get_admin_panel_keyboard(user_id))
        with state_lock:
            user_states.pop(user_id, None)
            temp_admin_data.pop(user_id, None)
            temp_admin_data.pop(f"zip_bytes_{user_id}", None)
        return

    if state.startswith("waiting_for_txid_"):
        order_id = state.replace("waiting_for_txid_", "")
        trx_clean = text.strip() if text else ""
        with state_lock:
            if trx_clean:
                if trx_clean.lower() in used_txids:
                    bot.send_message(message.chat.id, t["txid_used"])
                    return
                mark_txid_used(trx_clean)
            order_meta = temp_admin_data.pop(f"order_meta_{order_id}", {})
            dep_amt = float(order_meta.get("amount", user_amounts.get(user_id, get_min_deposit_any())))
            dep_id = f"dep_{user_id}_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
            dep_data = {"user_id": user_id, "amount": dep_amt, "order_id": order_id, "txid": trx_clean}
            pending_deposits[dep_id] = dep_data
            user_states.pop(user_id, None)
        save_pending_deposit(dep_id, dep_data)
        admin_markup = types.InlineKeyboardMarkup(row_width=2).add(
            types.InlineKeyboardButton(colored_btn("✅ Accept", 1), callback_data=f"dep_accept_{dep_id}"),
            types.InlineKeyboardButton(colored_btn("❌ Reject", 2), callback_data=f"dep_reject_{dep_id}"),
        )
        for adm_id in get_all_admin_notify_ids():
            try:
                bot.copy_message(chat_id=adm_id, from_chat_id=message.chat.id, message_id=message.message_id)
                bot.send_message(adm_id, f"💎 <b>Deposit</b> · <code>{user_id}</code> · <b>${dep_amt:.2f}</b>\nOrder: <code>{order_id}</code>\nTxID: <code>{trx_clean or 'MEDIA'}</code>", parse_mode="HTML", reply_markup=admin_markup)
            except Exception:
                pass
        bot.send_message(message.chat.id, t["proof_sent"], reply_markup=get_main_menu_keyboard(user_id))
        return

    if state.startswith("waiting_for_custom_qty_"):
        region_key, item_key = state.replace("waiting_for_custom_qty_", "").split("__", 1)
        try:
            qty = int(text.strip())
            if qty <= 0:
                bot.send_message(message.chat.id, t["invalid_qty_zero"])
                return
            with state_lock:
                user_states.pop(user_id, None)
            process_product_purchase(message.chat.id, user_id, region_key, item_key, qty)
        except ValueError:
            bot.send_message(message.chat.id, t["invalid_qty_num"])
        return

    if state == "waiting_for_custom_amount":
        if not USER_DEPOSIT_ENABLED and not is_dev(user_id):
            with state_lock:
                user_states.pop(user_id, None)
            bot.send_message(message.chat.id, f"🔒 <b>Deposit Locked</b>\n{USER_DEPOSIT_NOTE}", parse_mode="HTML")
            return
        try:
            custom_amount = float(text.strip())
            min_any = get_min_deposit_any()
            if custom_amount < min_any:
                bot.send_message(message.chat.id, t["min_deposit_err"].format(min_limit=min_any))
                return
            with state_lock:
                user_amounts[user_id] = custom_amount
                user_states[user_id] = "waiting_for_payment_method"
            bot.send_message(message.chat.id, t["selected_amount_pay"].format(amount=custom_amount), parse_mode="HTML", reply_markup=get_payment_methods_keyboard(user_id))
        except ValueError:
            bot.send_message(message.chat.id, t["invalid_amount"])


def process_product_purchase(chat_id, user_id, region_key, item_key, qty):
    global product_inventory
    lang_code = get_lang(user_id)
    t = LANG[lang_code]
    deliveries = []

    with state_lock:
        found_region, c_data = find_country_in_regions(item_key, preferred_region=region_key)
        if not c_data:
            bot.send_message(chat_id, t["product_not_found"])
            return
        price_per_unit = float(c_data.get("price", 1.00))

        if c_data.get("is_others"):
            cat_key = c_data.get("others_cat")
            sub_key = c_data.get("others_sub")
            orig_item_key = c_data.get("others_item_key")
            item_ref = get_others_item_ref(cat_key, orig_item_key, sub_key=sub_key)
            if not isinstance(item_ref, dict):
                bot.send_message(chat_id, t["product_not_found"])
                return
            stock_list = item_ref.setdefault("stock_entries", [])
            available = len(stock_list)
            if available < qty:
                bot.send_message(chat_id, t["insufficient_stock"].format(stock=available), parse_mode="HTML", reply_markup=get_main_menu_keyboard(user_id))
                return
            total_price = round(price_per_unit * qty, 3)
            bal = float(user_balances.get(user_id, 0.0))
            if bal < total_price:
                bot.send_message(chat_id, t["insufficient_balance"].format(required=total_price, balance=bal), parse_mode="HTML", reply_markup=get_main_menu_keyboard(user_id))
                return
            popped = [stock_list.pop(0) for _ in range(qty)]
            user_balances[user_id] = round(bal - total_price, 3)
            order_id = f"OTH-{uuid.uuid4().hex[:8].upper()}"
            item_label = c_data.get("names", {}).get("en", item_key)
            dur_val = item_ref.get("duration", "") if cat_key == "vpn" else ""
            dur_suffix = f" [{dur_val}]" if dur_val else ""
            user_purchases.setdefault(user_id, []).append({
                "text": f"Others {item_label}{dur_suffix} x{qty} ({order_id}) {total_price:.3f} USDT",
                "qty": qty,
                "amount": total_price,
                "timestamp": time.time(),
            })
            remaining = len(stock_list)
        else:
            popped = None

    if popped is not None:
        save_user_data(user_id)
        save_others_shop_settings()
        lines = [entry.get("raw", "") if isinstance(entry, dict) else str(entry) for entry in popped]
        file_buf = io.BytesIO("\n".join(lines).encode("utf-8"))
        dur_line = f"\n⏳ Duration: <b>{dur_val}</b>" if dur_val else ""
        caption = (
            f"✅🎉 <b>{fancy_text('Purchase Successful!')}</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"📦 Item: <b>{item_label}</b>{dur_line}\n"
            f"🔢 Qty: <b>{qty}</b>\n"
            f"💵 Paid: <b>${total_price:.2f}</b>\n"
            f"💎 Balance: <b>${user_balances[user_id]:.2f}</b>\n"
            f"🧾 Order: <code>{order_id}</code>"
        )
        bot.send_document(chat_id, document=file_buf, visible_file_name=f"{order_id}_{qty}pcs.txt", caption=caption, parse_mode="HTML", reply_markup=get_main_menu_keyboard(user_id))
        for adm_id in get_all_admin_notify_ids():
            try:
                bot.send_message(adm_id, f"📦 <b>Others Order</b> · Buyer <code>{user_id}</code> · <b>{item_label}</b>{dur_suffix} x{qty} · <b>${total_price:.2f}</b> · Left: <b>{remaining}</b> · <code>{order_id}</code>", parse_mode="HTML")
            except Exception:
                pass
        return

    with state_lock:
        found_region, c_data = find_country_in_regions(item_key, preferred_region=region_key)
        if not c_data:
            bot.send_message(chat_id, t["product_not_found"])
            return
        price_per_unit = float(c_data.get("price", 1.00))
        zip_list = c_data.get("zip_files", [])
        accounts_list = c_data.get("accounts", [])
        total_stock = len(accounts_list) + sum(len(zf.get("extracted_files", [])) for zf in zip_list if isinstance(zf, dict))
        if total_stock < qty:
            bot.send_message(chat_id, t["insufficient_stock"].format(stock=total_stock), parse_mode="HTML", reply_markup=get_main_menu_keyboard(user_id))
            return
        total_price = round(price_per_unit * qty, 2)
        if user_balances.get(user_id, 0.0) < total_price:
            bot.send_message(chat_id, t["insufficient_balance"].format(required=total_price, balance=user_balances.get(user_id, 0.0)), parse_mode="HTML", reply_markup=get_main_menu_keyboard(user_id))
            return
        snapshot_inventory = copy.deepcopy(product_inventory)
        snapshot_balance = user_balances.get(user_id, 0.0)
        snapshot_purchases = copy.deepcopy(user_purchases.get(user_id, []))
        flag = get_country_flag(item_key, c_data.get("code", ""))
        raw_name = c_data.get("names", {}).get(lang_code, item_key) if isinstance(c_data.get("names"), dict) else item_key
        display_name = format_country_display_name(item_key, raw_name, lang_code)
        clean_en = format_country_display_name(item_key, item_key, "en")

        for _ in range(qty):
            try:
                while zip_list and len(zip_list[0].get("extracted_files", [])) == 0:
                    zip_list.pop(0)
                if zip_list:
                    zip_item = zip_list[0]
                    orig_zip = base64.b64decode(zip_item["zip_b64"]) if "zip_b64" in zip_item else bytes(zip_item["zip_bytes"])
                    tfa_code = zip_item["2fa"]
                    target_file = zip_item["extracted_files"].pop(0)
                    if not zip_item["extracted_files"]:
                        zip_list.pop(0)
                    buf = io.BytesIO()
                    with pyzipper.AESZipFile(buf, "w", compression=pyzipper.ZIP_DEFLATED, encryption=pyzipper.WZ_AES) as nz:
                        nz.setpassword(tfa_code.encode("utf-8"))
                        with pyzipper.AESZipFile(io.BytesIO(orig_zip), "r") as oz:
                            oz.setpassword(tfa_code.encode("utf-8"))
                            nz.writestr(os.path.basename(target_file), oz.read(target_file))
                    buf.seek(0)
                    user_balances[user_id] = round(user_balances.get(user_id, 0.0) - price_per_unit, 2)
                    user_purchases.setdefault(user_id, []).append({"text": f"Bought {found_region}/{clean_en} (ZIP) ${price_per_unit:.2f}", "qty": 1, "amount": price_per_unit, "timestamp": time.time()})
                    short = os.path.basename(target_file)
                    deliveries.append((
                        "zip",
                        buf,
                        f"{display_name}_{short}.zip",
                        t["deliver_zip_caption"].format(flag=flag, name=fancy_text(display_name), file=short, tfa=tfa_code, price=price_per_unit, balance=user_balances[user_id]),
                    ))
                elif accounts_list:
                    acc = accounts_list.pop(0)
                    user_balances[user_id] = round(user_balances.get(user_id, 0.0) - price_per_unit, 2)
                    user_purchases.setdefault(user_id, []).append({"text": f"Bought {found_region}/{clean_en}: {acc.get('number','N/A')} ${price_per_unit:.2f}", "qty": 1, "amount": price_per_unit, "timestamp": time.time()})
                    deliveries.append((
                        "acc",
                        t["deliver_acc_text"].format(flag=flag, name=fancy_text(display_name), num=acc.get("number", "N/A"), tfa=acc.get("2fa", "N/A"), price=price_per_unit, balance=user_balances[user_id]),
                    ))
            except Exception as e:
                product_inventory = snapshot_inventory
                user_balances[user_id] = snapshot_balance
                user_purchases[user_id] = snapshot_purchases
                bot.send_message(chat_id, t["deliver_err"].format(err=str(e)))
                return

    if deliveries:
        save_user_data(user_id)
        save_inventory()
        for item in deliveries:
            if item[0] == "zip":
                _, buf, fname, caption = item
                bot.send_document(chat_id, document=buf, visible_file_name=fname, caption=caption, parse_mode="HTML")
            else:
                _, msg_txt = item
                bot.send_message(chat_id, msg_txt, parse_mode="HTML")


@bot.callback_query_handler(func=lambda call: True)
def handle_inline_clicks(call):
    global ADMIN_PANEL_ENABLED, USER_DEPOSIT_ENABLED
    user_id = call.from_user.id
    ensure_user_registered(user_id)
    lang_code = get_lang(user_id)
    t = LANG[lang_code]
    data = call.data

    if data in {"dev_panel_deposit_control", "dev_toggle_admin_panel", "dev_toggle_user_deposit", "dev_edit_panel_note", "dev_edit_deposit_note"}:
        if not is_dev(user_id):
            bot.answer_callback_query(call.id, "❌ Dev IDs only!", show_alert=True)
            return
        if data == "dev_toggle_admin_panel":
            with state_lock:
                ADMIN_PANEL_ENABLED = not ADMIN_PANEL_ENABLED
            save_panel_deposit_control()
            bot.answer_callback_query(call.id, "Updated!")
        elif data == "dev_toggle_user_deposit":
            with state_lock:
                USER_DEPOSIT_ENABLED = not USER_DEPOSIT_ENABLED
            save_panel_deposit_control()
            bot.answer_callback_query(call.id, "Updated!")
        elif data == "dev_edit_panel_note":
            with state_lock:
                user_states[user_id] = "dev_edit_panel_note"
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, "✏️ Send new Admin Panel Note (or /cancel):")
            return
        elif data == "dev_edit_deposit_note":
            with state_lock:
                user_states[user_id] = "dev_edit_deposit_note"
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, "✏️ Send new User Deposit Note (or /cancel):")
            return
        bot.edit_message_text(
            f"🔐 <b>{fancy_text('Panel & Deposit Control')}</b>\n" + get_panel_deposit_control_text(),
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=get_panel_deposit_control_keyboard(),
        )
        return

    if data == "verify_channel_join":
        if is_user_joined_channel(user_id):
            bot.answer_callback_query(call.id, "✅ Verified!" if lang_code != "zh" else "✅ 已验证！")
            try:
                bot.delete_message(call.message.chat.id, call.message.message_id)
            except Exception:
                pass
            send_welcome_to(call.message.chat.id, call.from_user)
        else:
            bot.answer_callback_query(call.id, "❌ 请先加入频道！" if lang_code == "zh" else "❌ You haven't joined the channel yet!", show_alert=True)
        return

    if not is_user_joined_channel(user_id):
        bot.answer_callback_query(call.id, "❌ 请先加入频道！" if lang_code == "zh" else "❌ Please join the channel first!", show_alert=True)
        send_force_join_prompt(call.message.chat.id, user_id)
        return

    if data == "admin_others_folder" and is_admin(user_id):
        bot.answer_callback_query(call.id)
        bot.edit_message_text(
            f"📦 <b>{fancy_text('Others Folder')}</b>\nSelect a category (synced with Select Region):",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=get_admin_others_folder_keyboard(user_id),
        )
        return

    if data == "adm_oth_gmail_subs" and is_admin(user_id):
        bot.answer_callback_query(call.id)
        bot.edit_message_text(
            "📂 <b>Gmail Folder</b>\nSelect <b>Old Gmail</b> or <b>New Gmail</b>:",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=get_admin_gmail_subfolders_keyboard(user_id),
        )
        return

    if data.startswith("adm_oth_sub_gmail__") and is_admin(user_id):
        sub_key = data.replace("adm_oth_sub_gmail__", "")
        sub_obj = OTHERS_CATEGORIES.get("gmail", {}).get("subfolders", {}).get(sub_key)
        if not sub_obj:
            bot.answer_callback_query(call.id, "Not found", show_alert=True)
            return
        bot.answer_callback_query(call.id)
        bot.edit_message_text(
            f"📁 <b>Gmail / {sub_obj.get('title_en', sub_key)}</b> — Items:",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=get_admin_others_items_keyboard("gmail", user_id, sub_key=sub_key),
        )
        return

    if data.startswith("adm_oth_cat_") and is_admin(user_id):
        cat_key = data.replace("adm_oth_cat_", "")
        cat = OTHERS_CATEGORIES.get(cat_key)
        if not cat:
            bot.answer_callback_query(call.id, "Not found", show_alert=True)
            return
        bot.answer_callback_query(call.id)
        bot.edit_message_text(
            f"📂 <b>{cat['title_en']}</b> — Items (Name | Stock | Price):",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=get_admin_others_items_keyboard(cat_key, user_id),
        )
        return

    if data.startswith("adm_oth_add_") and is_admin(user_id):
        rem = data.replace("adm_oth_add_", "")
        if "__" in rem:
            cat_key, sub_key = rem.split("__", 1)
        else:
            cat_key, sub_key = rem, None
        with state_lock:
            temp_admin_data[f"oth_add_{user_id}"] = {"cat": cat_key, "sub": sub_key}
            user_states[user_id] = "waiting_oth_add_name"
        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, "🏷️ Send item Name (e.g., Surfshark, GV USA, Old Gmail):")
        return

    if data.startswith("adm_oth_upload_txt_") and is_admin(user_id):
        target = data.replace("adm_oth_upload_txt_", "")
        cat_key = target.split("__", 1)[0]
        fmt = "gmail:password" if cat_key == "vpn" else "gmail:password:recovery:2fa (recovery & 2fa optional)"
        with state_lock:
            user_states[user_id] = f"waiting_oth_txt_{target}"
        bot.answer_callback_query(call.id)
        bot.send_message(
            call.message.chat.id,
            f"📤 Send one or more <code>.txt</code> files <b>or type/paste lines one after another</b>.\n"
            f"Format per line: <code>{fmt}</code>\n"
            f"Send /cancel when finished.",
            parse_mode="HTML",
        )
        return

    if data.startswith("adm_oth_edit_menu_") and is_admin(user_id):
        rem = data.replace("adm_oth_edit_menu_", "")
        parts = rem.split("__")
        if len(parts) == 3:
            cat_key, sub_key, item_key = parts
            title = f"Gmail / {sub_key}"
        else:
            cat_key, item_key = parts
            sub_key = None
            title = OTHERS_CATEGORIES.get(cat_key, {}).get("title_en", cat_key)
        item = get_others_item_ref(cat_key, item_key, sub_key=sub_key)
        if not item:
            bot.answer_callback_query(call.id, "Item not found", show_alert=True)
            return
        stk = get_others_item_stock(item)
        dur_line = f"\n⏳ Duration: <b>{item.get('duration') or 'Not set'}</b>" if cat_key == "vpn" else ""
        txt = (
            f"✏️ <b>Edit {title} Item</b>\n"
            f"🏷️ Name: <b>{item.get('name')}</b>{dur_line}\n"
            f"💵 Price: <b>${float(item.get('price', 0.0)):.2f}</b>\n"
            f"📦 Stock: <b>{stk}</b>"
        )
        bot.answer_callback_query(call.id)
        bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_admin_others_edit_keyboard(cat_key, item_key, user_id, sub_key=sub_key))
        return

    if data.startswith("adm_oth_ef_") and is_admin(user_id):
        rem = data.replace("adm_oth_ef_", "")
        field, target = rem.split("_", 1)
        with state_lock:
            user_states[user_id] = f"waiting_oth_edit_{field}_{target}"
        prompts = {
            "name": "🏷️ Send new Name:",
            "duration": "⏳ Send new VPN Duration (e.g., 30 days, 1 month, 1 year):",
            "price": "💵 Send new Price in USDT (e.g., 2.50):",
        }
        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, prompts.get(field, "Send new value:"))
        return

    if data.startswith("adm_oth_del_") and is_admin(user_id):
        rem = data.replace("adm_oth_del_", "")
        parts = rem.split("__")
        if len(parts) == 3:
            cat_key, sub_key, item_key = parts
            with state_lock:
                OTHERS_CATEGORIES.get("gmail", {}).get("subfolders", {}).get(sub_key, {}).get("items", {}).pop(item_key, None)
        else:
            cat_key, item_key = parts
            sub_key = None
            with state_lock:
                OTHERS_CATEGORIES.get(cat_key, {}).get("items", {}).pop(item_key, None)
        save_others_shop_settings()
        bot.answer_callback_query(call.id, "Deleted!", show_alert=True)
        bot.edit_message_text(
            f"📂 <b>{OTHERS_CATEGORIES[cat_key]['title_en']}</b> — Updated:",
            call.message.chat.id,
            call.message.message_id,
            parse_mode="HTML",
            reply_markup=get_admin_others_items_keyboard(cat_key, user_id, sub_key=sub_key),
        )
        return

    if data == "sp_close":
        bot.answer_callback_query(call.id)
        try:
            bot.delete_message(call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        return

    if data == "sp_back_root":
        bot.answer_callback_query(call.id)
        bot.edit_message_text(t["stars"], call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_stars_premium_keyboard(user_id))
        return

    if data == "sp_premium_showcase":
        with state_lock:
            temp_admin_data[f"prem_rec_{user_id}"] = "self"
        bot.answer_callback_query(call.id)
        _send_or_edit_shop_media(call.message.chat.id, user_id, format_premium_showcase_text(lang_code), get_premium_recipient_keyboard(user_id), PREMIUM_MEDIA, edit_message=call.message)
        return

    if data == "prem_rec_self":
        with state_lock:
            temp_admin_data[f"prem_rec_{user_id}"] = "self"
        bot.answer_callback_query(call.id)
        _send_or_edit_shop_media(call.message.chat.id, user_id, format_premium_showcase_text(lang_code) + "\n\n👤 Recipient: <b>For myself</b>", get_premium_plan_select_keyboard("self", user_id), PREMIUM_MEDIA, edit_message=call.message)
        return

    if data == "prem_rec_other":
        with state_lock:
            user_states[user_id] = "waiting_for_prem_recipient"
        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, "🎁 Enter recipient @username or TG ID:")
        return

    if data.startswith("prem_buy_"):
        key = data.replace("prem_buy_", "")
        plan = PREMIUM_PLANS.get(key)
        if not plan:
            bot.answer_callback_query(call.id)
            return
        months = int(plan.get("months", 3))
        price = float(plan.get("price", 0.0))
        with state_lock:
            recipient = temp_admin_data.get(f"prem_rec_{user_id}", "self")
            rec_display = f"@{user_id}" if recipient == "self" else recipient
            bal = float(user_balances.get(user_id, 0.0))
            if bal < price:
                bot.answer_callback_query(call.id, t["insufficient_balance"].format(required=price, balance=bal), show_alert=True)
                user_states[user_id] = "waiting_for_deposit"
                bot.send_message(call.message.chat.id, t["deposit"], parse_mode="HTML", reply_markup=get_select_amount_keyboard(user_id))
                return
            user_balances[user_id] = round(bal - price, 3)
            order_id = f"PRM-{uuid.uuid4().hex[:8].upper()}"
            user_purchases.setdefault(user_id, []).append({"text": f"Premium {months}m ({rec_display}) {price:.3f} USDT", "qty": 1, "amount": price, "timestamp": time.time()})
        save_user_data(user_id)
        bot.answer_callback_query(call.id, "✅ Ordered!", show_alert=True)
        done_text = f"✅ <b>Premium Order Created</b>\nMonths: <b>{months}</b>\nRecipient: <code>{rec_display}</code>\nPaid: <b>{price:.3f} USDT</b>\nOrder: <code>{order_id}</code>"
        _send_or_edit_shop_media(call.message.chat.id, user_id, done_text, None, PREMIUM_MEDIA, edit_message=call.message)
        for adm_id in get_all_admin_notify_ids():
            try:
                bot.send_message(adm_id, f"💎 <b>Premium Order</b> · Buyer <code>{user_id}</code> · Recipient <code>{rec_display}</code> · <b>{months}m</b> · <b>{price:.3f} USDT</b> · <code>{order_id}</code>", parse_mode="HTML")
            except Exception:
                pass
        return

    if data == "sp_stars_menu":
        with state_lock:
            temp_admin_data[f"stars_rec_{user_id}"] = "self"
        bot.answer_callback_query(call.id)
        _send_or_edit_shop_media(call.message.chat.id, user_id, format_stars_showcase_text(lang_code), get_stars_recipient_keyboard(user_id), STARS_MEDIA, fallback_banner=STARS_BANNER_URL, edit_message=call.message)
        return

    if data == "stars_rec_self":
        with state_lock:
            temp_admin_data[f"stars_rec_{user_id}"] = "self"
        rec_display = f"@{call.from_user.username}" if getattr(call.from_user, "username", None) else str(user_id)
        bot.answer_callback_query(call.id)
        _send_or_edit_shop_media(call.message.chat.id, user_id, format_stars_showcase_text(lang_code, recipient_label=rec_display), get_stars_packages_keyboard(user_id), STARS_MEDIA, fallback_banner=STARS_BANNER_URL, edit_message=call.message)
        return

    if data == "stars_rec_other":
        with state_lock:
            user_states[user_id] = "waiting_for_stars_recipient"
        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, "🎁 Enter recipient @username or TG ID:")
        return

    if data.startswith("sp_buy_stars_"):
        key = data.replace("sp_buy_stars_", "")
        plan = STARS_PLANS.get(key)
        if not plan:
            bot.answer_callback_query(call.id)
            return
        stars_cnt = int(plan.get("stars", 100))
        price = float(plan.get("price", 0.0))
        with state_lock:
            recipient = temp_admin_data.get(f"stars_rec_{user_id}", "self")
            rec_display = (
                f"@{call.from_user.username}" if recipient == "self" and getattr(call.from_user, "username", None)
                else (str(user_id) if recipient == "self" else recipient)
            )
            bal = float(user_balances.get(user_id, 0.0))
            if bal < price:
                bot.answer_callback_query(call.id, t["insufficient_balance"].format(required=price, balance=bal), show_alert=True)
                user_states[user_id] = "waiting_for_deposit"
                bot.send_message(call.message.chat.id, t["deposit"], parse_mode="HTML", reply_markup=get_select_amount_keyboard(user_id))
                return
            user_balances[user_id] = round(bal - price, 3)
            order_id = f"STR-{uuid.uuid4().hex[:8].upper()}"
            user_purchases.setdefault(user_id, []).append({"text": f"{stars_cnt} Stars ({rec_display}, {order_id}) {price:.3f} USDT", "qty": 1, "amount": price, "timestamp": time.time()})
        save_user_data(user_id)
        bot.answer_callback_query(call.id, "✅ Ordered!", show_alert=True)
        done_text = f"✅ <b>Stars Order Created</b>\nStars: <b>{stars_cnt}</b>\nRecipient: <code>{rec_display}</code>\nPaid: <b>{price:.3f} USDT</b>\nOrder: <code>{order_id}</code>"
        _send_or_edit_shop_media(call.message.chat.id, user_id, done_text, None, STARS_MEDIA, fallback_banner=STARS_BANNER_URL, edit_message=call.message)
        for adm_id in get_all_admin_notify_ids():
            try:
                bot.send_message(adm_id, f"🌟 <b>Stars Order</b> · Buyer <code>{user_id}</code> · Recipient <code>{rec_display}</code> · <b>{stars_cnt} Stars</b> · <b>{price:.3f} USDT</b> · <code>{order_id}</code>", parse_mode="HTML")
            except Exception:
                pass
        return

    if data == "admin_tg_premium" and is_admin(user_id):
        bot.answer_callback_query(call.id)
        bot.edit_message_text(f"⭐ <b>{fancy_text('Telegram Premium Settings')}</b>", call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_admin_tg_premium_keyboard(user_id))
        return

    if data == "admin_upload_prem_media" and is_admin(user_id):
        with state_lock:
            user_states[user_id] = "waiting_for_prem_media"
        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, "🎬 Send GIF / Animation / Photo for <b>Buy Premium</b> (or /cancel):", parse_mode="HTML")
        return

    if data == "admin_upload_stars_media" and is_admin(user_id):
        with state_lock:
            user_states[user_id] = "waiting_for_stars_media"
        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, "🎬 Send GIF / Animation / Photo for <b>Buy Stars</b> (or /cancel):", parse_mode="HTML")
        return

    if data == "admin_clear_prem_media" and is_admin(user_id):
        with state_lock:
            PREMIUM_MEDIA["type"] = None
            PREMIUM_MEDIA["file_id"] = None
        save_telegram_shop_settings()
        bot.answer_callback_query(call.id, "Cleared!", show_alert=True)
        bot.edit_message_text(f"⭐ <b>{fancy_text('Telegram Premium Settings')}</b>", call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_admin_tg_premium_keyboard(user_id))
        return

    if data == "admin_clear_stars_media" and is_admin(user_id):
        with state_lock:
            STARS_MEDIA["type"] = None
            STARS_MEDIA["file_id"] = None
        save_telegram_shop_settings()
        bot.answer_callback_query(call.id, "Cleared!", show_alert=True)
        bot.edit_message_text(f"⭐ <b>{fancy_text('Telegram Premium Settings')}</b>", call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_admin_tg_premium_keyboard(user_id))
        return

    if data == "admin_tg_prem_menu" and is_admin(user_id):
        bot.answer_callback_query(call.id)
        bot.edit_message_text(f"💎 <b>{fancy_text('Edit Buy Premium (Months & Price)')}</b>", call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_admin_tg_prem_plans_keyboard(user_id))
        return

    if data == "admin_tg_stars_menu" and is_admin(user_id):
        bot.answer_callback_query(call.id)
        bot.edit_message_text(f"🌟 <b>{fancy_text('Edit Buy Stars (Star & Star Price)')}</b>", call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_admin_tg_stars_plans_keyboard(user_id))
        return

    if data.startswith(("adm_edit_pm_", "adm_edit_pp_", "adm_edit_ss_", "adm_edit_sp_")) and is_admin(user_id):
        with state_lock:
            user_states[user_id] = data
        prompts = {
            "adm_edit_pm_": "✏️ Send new Months (e.g., 3, 6, 12):",
            "adm_edit_pp_": "💵 Send new Premium Price in USDT (e.g., 13.000):",
            "adm_edit_ss_": "✏️ Send new Stars amount (e.g., 100, 250, 500):",
            "adm_edit_sp_": "💵 Send new Star Price in USDT (e.g., 1.800):",
        }
        prefix = next(p for p in prompts if data.startswith(p))
        bot.answer_callback_query(call.id)
        bot.edit_message_text(prompts[prefix], call.message.chat.id, call.message.message_id)
        return

    if data == "admin_resync_regions" and is_admin(user_id):
        with state_lock:
            reorganize_inventory_by_region(product_inventory)
            sync_others_to_regions()
        save_inventory()
        bot.answer_callback_query(call.id, "⚡ Auto-sorted!", show_alert=True)
        bot.edit_message_text("📁🌈 <b>Region Settings</b>\n✅ Sorted!", call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_admin_region_folder_keyboard(user_id))
        return

    if data == "admin_region_folder" and is_admin(user_id):
        bot.answer_callback_query(call.id)
        bot.edit_message_text("📁🌈 <b>Region Settings</b>", call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_admin_region_folder_keyboard(user_id))
        return

    if data == "admin_country_folder" and is_admin(user_id):
        bot.answer_callback_query(call.id)
        bot.edit_message_text("🌍🌈 <b>Country Settings</b>", call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_admin_country_folder_keyboard(user_id))
        return

    if data == "admin_address_folder" and is_admin(user_id):
        bot.answer_callback_query(call.id)
        bot.edit_message_text(get_admin_address_folder_text(), call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_admin_address_folder_keyboard())
        return

    if data in {"admin_change_trc20", "admin_change_bep20", "admin_change_trc20_min", "admin_change_bep20_min"} and is_admin(user_id):
        mapping = {
            "admin_change_trc20": ("waiting_for_new_trc20", "🏦 Send TRC20 address:"),
            "admin_change_bep20": ("waiting_for_new_bep20", "🏦 Send BEP20 address:"),
            "admin_change_trc20_min": ("waiting_for_new_trc20_min", "💵 Send TRC20 min USDT:"),
            "admin_change_bep20_min": ("waiting_for_new_bep20_min", "💵 Send BEP20 min USDT:"),
        }
        st, prompt = mapping[data]
        with state_lock:
            user_states[user_id] = st
        bot.answer_callback_query(call.id)
        bot.edit_message_text(prompt, call.message.chat.id, call.message.message_id)
        return

    if data == "admin_change_support" and is_admin(user_id):
        with state_lock:
            user_states[user_id] = "waiting_for_new_support_username"
        bot.answer_callback_query(call.id)
        bot.edit_message_text("🎧 Send support usernames:", call.message.chat.id, call.message.message_id)
        return

    if (data.startswith("dep_accept_") or data.startswith("dep_reject_")) and is_admin(user_id):
        action = "accept" if data.startswith("dep_accept_") else "reject"
        dep_id = data[len("dep_accept_"):] if action == "accept" else data[len("dep_reject_"):]
        with state_lock:
            dep_info = pending_deposits.pop(dep_id, None)
            if dep_info:
                uid = int(dep_info["user_id"])
                amt = float(dep_info["amount"])
                oid = dep_info["order_id"]
                if action == "accept":
                    user_balances[uid] = round(user_balances.get(uid, 0.0) + amt, 3)
                    user_deposits.setdefault(uid, []).append({"text": f"Deposited ${amt:.2f} ({oid})", "timestamp": time.time()})
        if dep_info:
            remove_pending_deposit(dep_id)
            tt = LANG[get_lang(uid)]
            if action == "accept":
                save_user_data(uid)
                bot.answer_callback_query(call.id, "✅ Credited!", show_alert=True)
                bot.edit_message_text(f"✅🟢 Approved <b>${amt:.2f}</b> → <code>{uid}</code>", call.message.chat.id, call.message.message_id, parse_mode="HTML")
                try:
                    bot.send_message(uid, tt["dep_accepted_user"].format(amount=amt), parse_mode="HTML")
                except Exception:
                    pass
            else:
                tx = dep_info.get("txid", "")
                if tx:
                    unmark_txid_used(tx)
                bot.answer_callback_query(call.id, "❌ Rejected!", show_alert=True)
                bot.edit_message_text(f"❌🔴 Rejected <code>{oid}</code>", call.message.chat.id, call.message.message_id, parse_mode="HTML")
                try:
                    bot.send_message(uid, tt["dep_rejected_user"].format(order_id=oid), parse_mode="HTML")
                except Exception:
                    pass
        else:
            bot.answer_callback_query(call.id, "Already processed!", show_alert=True)
        return

    if data.startswith("send_order_id_"):
        oid = data.replace("send_order_id_", "")
        with state_lock:
            user_states[user_id] = f"waiting_for_txid_{oid}"
        bot.answer_callback_query(call.id)
        bot.edit_message_text(t["txid_prompt"].format(order_id=oid), call.message.chat.id, call.message.message_id, parse_mode="HTML")
        return

    if data == "admin_management" and is_admin(user_id):
        bot.answer_callback_query(call.id)
        bot.edit_message_text(f"👥🌈 <b>Users: {len(all_users)}</b>", call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_management_keyboard(user_id))
        return

    if data.startswith("mgmt_users_") and is_admin(user_id):
        page = int(data.replace("mgmt_users_", ""))
        markup, _, total = get_users_list_keyboard(page)
        bot.answer_callback_query(call.id)
        bot.edit_message_text(f"👥 <b>Total: {total}</b>", call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=markup)
        return

    if data == "mgmt_search_user" and is_admin(user_id):
        with state_lock:
            user_states[user_id] = "waiting_for_mgmt_search"
        bot.answer_callback_query(call.id)
        bot.edit_message_text("🔍 Send User ID:", call.message.chat.id, call.message.message_id)
        return

    if data == "mgmt_top_balance" and is_admin(user_id):
        top = sorted(all_users, key=lambda u: user_balances.get(int(u), 0.0), reverse=True)[:10]
        markup = types.InlineKeyboardMarkup(row_width=1)
        for idx, uid in enumerate(top):
            markup.add(types.InlineKeyboardButton(colored_btn(f"💎 {uid} · ${user_balances.get(int(uid), 0.0):.2f}", idx), callback_data=f"mgmt_user_{uid}"))
        markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text('Back')}", callback_data="admin_management"))
        bot.answer_callback_query(call.id)
        bot.edit_message_text(f"💎🌈 <b>{fancy_text('Top Balances')}</b>", call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=markup)
        return

    if data.startswith("mgmt_user_") and is_admin(user_id):
        uid = int(data.replace("mgmt_user_", ""))
        bot.answer_callback_query(call.id)
        bot.edit_message_text(get_user_detail_text(uid), call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_user_detail_keyboard(uid))
        return

    if (data.startswith("mgmt_bal_add_") or data.startswith("mgmt_bal_sub_") or data.startswith("mgmt_bal_set_")) and is_admin(user_id):
        action, uid = data.replace("mgmt_bal_", "").split("_")
        with state_lock:
            user_states[user_id] = f"waiting_for_mgmt_bal_{action}_{uid}"
        bot.answer_callback_query(call.id)
        bot.edit_message_text(f"💎 Send amount for <code>{uid}</code>:", call.message.chat.id, call.message.message_id, parse_mode="HTML")
        return

    if data.startswith("mgmt_bal_reset_") and is_admin(user_id):
        uid = int(data.replace("mgmt_bal_reset_", ""))
        with state_lock:
            user_balances[uid] = 0.0
        save_user_data(uid)
        bot.answer_callback_query(call.id, "Reset!", show_alert=True)
        bot.edit_message_text(get_user_detail_text(uid), call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_user_detail_keyboard(uid))
        return

    if data.startswith("mgmt_hist_pur_") and is_admin(user_id):
        uid = int(data.replace("mgmt_hist_pur_", ""))
        lines = [p.get("text", "") if isinstance(p, dict) else str(p) for p in user_purchases.get(uid, [])[-15:]]
        markup = types.InlineKeyboardMarkup().add(types.InlineKeyboardButton(f"🟦 < {fancy_text('Back')}", callback_data=f"mgmt_user_{uid}"))
        bot.answer_callback_query(call.id)
        bot.edit_message_text("📦 " + ("\n".join(lines) or "Empty"), call.message.chat.id, call.message.message_id, reply_markup=markup)
        return

    if data.startswith("mgmt_hist_dep_") and is_admin(user_id):
        uid = int(data.replace("mgmt_hist_dep_", ""))
        lines = [d.get("text", "") if isinstance(d, dict) else str(d) for d in user_deposits.get(uid, [])[-15:]]
        markup = types.InlineKeyboardMarkup().add(types.InlineKeyboardButton(f"🟦 < {fancy_text('Back')}", callback_data=f"mgmt_user_{uid}"))
        bot.answer_callback_query(call.id)
        bot.edit_message_text("💎 " + ("\n".join(lines) or "Empty"), call.message.chat.id, call.message.message_id, reply_markup=markup)
        return

    if data == "lang_toggle":
        with state_lock:
            user_languages[user_id] = "zh" if user_languages.get(user_id, "en") == "en" else "en"
        save_user_data(user_id)
        lang_code = get_lang(user_id)
        bot.answer_callback_query(call.id, "⚡ OK!")
        bot.edit_message_text(LANG[lang_code]["language"], call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_language_keyboard(user_id))
        bot.send_message(call.message.chat.id, "👇", reply_markup=get_main_menu_keyboard(user_id))
        return

    if data == "user_my_bills":
        p_lines = [p.get("text", "") if isinstance(p, dict) else str(p) for p in user_purchases.get(user_id, [])[-8:]]
        d_lines = [d.get("text", "") if isinstance(d, dict) else str(d) for d in user_deposits.get(user_id, [])[-8:]]
        txt = f"🧾🌈 <b>{fancy_text('Bills')}</b>\n📦 " + (" | ".join(p_lines) or "-") + "\n💎 " + (" | ".join(d_lines) or "-")
        markup = types.InlineKeyboardMarkup().add(types.InlineKeyboardButton(f"🟦 < {fancy_text(t['back'])}", callback_data="back_to_account"))
        bot.answer_callback_query(call.id)
        bot.edit_message_text(txt, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=markup)
        return

    if data == "back_to_account":
        bot.answer_callback_query(call.id)
        bot.edit_message_text(get_account_text(call.from_user, user_id, lang_code), call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_account_keyboard(user_id))
        return

    if data.startswith("select_region_"):
        r_key = data.replace("select_region_", "")
        r_data = get_regions_dict().get(r_key, {})
        bot.answer_callback_query(call.id)
        bot.edit_message_text(t["region_countries"].format(region_name=fancy_text(get_region_display_text(r_key, r_data, lang_code))), call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_region_countries_keyboard(r_key, user_id))
        return

    if data.startswith("select_country_"):
        region_key, country = data.replace("select_country_", "").split("__", 1)
        c_data = get_region_items(region_key).get(country, {})
        price = float(c_data.get("price", 1.0))
        code = "" if c_data.get("is_others") else c_data.get("code", "")
        code_part = f" <code>({code})</code>" if code else ""
        flag = "📦" if c_data.get("is_others") else get_country_flag(country, code)
        raw_name = c_data.get("names", {}).get(lang_code, country) if isinstance(c_data.get("names"), dict) else country
        name = format_country_display_name(country, raw_name, lang_code)
        stock = len(c_data.get("stock_entries", [])) if c_data.get("is_others") else (len(c_data.get("accounts", [])) + sum(len(zf.get("extracted_files", [])) for zf in c_data.get("zip_files", []) if isinstance(zf, dict)))
        dur_val = c_data.get("duration", "") if c_data.get("is_others") and c_data.get("others_cat") == "vpn" else ""
        duration_line = f"\n⏳ Duration: <b>{fancy_text(dur_val)}</b>" if dur_val else ""
        markup = types.InlineKeyboardMarkup(row_width=1).add(
            types.InlineKeyboardButton(colored_btn(t["select_qty_btn"], 1), callback_data=f"buy_country_{region_key}__{country}"),
            types.InlineKeyboardButton(f"🟦 < {fancy_text(t['back'])}", callback_data=f"select_region_{region_key}"),
        )
        bot.answer_callback_query(call.id)
        bot.edit_message_text(t["country_detail"].format(badge=stock_badge(stock), flag=flag, name=fancy_text(name), code_part=code_part, price=price, stock=stock, duration_line=duration_line), call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=markup)
        return

    if data.startswith("buy_country_"):
        region_key, country = data.replace("buy_country_", "").split("__", 1)
        c_data = get_region_items(region_key).get(country, {})
        flag = "📦" if c_data.get("is_others") else get_country_flag(country, c_data.get("code", ""))
        raw_name = c_data.get("names", {}).get(lang_code, country) if isinstance(c_data.get("names"), dict) else country
        name = format_country_display_name(country, raw_name, lang_code)
        bot.answer_callback_query(call.id)
        bot.edit_message_text(t["qty_header"].format(flag=flag, name=fancy_text(name)), call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_quantity_keyboard(region_key, country, user_id))
        return

    if data.startswith("qty_other_"):
        with state_lock:
            user_states[user_id] = f"waiting_for_custom_qty_{data.replace('qty_other_', '')}"
        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, t["enter_custom_qty"])
        return

    if data.startswith("qty_"):
        rem = data.replace("qty_", "")
        idx = rem.rfind("_")
        region_key, item_key = rem[:idx].split("__", 1)
        qty = int(rem[idx + 1:])
        bot.answer_callback_query(call.id)
        try:
            bot.delete_message(call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        process_product_purchase(call.message.chat.id, user_id, region_key, item_key, qty)
        return

    if data == "admin_add_region" and is_admin(user_id):
        with state_lock:
            user_states[user_id] = "waiting_for_new_region"
        bot.answer_callback_query(call.id)
        bot.edit_message_text("🌍 Send exact region title:", call.message.chat.id, call.message.message_id)
        return

    if data == "admin_edit_regions_menu" and is_admin(user_id):
        markup = types.InlineKeyboardMarkup(row_width=1)
        for idx, (r_key, r_data) in enumerate(get_regions_dict().items()):
            title = get_region_display_text(r_key, r_data, "en")
            markup.add(
                types.InlineKeyboardButton(colored_btn(f"✏️ {title}", idx), callback_data=f"admin_rename_region_{r_key}"),
                types.InlineKeyboardButton(colored_btn(f"❌ {title}", 2), callback_data=f"admin_delete_region_{r_key}"),
            )
        markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text(t['back'])}", callback_data="admin_region_folder"))
        bot.answer_callback_query(call.id)
        bot.edit_message_text("🌐 Regions:", call.message.chat.id, call.message.message_id, reply_markup=markup)
        return

    if data.startswith("admin_rename_region_") and is_admin(user_id):
        with state_lock:
            user_states[user_id] = f"waiting_for_rename_region_{data.replace('admin_rename_region_', '')}"
        bot.answer_callback_query(call.id)
        bot.edit_message_text("✏️ Send exact new title:", call.message.chat.id, call.message.message_id)
        return

    if data.startswith("admin_delete_region_") and is_admin(user_id):
        with state_lock:
            get_regions_dict().pop(data.replace("admin_delete_region_", ""), None)
        save_inventory()
        bot.answer_callback_query(call.id, "Deleted")
        bot.edit_message_text("📁🌈 <b>Region Settings</b>", call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_admin_region_folder_keyboard(user_id))
        return

    if data == "admin_add_country_region_menu" and is_admin(user_id):
        markup = types.InlineKeyboardMarkup(row_width=1)
        for idx, (r_key, r_data) in enumerate(get_regions_dict().items()):
            markup.add(types.InlineKeyboardButton(colored_btn(f"➕ {get_region_display_text(r_key, r_data, 'en')}", idx), callback_data=f"admin_add_country_in_{r_key}"))
        markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text(t['back'])}", callback_data="admin_country_folder"))
        bot.answer_callback_query(call.id)
        bot.edit_message_text("Select fallback region:", call.message.chat.id, call.message.message_id, reply_markup=markup)
        return

    if data.startswith("admin_add_country_in_") and is_admin(user_id):
        with state_lock:
            temp_admin_data[f"add_country_region_{user_id}"] = data.replace("admin_add_country_in_", "")
            user_states[user_id] = "waiting_for_new_country"
        bot.answer_callback_query(call.id)
        bot.edit_message_text("🌍 Enter country name:", call.message.chat.id, call.message.message_id)
        return

    if data == "admin_edit_countries_region_menu" and is_admin(user_id):
        markup = types.InlineKeyboardMarkup(row_width=1)
        for idx, (r_key, r_data) in enumerate(get_regions_dict().items()):
            markup.add(types.InlineKeyboardButton(colored_btn(f"📁 {get_region_display_text(r_key, r_data, 'en')}", idx), callback_data=f"admin_edit_countries_in_{r_key}"))
        markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text(t['back'])}", callback_data="admin_country_folder"))
        bot.answer_callback_query(call.id)
        bot.edit_message_text("Select region:", call.message.chat.id, call.message.message_id, reply_markup=markup)
        return

    if data.startswith("admin_edit_countries_in_") and is_admin(user_id):
        r_key = data.replace("admin_edit_countries_in_", "")
        markup = types.InlineKeyboardMarkup(row_width=1)
        for idx, (c_name, c_val) in enumerate(get_region_items(r_key).items()):
            flag = get_country_flag(c_name, c_val.get("code", "") if isinstance(c_val, dict) else "")
            markup.add(
                types.InlineKeyboardButton(colored_btn(f"💵 {flag} {c_name}", idx), callback_data=f"admin_edit_price_{r_key}__{c_name}"),
                types.InlineKeyboardButton(colored_btn(f"✏️ {flag} {c_name}", idx + 1), callback_data=f"admin_rename_country_{r_key}__{c_name}"),
                types.InlineKeyboardButton(colored_btn(f"❌ {flag} {c_name}", 2), callback_data=f"admin_delete_country_{r_key}__{c_name}"),
            )
        markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text(t['back'])}", callback_data="admin_edit_countries_region_menu"))
        bot.answer_callback_query(call.id)
        bot.edit_message_text("🌐 Countries:", call.message.chat.id, call.message.message_id, reply_markup=markup)
        return

    if data.startswith("admin_edit_price_") and is_admin(user_id):
        region_key, country_name = data.replace("admin_edit_price_", "").split("__", 1)
        with state_lock:
            user_states[user_id] = f"waiting_for_edit_price_{region_key}__{country_name}"
        bot.answer_callback_query(call.id)
        bot.edit_message_text(f"💵 New price for {country_name}:", call.message.chat.id, call.message.message_id)
        return

    if data.startswith("admin_rename_country_") and is_admin(user_id):
        region_key, country_name = data.replace("admin_rename_country_", "").split("__", 1)
        with state_lock:
            user_states[user_id] = f"waiting_for_rename_country_{region_key}__{country_name}"
        bot.answer_callback_query(call.id)
        bot.edit_message_text(f"✏️ New name for {country_name}:", call.message.chat.id, call.message.message_id)
        return

    if data.startswith("admin_delete_country_") and is_admin(user_id):
        region_key, country_name = data.replace("admin_delete_country_", "").split("__", 1)
        with state_lock:
            get_region_items(region_key).pop(country_name, None)
        save_inventory()
        bot.answer_callback_query(call.id, "Deleted")
        bot.edit_message_text("🌍🌈 <b>Country Settings</b>", call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_admin_country_folder_keyboard(user_id))
        return

    if data == "admin_add_zip_region_menu" and is_admin(user_id):
        markup = types.InlineKeyboardMarkup(row_width=1)
        for idx, (r_key, r_data) in enumerate(get_regions_dict().items()):
            markup.add(types.InlineKeyboardButton(colored_btn(f"📁 {get_region_display_text(r_key, r_data, 'en')}", idx), callback_data=f"admin_zip_countries_in_{r_key}"))
        markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text(t['back'])}", callback_data="admin_back"))
        bot.answer_callback_query(call.id)
        bot.edit_message_text("Select region for ZIP:", call.message.chat.id, call.message.message_id, reply_markup=markup)
        return

    if data.startswith("admin_zip_countries_in_") and is_admin(user_id):
        r_key = data.replace("admin_zip_countries_in_", "")
        markup = types.InlineKeyboardMarkup(row_width=1)
        for idx, c_name in enumerate(get_region_items(r_key)):
            markup.add(types.InlineKeyboardButton(colored_btn(f"🗂️ {c_name}", idx), callback_data=f"select_zip_country_{r_key}__{c_name}"))
        markup.add(types.InlineKeyboardButton(f"🟦 < {fancy_text(t['back'])}", callback_data="admin_add_zip_region_menu"))
        bot.answer_callback_query(call.id)
        bot.edit_message_text("Select country for ZIP:", call.message.chat.id, call.message.message_id, reply_markup=markup)
        return

    if data.startswith("select_zip_country_") and is_admin(user_id):
        region_key, country_name = data.replace("select_zip_country_", "").split("__", 1)
        with state_lock:
            temp_admin_data[user_id] = {"region": region_key, "country": country_name}
            user_states[user_id] = "waiting_for_zip_file"
        bot.answer_callback_query(call.id)
        bot.edit_message_text(f"📁 Send .zip for {country_name}:", call.message.chat.id, call.message.message_id)
        return

    if data == "admin_broadcast_start" and is_admin(user_id):
        with state_lock:
            user_states[user_id] = "waiting_for_broadcast_message"
        bot.answer_callback_query(call.id)
        bot.edit_message_text("📢 Send broadcast content:", call.message.chat.id, call.message.message_id)
        return

    if data == "admin_back" and is_admin(user_id):
        if not can_access_admin_panel(user_id):
            bot.answer_callback_query(call.id, ADMIN_PANEL_NOTE, show_alert=True)
            return
        bot.answer_callback_query(call.id)
        bot.edit_message_text(f"🛠️🌈 <b>{fancy_text('Admin Control Center')}</b>", call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_admin_panel_keyboard(user_id))
        return

    if data == "noop":
        bot.answer_callback_query(call.id)
        return

    if data in {"btn_deposit_open", "dep_confirm", "▲ Deposit"}:
        if not USER_DEPOSIT_ENABLED and not is_dev(user_id):
            bot.answer_callback_query(call.id, USER_DEPOSIT_NOTE, show_alert=True)
            return
        bot.answer_callback_query(call.id)
        bot.edit_message_text(t["deposit"], call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_select_amount_keyboard(user_id))
        return

    if data.startswith("amt_"):
        if not USER_DEPOSIT_ENABLED and not is_dev(user_id):
            bot.answer_callback_query(call.id, USER_DEPOSIT_NOTE, show_alert=True)
            return
        if data == "amt_other":
            with state_lock:
                user_states[user_id] = "waiting_for_custom_amount"
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, t["deposit_select_amt"].format(min_limit=get_min_deposit_any()), parse_mode="HTML")
        else:
            val = float(data.split("_")[1])
            with state_lock:
                user_amounts[user_id] = val
                user_states[user_id] = "waiting_for_payment_method"
            bot.answer_callback_query(call.id)
            bot.edit_message_text(t["selected_amount_pay"].format(amount=val), call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_payment_methods_keyboard(user_id))
        return

    if data in {"order_usdt_trc20", "order_usdt_bep20"}:
        if not USER_DEPOSIT_ENABLED and not is_dev(user_id):
            bot.answer_callback_query(call.id, USER_DEPOSIT_NOTE, show_alert=True)
            return
        is_trc = data == "order_usdt_trc20"
        net_min = MIN_DEPOSIT_TRC20 if is_trc else MIN_DEPOSIT_BEP20
        with state_lock:
            current_amount = user_amounts.get(user_id, net_min)
        if current_amount < net_min:
            bot.answer_callback_query(call.id, t["min_network"].format(min_limit=net_min), show_alert=True)
            return
        order_id = f"ORD-{uuid.uuid4().hex[:8].upper()}"
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        if is_trc:
            calc = current_amount * (10.016 / 10.0)
            currency, addr, net, code = "USDT · TRC20", USDT_TRC20_ADDRESS, "Tron (TRC20)", "tron"
        else:
            calc = current_amount * (10.076 / 10.0)
            currency, addr, net, code = "USDT · BEP20", USDT_BEP20_ADDRESS, "BNB Smart Chain (BEP20)", "bsc"
        with state_lock:
            temp_admin_data[f"order_meta_{order_id}"] = {"amount": float(current_amount), "method": currency}
            user_deposits.setdefault(user_id, []).append({"text": f"Order {order_id} ${current_amount:.2f} ({currency})", "timestamp": time.time()})
        save_user_data(user_id)
        order_text = t["order_box"].format(
            currency=currency, send_num=f"{calc:.3f}", credit=f"${current_amount:.2f}",
            order_id=order_id, network=net, address=addr, expires=now_str,
            send_val=f"{calc:.3f} USDT", amount=current_amount,
        )
        bot.answer_callback_query(call.id)
        bot.edit_message_text(order_text, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_order_created_keyboard(code, order_id, user_id))
        return

    if data == "back_to_products_menu":
        sync_others_to_regions()
        bot.answer_callback_query(call.id)
        bot.edit_message_text(t["products"], call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_products_regions_keyboard(user_id))
        return

    if data in {"go_main_menu", "dep_cancel"}:
        bot.answer_callback_query(call.id)
        with state_lock:
            user_states.pop(user_id, None)
            temp_admin_data.pop(f"oth_add_{user_id}", None)
        try:
            bot.delete_message(call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        send_welcome_to(call.message.chat.id, call.from_user)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    print(f"⚡ Colorful Webhook Bot running on port {port}...")
    app.run(host="0.0.0.0", port=port)
