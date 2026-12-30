import base64
import copy
import io
import os
import random
import threading
import time
import uuid
from datetime import datetime, timezone

import pyzipper
import requests
import telebot
from flask import Flask, request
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

# Support Usernames, Channel & Admin IDs
SUPPORT_USERNAMES = ["@yanzu555888", "@btc88oo"]
CHANNEL_USERNAME = "@TG_WS_bulk"
ADMIN_IDS = [8851006535, 6911427937]
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "N1010")
USDT_TRC20_ADDRESS = os.environ.get("USDT_TRC20_ADDRESS", "TW3gYi4JW1Hdux7osirWetpcbgJfyrng5J")
USDT_BEP20_ADDRESS = os.environ.get("USDT_BEP20_ADDRESS", "0xa3c93bd81ef7a6d47164a437fd357662aa8c0341")
MIN_DEPOSIT_TRC20 = float(os.environ.get("MIN_DEPOSIT_TRC20", os.environ.get("MIN_DEPOSIT", "2.00")))
MIN_DEPOSIT_BEP20 = float(os.environ.get("MIN_DEPOSIT_BEP20", os.environ.get("MIN_DEPOSIT", "2.00")))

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


def get_min_deposit_any():
    return min(MIN_DEPOSIT_TRC20, MIN_DEPOSIT_BEP20)


def format_support_channel_block(lang_code="en"):
    support_lines = "\n".join(f"Support: {u}" for u in SUPPORT_USERNAMES)
    if lang_code == "zh":
        return f"{support_lines}\n频道: {CHANNEL_USERNAME}"
    return f"{support_lines}\nchannel: {CHANNEL_USERNAME}"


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
    # Asia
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
    "thailand": "reg_asia", "turkey": "reg_asia", "turkmenistan": "reg_asia",
    "uae": "reg_asia", "united arab emirates": "reg_asia",
    "uzbekistan": "reg_asia", "vietnam": "reg_asia", "yemen": "reg_asia",
    # Europe
    "albania": "reg_europe", "andorra": "reg_europe", "austria": "reg_europe",
    "belarus": "reg_europe", "belgium": "reg_europe", "bosnia": "reg_europe",
    "bulgaria": "reg_europe", "croatia": "reg_europe", "czech republic": "reg_europe",
    "czechia": "reg_europe", "denmark": "reg_europe", "estonia": "reg_europe",
    "finland": "reg_europe", "france": "reg_europe", "germany": "reg_europe",
    "greece": "reg_europe", "hungary": "reg_europe", "iceland": "reg_europe",
    "ireland": "reg_europe", "italy": "reg_europe", "latvia": "reg_europe",
    "liechtenstein": "reg_europe", "lithuania": "reg_europe", "luxembourg": "reg_europe",
    "malta": "reg_europe", "moldova": "reg_europe", "monaco": "reg_europe",
    "montenegro": "reg_europe", "netherlands": "reg_europe", "north macedonia": "reg_europe",
    "norway": "reg_europe", "poland": "reg_europe", "portugal": "reg_europe",
    "romania": "reg_europe", "russia": "reg_europe", "san marino": "reg_europe",
    "serbia": "reg_europe", "slovakia": "reg_europe", "slovenia": "reg_europe",
    "spain": "reg_europe", "sweden": "reg_europe", "switzerland": "reg_europe",
    "ukraine": "reg_europe", "uk": "reg_europe", "united kingdom": "reg_europe",
    "vatican city": "reg_europe",
    # Africa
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
    "morocco": "reg_africa", "mozambique": "reg_africa", "namibia": "reg_africa",
    "niger": "reg_africa", "nigeria": "reg_africa", "rwanda": "reg_africa",
    "sao tome and principe": "reg_africa", "senegal": "reg_africa", "seychelles": "reg_africa",
    "sierra leone": "reg_africa", "somalia": "reg_africa", "south africa": "reg_africa",
    "south sudan": "reg_africa", "sudan": "reg_africa", "tanzania": "reg_africa",
    "togo": "reg_africa", "tunisia": "reg_africa", "uganda": "reg_africa",
    "zambia": "reg_africa", "zimbabwe": "reg_africa",
    # America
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
    # Oceania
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
    if isinstance(r_data, dict):
        custom_title = (r_data.get("title") or "").strip()
        if custom_title:
            return custom_title
        fallback = r_data.get("label_zh" if lang_code == "zh" else "label_en")
        if fallback:
            return str(fallback).strip()
    return str(r_key).strip()


def get_region_stock_and_price(r_data):
    total_stock = 0
    prices = []

    if isinstance(r_data, dict):
        items = r_data.get("items", {})
        if isinstance(items, dict):
            for c_data in items.values():
                if not isinstance(c_data, dict):
                    continue
                zip_list = c_data.get("zip_files", [])
                zip_cnt = sum(
                    len(zf.get("extracted_files", []))
                    for zf in zip_list
                    if isinstance(zf, dict)
                )
                acc_cnt = len(c_data.get("accounts", [])) if isinstance(c_data.get("accounts"), list) else 0
                total_stock += acc_cnt + zip_cnt

                try:
                    price_val = float(c_data.get("price", 0.0))
                    prices.append(price_val)
                except (TypeError, ValueError):
                    pass

    if not prices:
        price_label = "$0.00"
    else:
        min_p = min(prices)
        max_p = max(prices)
        price_label = f"${min_p:.2f}" if abs(min_p - max_p) < 1e-9 else f"${min_p:.2f}-${max_p:.2f}"

    return total_stock, price_label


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
    return total_qty, round(total_amount, 2)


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
            f"👤 个人中心\n"
            f"├─ TG ID: {user.id}\n"
            f"├─ 用户名: {username}\n"
            f"├─ 姓名: {full_name}\n"
            f"└─ 注册时间: {reg_date}\n\n"
            f"├─ 购买总数: {total_qty}\n"
            f"├─ 消费总额: {total_amount:.2f} USDT\n"
            f"└─ 当前余额: {balance_val:.2f} USDT"
        )

    return (
        f"👤 Personal Center\n"
        f"├─ TG ID: {user.id}\n"
        f"├─ Username: {username}\n"
        f"├─ Name: {full_name}\n"
        f"└─ Registration date: {reg_date}\n\n"
        f"├─ Total quantity: {total_qty}\n"
        f"├─ Total amount: {total_amount:.2f} USDT\n"
        f"└─ Balance: {balance_val:.2f} USDT"
    )


# ----------------- FLASK WEB SERVER & WEBHOOK ROUTE -----------------
app = Flask(__name__)


@app.route("/")
def home():
    return "Telegram Bot is Running via Webhook!"


@app.route(f"/{WEBHOOK_SECRET}", methods=["POST"])
def webhook():
    if TELEGRAM_WEBHOOK_SECRET:
        if request.headers.get("X-Telegram-Bot-Api-Secret-Token") != TELEGRAM_WEBHOOK_SECRET:
            return "", 403
    if request.headers.get("content-type") == "application/json":
        json_string = request.get_data().decode("utf-8")
        update = telebot.types.Update.de_json(json_string)
        bot.process_new_updates([update])
        return "", 200
    return "", 403


# --------------------------------------------------------------------------

DEFAULT_REGIONS = {
    "reg_asia": {
        "title": "🌐⚡ Asian countries ⚡ Direct login + agreement",
        "label_en": "Asian countries",
        "label_zh": "亚洲国家",
        "subtitle": "Direct login + agreement",
        "items": {
            "Bangladesh": {"code": "+880", "price": 1.50, "names": {"en": "Bangladesh", "zh": "孟加拉国"}, "accounts": [], "zip_files": []},
            "India": {"code": "+91", "price": 1.20, "names": {"en": "India", "zh": "印度"}, "accounts": [], "zip_files": []},
            "Pakistan": {"code": "+92", "price": 1.50, "names": {"en": "Pakistan", "zh": "巴基斯坦"}, "accounts": [], "zip_files": []},
            "Indonesia": {"code": "+62", "price": 2.20, "names": {"en": "Indonesia", "zh": "印度尼西亚"}, "accounts": [], "zip_files": []},
        },
    },
    "reg_europe": {
        "title": "🌐⚡ European countries ⚡ Direct login + agreement",
        "label_en": "European countries",
        "label_zh": "欧洲国家",
        "subtitle": "Direct login + agreement",
        "items": {},
    },
    "reg_africa": {
        "title": "🌐⚡ African countries ⚡ Direct login + agreement",
        "label_en": "African countries",
        "label_zh": "非洲国家",
        "subtitle": "Direct login + agreement",
        "items": {},
    },
    "reg_america": {
        "title": "🌐⚡ American Countries ⚡ Direct Login + Agreement",
        "label_en": "American Countries",
        "label_zh": "美洲国家",
        "subtitle": "Direct Login + Agreement",
        "items": {
            "Usa": {"code": "+1", "price": 3.00, "names": {"en": "USA", "zh": "美国"}, "accounts": [], "zip_files": []},
            "Brazil": {"code": "+55", "price": 2.00, "names": {"en": "Brazil", "zh": "巴西"}, "accounts": [], "zip_files": []},
        },
    },
    "reg_oceania": {
        "title": "🌐⚡ Oceania countries ⚡ Direct login + agreement",
        "label_en": "Oceania countries",
        "label_zh": "大洋洲国家",
        "subtitle": "Direct login + agreement",
        "items": {},
    },
}


def make_default_regions_copy():
    out = {}
    for r_key, r_val in DEFAULT_REGIONS.items():
        out[r_key] = {
            "title": r_val["title"],
            "label_en": r_val["label_en"],
            "label_zh": r_val["label_zh"],
            "subtitle": r_val["subtitle"],
            "items": {k: copy.deepcopy(v) for k, v in r_val["items"].items()},
        }
    return out


product_inventory = {"Regions": make_default_regions_copy()}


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
        region = {
            "title": region_key,
            "label_en": region_key,
            "label_zh": region_key,
            "subtitle": "",
            "items": {},
        }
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
            regions[r_key] = {
                "title": r_def["title"],
                "label_en": r_def["label_en"],
                "label_zh": r_def["label_zh"],
                "subtitle": r_def["subtitle"],
                "items": {},
            }
        regions[r_key].setdefault("items", {})

    moved = []
    for r_key, r_data in list(regions.items()):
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
                moved.append((c_key, r_key, target_region))

    if moved:
        print(f"Auto-reorganized countries across regions: {moved}")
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
        if "title" not in r_val or not r_val["title"]:
            r_val["title"] = r_val.get("label_en") or r_key
        items = r_val.get("items")
        if not isinstance(items, dict):
            items = {}
            r_val["items"] = items
        for c_key, c_val in list(items.items()):
            if not isinstance(c_val, dict):
                c_val = {
                    "code": "",
                    "price": 1.00,
                    "names": {"en": c_key, "zh": format_country_display_name(c_key, c_key, "zh")},
                    "accounts": [],
                    "zip_files": [],
                }
                items[c_key] = c_val
            if not isinstance(c_val.get("accounts"), list):
                c_val["accounts"] = []
            if not isinstance(c_val.get("zip_files"), list):
                c_val["zip_files"] = []
            else:
                for zf in c_val["zip_files"]:
                    if isinstance(zf, dict) and not isinstance(zf.get("extracted_files"), list):
                        zf["extracted_files"] = []

    return reorganize_inventory_by_region(inv)


# ----------------- FIREBASE HELPER FUNCTIONS -----------------
def fb_get(path):
    try:
        response = requests.get(f"{FIREBASE_URL}/{path}.json", timeout=15)
        if response.status_code == 200:
            return response.json()
    except Exception as e:
        print(f"Firebase GET Error ({path}): {e}")
    return None


def fb_put(path, data):
    try:
        response = requests.put(f"{FIREBASE_URL}/{path}.json", json=data, timeout=20)
        if response.status_code != 200:
            print(f"Firebase PUT Failed ({path}): {response.status_code} - {response.text}")
        return response.status_code == 200
    except Exception as e:
        print(f"Firebase PUT Error ({path}): {e}")
    return False


def fb_delete(path):
    try:
        response = requests.delete(f"{FIREBASE_URL}/{path}.json", timeout=15)
        return response.status_code == 200
    except Exception as e:
        print(f"Firebase DELETE Error ({path}): {e}")
    return False


def load_data_from_firebase():
    global user_balances, user_purchases, user_deposits, user_reg_dates, user_languages, all_users
    global product_inventory, SUPPORT_USERNAMES, CHANNEL_USERNAME, pending_deposits, used_txids
    global USDT_TRC20_ADDRESS, USDT_BEP20_ADDRESS, MIN_DEPOSIT_TRC20, MIN_DEPOSIT_BEP20

    b = fb_get("user_balances")
    if b and isinstance(b, dict):
        user_balances = {int(k): float(v) for k, v in b.items() if v is not None}

    p = fb_get("user_purchases")
    if p and isinstance(p, dict):
        user_purchases = {int(k): v for k, v in p.items() if v is not None}

    d = fb_get("user_deposits")
    if d and isinstance(d, dict):
        user_deposits = {int(k): v for k, v in d.items() if v is not None}

    r = fb_get("user_reg_dates")
    if r and isinstance(r, dict):
        user_reg_dates = {int(k): str(v) for k, v in r.items() if v is not None}

    l = fb_get("user_languages")
    if l and isinstance(l, dict):
        user_languages = {int(k): v for k, v in l.items() if v is not None}

    u = fb_get("all_users")
    if u and isinstance(u, dict):
        all_users = set(int(k) for k, v in u.items() if v)

    pd = fb_get("pending_deposits")
    if pd and isinstance(pd, dict):
        pending_deposits = pd

    tx = fb_get("used_txids")
    if tx and isinstance(tx, list):
        used_txids = set(tx)
    elif tx and isinstance(tx, dict):
        used_txids = set(tx.keys())

    inv = fb_get("product_inventory")
    if inv and isinstance(inv, dict):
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
        if pay_cfg.get("min_deposit_trc20") is not None:
            try:
                val = float(pay_cfg["min_deposit_trc20"])
                if val > 0:
                    MIN_DEPOSIT_TRC20 = round(val, 2)
            except (TypeError, ValueError):
                pass
        elif pay_cfg.get("min_deposit") is not None:
            try:
                val = float(pay_cfg["min_deposit"])
                if val > 0:
                    MIN_DEPOSIT_TRC20 = round(val, 2)
            except (TypeError, ValueError):
                pass
        if pay_cfg.get("min_deposit_bep20") is not None:
            try:
                val = float(pay_cfg["min_deposit_bep20"])
                if val > 0:
                    MIN_DEPOSIT_BEP20 = round(val, 2)
            except (TypeError, ValueError):
                pass
        elif pay_cfg.get("min_deposit") is not None:
            try:
                val = float(pay_cfg["min_deposit"])
                if val > 0:
                    MIN_DEPOSIT_BEP20 = round(val, 2)
            except (TypeError, ValueError):
                pass


def ensure_user_registered(user_id):
    is_new = False
    if user_id not in all_users:
        all_users.add(user_id)
        is_new = True
    if user_id not in user_balances:
        user_balances[user_id] = 0.00
    if user_id not in user_purchases:
        user_purchases[user_id] = []
    if user_id not in user_deposits:
        user_deposits[user_id] = []
    if user_id not in user_reg_dates or not user_reg_dates[user_id]:
        user_reg_dates[user_id] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    if is_new:
        save_user_data(user_id)


def save_user_data(user_id):
    fb_put(f"user_balances/{user_id}", user_balances.get(user_id, 0.0))
    fb_put(f"user_purchases/{user_id}", user_purchases.get(user_id, []))
    fb_put(f"user_deposits/{user_id}", user_deposits.get(user_id, []))
    fb_put(f"user_reg_dates/{user_id}", user_reg_dates.get(user_id, ""))
    fb_put(f"user_languages/{user_id}", user_languages.get(user_id, "en"))
    fb_put(f"all_users/{user_id}", True)


def save_inventory():
    return fb_put("product_inventory", product_inventory)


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


def save_used_txids():
    fb_put("used_txids", list(used_txids))


print("Initializing & Loading data from Firebase...")
load_data_from_firebase()


def setup_bot_startup():
    try:
        commands = [telebot.types.BotCommand("/start", "Re-start Bot & Open Menu")]
        bot.set_my_commands(commands)
        if RENDER_URL:
            clean_render_url = RENDER_URL.rstrip("/")
            current_webhook = bot.get_webhook_info().url
            target_webhook = f"{clean_render_url}/{WEBHOOK_SECRET}"
            if current_webhook != target_webhook:
                bot.remove_webhook()
                time.sleep(0.5)
                kwargs = {"url": target_webhook}
                if TELEGRAM_WEBHOOK_SECRET:
                    kwargs["secret_token"] = TELEGRAM_WEBHOOK_SECRET
                bot.set_webhook(**kwargs)
                print(f"Webhook set to: {target_webhook}")
    except Exception as e:
        print(f"Startup webhook/command setup warning: {e}")


setup_bot_startup()
# ----------------- END FIREBASE & STARTUP HELPERS -----------------


def is_admin(user_id):
    return int(user_id) in ADMIN_IDS


LANG = {
    "en": {
        "welcome": (
            "✅Our store business\n\n"
            "Aircraft number, agreement number, direct landing number (tdata) wholesale/retail! Wholesale price for one ❗️ Open an airplane membership\n"
            "One-month membership, three-month membership, half-year membership, one-year membership\n\n"
            "❗️ For unused products from our store, please purchase a small amount for testing first to avoid unnecessary disputes! Thank you for your cooperation!\n\n"
            "❗️ Disclaimer: All products in this store are for entertainment testing only and may not be used for illegal activities! Please comply with local laws and regulations!\n\n"
            "✅Recent risk control has been serious, special friendly reminder\n\n"
            "‼️Batch pickup is completed, please check the account status according to the proportion\n"
            "‼️If there is any problem with your account, please leave a message within two hours and I will handle it. It will not expire soon.\n"
            "    Do not accept after-sales service after use\n"
            "All accounts,‼️After-sales time: First login completed within one hour after purchase‼️\n\n"
            "After-sales standards: include first sign-in, two-way, dead account, frozen. Regarding the situation where the number is lost within seconds after the account is added, please pick up a small amount to test first. If it is normal, you can continue to purchase‼️\n\n"
            "👤 {user_name}\n{contact_block}"
        ),
        "products": (
            "🛒 Please select a product:\n\n"
            "⚠️ If you have not used our products, please purchase a small amount for testing first to avoid unnecessary disputes! Thank you for your cooperation!\n\n"
            "⚠️ After-sales rules: first login, first login two-way, first login freeze, the freezing time is calculated according to the official freezing time, and compensation is guaranteed for freezing before leaving the warehouse. Account use, upper control, changing avatar, joining groups, adding people, and private messages are all account uses, and there will be no compensation for freezing in both directions after use."
        ),
        "region_countries": "📁 {region_name}\n\nSelect a country:",
        "account": "◆ USER CENTER / ACCOUNT\n────────────────────────\nUser ID: {user_id}\nUsername: {username}\nBalance: ${balance:.2f}\nPurchased: {purchased_total}",
        "deposit": "Select amount (USDT):",
        "support": "📞 Support Center\n\nFor any help, issues or assistance, please contact:\n{contact_block}",
        "stars": "⭐ Stars & Premium\n\nFor Telegram Stars & Premium orders, please contact:\n{contact_block}",
        "language": "🌐 Language Settings\n\nPlease click the button below to switch language:",
        "admin": "🛠️ Welcome to Admin Panel\n\nChoose an option below:",
        "menu_products": "🛍️ Products",
        "menu_account": "👤 Account",
        "menu_lang": "🌐 Language",
        "menu_balance": "💰 Balance",
        "menu_support": "💬 Support",
        "menu_stars": "⭐ Stars & Premium",
        "menu_admin": "🛠️ Admin Panel",
        "select_qty": "🔢 Select Quantity:\n\nChoose how many items you want to buy:",
        "select_country": "🌍 Select a country & phone code:",
        "back": "< Back",
        "main_menu": "< Main Menu",
        "other_amt": "Other Amount",
        "other_qty": "Other Quantity",
        "cancel": "< Cancel",
        "stock": "Stock",
        "price": "Price",
        "purchase_success": "✅ Purchase Successful!",
        "insufficient_stock": "❌ Insufficient stock! Available stock: {stock} items.",
        "insufficient_balance": "❌ Insufficient balance!\nRequired: ${required:.2f}\nYour Balance: ${balance:.2f}\nPlease deposit first.",
        "balance_text": "Remaining Balance:",
        "deposit_select_amt": "Enter custom deposit amount (USDT, Min ${min_limit:.2f}):",
        "min_network": "❌ Minimum deposit for this network is ${min_limit:.2f}!",
        "min_deposit_err": "❌ Minimum deposit amount is ${min_limit:.2f}. Please enter again:",
        "invalid_amount": "❌ Invalid amount. Please enter a valid number (e.g., 2 or 10):",
        "selected_amount_pay": "💰 Selected Amount: ${amount:.2f}\n\nPlease select your preferred payment method:",
        "pay_trc20": "💵 USDT (TRC20) (Min ${min_limit:.2f})",
        "pay_bep20": "💵 USDT (BEP20) (Min ${min_limit:.2f})",
        "send_txid_btn": "📤 Send Order Id / TxID",
        "txid_prompt": "📤 Please send your payment Transaction ID (TxID) or Proof:\n\nOrder ID: {order_id}",
        "proof_sent": "📤 Your payment proof / Order ID has been sent to the admin successfully. Please wait for verification.",
        "txid_used": "❌ This Order ID / TxID has already been used! Each ID can only be used once for a deposit.",
        "country_detail": "{flag} Country: {name} ({code})\n\n💰 Price: ${price:.2f}\n📦 Available Stock: {stock} items\n\nClick below to proceed to quantity selection:",
        "select_qty_btn": "🛒 Select Quantity",
        "qty_header": "🔢 Select Quantity for {flag} {name}:\n\nChoose how many items you want to buy:",
        "enter_custom_qty": "🔢 Please enter the quantity you want to buy (e.g., 4, 15):",
        "invalid_qty_zero": "❌ Please enter a valid quantity greater than 0:",
        "invalid_qty_num": "❌ Invalid number! Please enter a valid integer (e.g., 2, 5):",
        "product_not_found": "❌ Product not found.",
        "deliver_zip_caption": "✅ Purchase Successful!\n\n{flag} Country: {name}\n📦 File: {file}\n🔐 2FA & ZIP Password: {tfa}\n💵 Paid: ${price:.2f}\n\nRemaining Balance: ${balance:.2f}",
        "deliver_acc_text": "✅ Purchase Successful!\n\n{flag} Country: {name}\n📱 Telegram Number: {num}\n🔐 2FA Code: {tfa}\n💵 Paid: ${price:.2f}\n\nRemaining Balance: ${balance:.2f}",
        "deliver_err": "❌ Error delivering item: {err}",
        "cancel_op": "❌ Current operation cancelled.",
        "dep_accepted_user": "✅ Your deposit has been accepted successfully!\n\n💰 ${amount:.2f} has been credited to your account.",
        "dep_rejected_user": "❌ Sorry, your deposit request has been rejected by admin.\nOrder ID: {order_id}",
        "order_box": (
            "[ ORDER CREATED ]  {currency}\n"
            "──────────────────────\n"
            "  Send     ·  <code>{send_num}</code> USDT\n"
            "  Credit   ·  {credit}\n"
            "  Order    ·  <code>{order_id}</code>\n"
            "  Network  ·  {network}\n"
            "  Address  ·  <code>{address}</code>\n"
            "  Expires  ·  {expires}\n"
            "──────────────────────\n"
            "Send exactly {send_val}, including all decimals. This amount was converted from ${amount:.2f} at the Binance price when the order was created and ends in a unique identifier; ${amount:.2f} is credited when it arrives.\n"
            "Send native assets/tokens on the {network} network only.\n"
            "Your balance will be credited by admin once verified."
        ),
    },
    "zh": {
        "welcome": (
            "✅本店业务\n\n"
            "飞机号、协议号、直登号（tdata）批发/零售！一件也是批发价 ❗️ 开通飞机会员\n"
            "月卡会员、季卡会员、半年卡会员、年卡会员\n\n"
            "❗️ 本店未使用的产品，请先少量购买测试，以避免不必要的纠纷！感谢您的配合！\n\n"
            "❗️ 免责声明：本店所有产品仅用于娱乐测试，不得用于违法活动！请遵守当地法律法规！\n\n"
            "✅近期风控较严，特别温馨提示\n\n"
            "‼️批次提货完成后，请按比例核对账号状态\n"
            "‼️如账号有任何问题，请在两小时内留言处理，短期不会过期。\n"
            "    使用后不接受售后\n"
            "所有账号，‼️售后时间：购买后一小时内完成首登‼️\n\n"
            "售后标准：包括首登、双向、死号、冻结。关于上号后几秒内掉线的情况，请先少量提货测试，正常后再继续购买‼️\n\n"
            "👤 {user_name}\n{contact_block}"
        ),
        "products": (
            "🛒 请选择产品分类：\n\n"
            "⚠️ 如果您尚未使用过我们的产品，请先购买少量进行测试，以避免不必要的纠纷！感谢您的配合！\n\n"
            "⚠️ 售后规则：首登、首登双向、首登冻结，冻结时间按官方冻结时间为准，出库前冻结包赔。上号使用、上控、改头像、加群、加人、私信均属使用，使用后双向冻结不予补偿。"
        ),
        "region_countries": "📁 {region_name}\n\n请选择国家：",
        "account": "◆ 用户中心 / 账户信息\n────────────────────────\n用户 ID: {user_id}\n用户名: {username}\n余额: ${balance:.2f}\n已购总额: {purchased_total}",
        "deposit": "请选择充值金额 (USDT)：",
        "support": "📞 支持中心\n\n如有任何帮助、问题或协助，请联系：\n{contact_block}",
        "stars": "⭐ 星星与会员\n\n如需购买 Telegram Stars 或会员，请联系：\n{contact_block}",
        "language": "🌐 语言设置\n\n请点击下方按钮切换语言：",
        "admin": "🛠️ 欢迎来到管理面板\n\n在下方选择一个选项：",
        "menu_products": "🛍️ 产品",
        "menu_account": "👤 账户",
        "menu_lang": "🌐 语言",
        "menu_balance": "💰 余额",
        "menu_support": "💬 客服",
        "menu_stars": "⭐ 星星与会员",
        "menu_admin": "🛠️ 管理面板",
        "select_qty": "🔢 选择数量：\n\n请选择您要购买的数量：",
        "select_country": "🌍 选择国家及电话区号：",
        "back": "< 返回",
        "main_menu": "< 主菜单",
        "other_amt": "其他金额",
        "other_qty": "其他数量",
        "cancel": "< 取消",
        "stock": "库存",
        "price": "价格",
        "purchase_success": "✅ 购买成功！",
        "insufficient_stock": "❌ 库存不足！可用库存：{stock} 件。",
        "insufficient_balance": "❌ 余额不足！\n需要：${required:.2f}\n当前余额：${balance:.2f}\n请先进行充值。",
        "balance_text": "剩余余额：",
        "deposit_select_amt": "请输入自定义充值金额 (USDT，最低 ${min_limit:.2f})：",
        "min_network": "❌ 该网络最低充值金额为 ${min_limit:.2f}！",
        "min_deposit_err": "❌ 最低充值金额为 ${min_limit:.2f}，请重新输入：",
        "invalid_amount": "❌ 金额无效，请输入有效的数字（例如：2 或 10）：",
        "selected_amount_pay": "💰 已选金额：${amount:.2f}\n\n请选择您的首选付款方式：",
        "pay_trc20": "💵 USDT (TRC20) (最低 ${min_limit:.2f})",
        "pay_bep20": "💵 USDT (BEP20) (最低 ${min_limit:.2f})",
        "send_txid_btn": "📤 发送订单号 / 交易单号 (TxID)",
        "txid_prompt": "📤 请发送您的付款交易单号 (TxID) 或付款截图凭证：\n\n订单号：{order_id}",
        "proof_sent": "📤 您的付款凭证 / 订单号已成功发送给管理员，请等待验证。",
        "txid_used": "❌ 此订单号 / TxID 已被使用！每个单号只能用于充值一次。",
        "country_detail": "{flag} 国家：{name} ({code})\n\n💰 单价：${price:.2f}\n📦 可用库存：{stock} 件\n\n请点击下方按钮选择购买数量：",
        "select_qty_btn": "🛒 选择数量",
        "qty_header": "🔢 选择 {flag} {name} 的购买数量：\n\n请选择您要购买的数量：",
        "enter_custom_qty": "🔢 请输入您要购买的数量（例如：4、15）：",
        "invalid_qty_zero": "❌ 请输入大于 0 的有效数量：",
        "invalid_qty_num": "❌ 数字无效！请输入有效的整数（例如：2、5）：",
        "product_not_found": "❌ 未找到该产品。",
        "deliver_zip_caption": "✅ 购买成功！\n\n{flag} 国家：{name}\n📦 文件：{file}\n🔐 二次验证及压缩包密码：{tfa}\n💵 实付金额：${price:.2f}\n\n剩余余额：${balance:.2f}",
        "deliver_acc_text": "✅ 购买成功！\n\n{flag} 国家：{name}\n📱 电报号码：{num}\n🔐 二次验证码：{tfa}\n💵 实付金额：${price:.2f}\n\n剩余余额：${balance:.2f}",
        "deliver_err": "❌ 发货时出错：{err}",
        "cancel_op": "❌ 当前操作已取消。",
        "dep_accepted_user": "✅ 您的充值申请已审核通过！\n\n💰 ${amount:.2f} 已成功入账到您的账户。",
        "dep_rejected_user": "❌ 抱歉，您的充值申请已被管理员拒绝。\n订单号：{order_id}",
        "order_box": (
            "[ 订单已创建 ]  {currency}\n"
            "──────────────────────\n"
            "  转账金额  ·  <code>{send_num}</code> USDT\n"
            "  到账金额  ·  {credit}\n"
            "  订单编号  ·  <code>{order_id}</code>\n"
            "  转账网络  ·  {network}\n"
            "  收款地址  ·  <code>{address}</code>\n"
            "  创建时间  ·  {expires}\n"
            "──────────────────────\n"
            "请准确转账 {send_val}（包含所有小数位）。该金额按创建订单时的币安汇率由 ${amount:.2f} 换算并带有唯一识别尾数；到账后将自动为您充值 ${amount:.2f}。\n"
            "请仅通过 {network} 网络转账原生资产/代币。\n"
            "管理员验证通过后将立即为您增加账户余额。"
        ),
    },
}


def get_lang(user_id):
    return user_languages.get(user_id, "en")


def get_main_menu_keyboard(user_id):
    lang_code = get_lang(user_id)
    t = LANG[lang_code]
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=3)
    markup.add(
        types.KeyboardButton(t["menu_products"]),
        types.KeyboardButton(t["menu_account"]),
        types.KeyboardButton(t["menu_lang"]),
    )
    markup.add(
        types.KeyboardButton(t["menu_balance"]),
        types.KeyboardButton(t["menu_support"]),
        types.KeyboardButton(t["menu_stars"]),
    )
    if is_admin(user_id):
        markup.add(types.KeyboardButton(t["menu_admin"]))
    return markup


def get_products_regions_keyboard(user_id):
    lang_code = get_lang(user_id)
    t = LANG[lang_code]
    markup = types.InlineKeyboardMarkup(row_width=1)
    regions = get_regions_dict(create_if_missing=False)

    for r_key, r_data in regions.items():
        if not isinstance(r_data, dict):
            continue
        label = get_region_display_text(r_key, r_data, lang_code)
        total_stock, price_label = get_region_stock_and_price(r_data)

        if SHOW_REGION_STOCK and SHOW_REGION_PRICE:
            btn_text = f"{label} [{total_stock}] | {price_label}"
        elif SHOW_REGION_STOCK:
            btn_text = f"{label} [{total_stock}]"
        elif SHOW_REGION_PRICE:
            btn_text = f"{label} | {price_label}"
        else:
            btn_text = label

        markup.add(types.InlineKeyboardButton(btn_text, callback_data=f"select_region_{r_key}"))

    markup.add(types.InlineKeyboardButton(t["main_menu"], callback_data="go_main_menu"))
    return markup


def get_region_countries_keyboard(region_key, user_id):
    lang_code = get_lang(user_id)
    t = LANG[lang_code]
    markup = types.InlineKeyboardMarkup(row_width=1)
    items = get_region_items(region_key, create_if_missing=False)

    for country, data in items.items():
        if not isinstance(data, dict):
            continue
        c_code = data.get("code", "")
        raw_name = data.get("names", {}).get(lang_code, country) if isinstance(data.get("names"), dict) else country
        clean_name = format_country_display_name(country, raw_name, lang_code)
        flag = get_country_flag(country, c_code)

        zip_stock_count = sum(
            len(zf.get("extracted_files", []))
            for zf in data.get("zip_files", [])
            if isinstance(zf, dict)
        )
        acc_count = len(data.get("accounts", [])) if isinstance(data.get("accounts"), list) else 0
        total_stock = acc_count + zip_stock_count

        try:
            price_val = float(data.get("price", 0.0))
        except (TypeError, ValueError):
            price_val = 0.0

        code_part = f" ({c_code})" if c_code else ""
        if SHOW_COUNTRY_PRICE:
            btn_text = f"{flag} {clean_name}{code_part} [{total_stock}] | ${price_val:.2f}"
        else:
            btn_text = f"{flag} {clean_name}{code_part} [{total_stock}]"

        markup.add(types.InlineKeyboardButton(btn_text, callback_data=f"select_country_{region_key}__{country}"))

    markup.add(types.InlineKeyboardButton(t["back"], callback_data="back_to_products_menu"))
    markup.add(types.InlineKeyboardButton(t["main_menu"], callback_data="go_main_menu"))
    return markup


def get_select_amount_keyboard(user_id):
    t = LANG[get_lang(user_id)]
    markup = types.InlineKeyboardMarkup(row_width=3)
    min_any = get_min_deposit_any()
    presets = [amt for amt in [2, 5, 10, 20, 50, 100] if amt >= min_any]
    if not presets:
        presets = [min_any]
    buttons = [types.InlineKeyboardButton(f"{amt:g} USDT", callback_data=f"amt_{amt:g}") for amt in presets]
    markup.add(*buttons)
    markup.add(
        types.InlineKeyboardButton(t["other_amt"], callback_data="amt_other"),
        types.InlineKeyboardButton(t["cancel"], callback_data="dep_cancel"),
    )
    return markup


def get_payment_methods_keyboard(user_id):
    t = LANG[get_lang(user_id)]
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton(t["pay_trc20"].format(min_limit=MIN_DEPOSIT_TRC20), callback_data="order_usdt_trc20"),
        types.InlineKeyboardButton(t["pay_bep20"].format(min_limit=MIN_DEPOSIT_BEP20), callback_data="order_usdt_bep20"),
        types.InlineKeyboardButton(t["cancel"], callback_data="dep_cancel"),
    )
    return markup


def get_order_created_keyboard(net_code, order_id, user_id):
    t = LANG[get_lang(user_id)]
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(types.InlineKeyboardButton(t["send_txid_btn"], callback_data=f"send_order_id_{order_id}"))
    markup.add(types.InlineKeyboardButton(t["back"], callback_data="dep_confirm"))
    markup.add(types.InlineKeyboardButton(t["main_menu"], callback_data="go_main_menu"))
    return markup


def get_quantity_keyboard(region_key, item_key, user_id):
    t = LANG[get_lang(user_id)]
    markup = types.InlineKeyboardMarkup(row_width=3)
    token = f"{region_key}__{item_key}"
    markup.add(
        types.InlineKeyboardButton("1", callback_data=f"qty_{token}_1"),
        types.InlineKeyboardButton("2", callback_data=f"qty_{token}_2"),
        types.InlineKeyboardButton("3", callback_data=f"qty_{token}_3"),
        types.InlineKeyboardButton("5", callback_data=f"qty_{token}_5"),
        types.InlineKeyboardButton("10", callback_data=f"qty_{token}_10"),
        types.InlineKeyboardButton(t["other_qty"], callback_data=f"qty_other_{token}"),
        types.InlineKeyboardButton(t["back"], callback_data=f"select_region_{region_key}"),
    )
    return markup


def get_account_keyboard(user_id):
    lang_code = get_lang(user_id)
    markup = types.InlineKeyboardMarkup(row_width=2)
    recharge_txt = "💳 充值" if lang_code == "zh" else "💳 Recharge"
    bills_txt = "🧾 我的账单" if lang_code == "zh" else "🧾 My Bills"
    main_txt = LANG[lang_code]["main_menu"]
    markup.add(
        types.InlineKeyboardButton(recharge_txt, callback_data="btn_deposit_open"),
        types.InlineKeyboardButton(bills_txt, callback_data="user_my_bills"),
    )
    markup.add(types.InlineKeyboardButton(main_txt, callback_data="go_main_menu"))
    return markup


def get_language_keyboard(user_id):
    t = LANG[get_lang(user_id)]
    current_lang = get_lang(user_id)
    btn_text = "🇨🇳 切换到中文" if current_lang == "en" else "🇬🇧 切换为英文 (Switch to English)"
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(types.InlineKeyboardButton(btn_text, callback_data="lang_toggle"))
    markup.add(types.InlineKeyboardButton(t["main_menu"], callback_data="go_main_menu"))
    return markup


def get_admin_panel_keyboard(user_id):
    t = LANG[get_lang(user_id)]
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("📢 Broadcast Message", callback_data="admin_broadcast_start"),
        types.InlineKeyboardButton("👥 Management (Users & Balance)", callback_data="admin_management"),
        types.InlineKeyboardButton("📁 Address", callback_data="admin_address_folder"),
        types.InlineKeyboardButton("📁 Region", callback_data="admin_region_folder"),
        types.InlineKeyboardButton("📁 Country", callback_data="admin_country_folder"),
        types.InlineKeyboardButton("🗂️ Add Zip File Stock", callback_data="admin_add_zip_region_menu"),
        types.InlineKeyboardButton("📞 Change Support Username", callback_data="admin_change_support"),
        types.InlineKeyboardButton(t["main_menu"], callback_data="go_main_menu"),
    )
    return markup


def get_admin_region_folder_keyboard(user_id):
    t = LANG[get_lang(user_id)]
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("➕ Add New Region [Exact Text]", callback_data="admin_add_region"),
        types.InlineKeyboardButton("✏️ Edit / Delete Region", callback_data="admin_edit_regions_menu"),
        types.InlineKeyboardButton("🔄 Auto-Sort Countries by Region", callback_data="admin_resync_regions"),
        types.InlineKeyboardButton(t["back"], callback_data="admin_back"),
    )
    return markup


def get_admin_country_folder_keyboard(user_id):
    t = LANG[get_lang(user_id)]
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("➕ Add New Country (Auto Region)", callback_data="admin_add_country_region_menu"),
        types.InlineKeyboardButton("✏️ Edit / Delete Countries", callback_data="admin_edit_countries_region_menu"),
        types.InlineKeyboardButton(t["back"], callback_data="admin_back"),
    )
    return markup


def get_admin_address_folder_keyboard():
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("🏦 Change TRC20 Address", callback_data="admin_change_trc20"),
        types.InlineKeyboardButton("🏦 Change BEP20 Address", callback_data="admin_change_bep20"),
        types.InlineKeyboardButton("💵 Change TRC20 Min USDT", callback_data="admin_change_trc20_min"),
        types.InlineKeyboardButton("💵 Change BEP20 Min USDT", callback_data="admin_change_bep20_min"),
        types.InlineKeyboardButton("🛠️ Back to Admin Panel", callback_data="admin_back"),
    )
    return markup


def get_admin_address_folder_text():
    return (
        "📁 Address Settings\n"
        "──────────────────────\n"
        f"• TRC20 Address: <code>{USDT_TRC20_ADDRESS}</code>\n"
        f"• TRC20 Min USDT: <b>${MIN_DEPOSIT_TRC20:.2f}</b>\n\n"
        f"• BEP20 Address: <code>{USDT_BEP20_ADDRESS}</code>\n"
        f"• BEP20 Min USDT: <b>${MIN_DEPOSIT_BEP20:.2f}</b>\n"
        "──────────────────────\n"
        "Select an option below:"
    )


def get_management_keyboard(user_id):
    markup = types.InlineKeyboardMarkup(row_width=1)
    total_users = len(all_users)
    markup.add(types.InlineKeyboardButton(f"👥 All Users List ({total_users})", callback_data="mgmt_users_0"))
    markup.add(types.InlineKeyboardButton("🔍 Search User by ID", callback_data="mgmt_search_user"))
    markup.add(types.InlineKeyboardButton("💰 Top Balance Users", callback_data="mgmt_top_balance"))
    markup.add(types.InlineKeyboardButton("🛠️ Back to Admin Panel", callback_data="admin_back"))
    return markup


def get_users_list_keyboard(page=0, per_page=10):
    markup = types.InlineKeyboardMarkup(row_width=1)
    users_sorted = sorted(list(all_users), reverse=True)
    total = len(users_sorted)
    total_pages = (total + per_page - 1) // per_page if total > 0 else 1
    page = max(0, min(page, total_pages - 1))
    start = page * per_page
    end = start + per_page
    for uid in users_sorted[start:end]:
        bal = user_balances.get(int(uid), 0.0)
        crown = " 👑" if is_admin(uid) else ""
        markup.add(types.InlineKeyboardButton(f"👤 {uid}{crown} | 💰 ${bal:.2f}", callback_data=f"mgmt_user_{uid}"))
    nav = []
    if page > 0:
        nav.append(types.InlineKeyboardButton("⬅️ Prev", callback_data=f"mgmt_users_{page - 1}"))
    if page < total_pages - 1:
        nav.append(types.InlineKeyboardButton("Next ➡️", callback_data=f"mgmt_users_{page + 1}"))
    if nav:
        markup.add(*nav)
    markup.add(types.InlineKeyboardButton(f"📄 Page {page + 1}/{total_pages} | Total: {total}", callback_data="noop"))
    markup.add(types.InlineKeyboardButton("🔙 Back to Management", callback_data="admin_management"))
    return markup, total_pages, total


def get_user_detail_keyboard(target_uid):
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("➕ Add Balance", callback_data=f"mgmt_bal_add_{target_uid}"),
        types.InlineKeyboardButton("➖ Subtract Balance", callback_data=f"mgmt_bal_sub_{target_uid}"),
        types.InlineKeyboardButton("✏️ Set Balance", callback_data=f"mgmt_bal_set_{target_uid}"),
        types.InlineKeyboardButton("🔄 Reset to $0", callback_data=f"mgmt_bal_reset_{target_uid}"),
    )
    markup.add(
        types.InlineKeyboardButton("📦 Purchase History", callback_data=f"mgmt_hist_pur_{target_uid}"),
        types.InlineKeyboardButton("💰 Deposit History", callback_data=f"mgmt_hist_dep_{target_uid}"),
    )
    markup.add(types.InlineKeyboardButton("🔙 Back to Users List", callback_data="mgmt_users_0"))
    markup.add(types.InlineKeyboardButton("🛠️ Back to Admin Panel", callback_data="admin_back"))
    return markup


def get_user_detail_text(target_uid):
    bal = user_balances.get(int(target_uid), 0.0)
    pur = user_purchases.get(int(target_uid), [])
    dep = user_deposits.get(int(target_uid), [])
    lang = user_languages.get(int(target_uid), "en")
    is_adm = "Yes 👑" if is_admin(target_uid) else "No"
    return (
        f"👤 User Management\n"
        f"──────────────────────\n"
        f"🆔 User ID: {target_uid}\n"
        f"💰 Balance: ${bal:.2f}\n"
        f"🌐 Language: {lang}\n"
        f"👑 Admin: {is_adm}\n"
        f"📦 Total Purchases: {len(pur)}\n"
        f"💰 Total Deposits: {len(dep)}\n"
        f"──────────────────────\n"
        f"Select an option to edit balance:"
    )


@bot.message_handler(commands=["start"])
def send_welcome(message):
    user_id = message.from_user.id
    user_states.pop(user_id, None)
    ensure_user_registered(user_id)
    lang_code = get_lang(user_id)
    default_user = "用户" if lang_code == "zh" else "User"
    user_name = message.from_user.first_name or default_user
    contact_block = format_support_channel_block(lang_code)
    welcome_text = LANG[lang_code]["welcome"].format(user_name=user_name, contact_block=contact_block)
    bot.send_message(message.chat.id, welcome_text, reply_markup=get_main_menu_keyboard(user_id))


@bot.message_handler(commands=["admin"])
def admin_command(message):
    user_id = message.from_user.id
    if not is_admin(user_id):
        msg = "❌ 您无权访问管理面板。" if get_lang(user_id) == "zh" else "❌ You are not authorized to use the admin panel."
        bot.send_message(message.chat.id, msg)
        return
    user_states[user_id] = "waiting_for_admin_password"
    bot.send_message(message.chat.id, "🔐 Please enter the Admin Panel password:")


@bot.message_handler(commands=["cancel"])
def cancel_operation(message):
    user_id = message.from_user.id
    user_states.pop(user_id, None)
    t = LANG[get_lang(user_id)]
    bot.send_message(message.chat.id, t["cancel_op"], reply_markup=get_main_menu_keyboard(user_id))


@bot.message_handler(content_types=["document"])
def handle_document_uploads(message):
    user_id = message.from_user.id
    state = user_states.get(user_id, "")
    if state == "waiting_for_zip_file" and is_admin(user_id):
        target = temp_admin_data.get(user_id)
        if isinstance(target, dict):
            region_key = target.get("region")
            country_name = target.get("country")
            items = get_region_items(region_key, create_if_missing=False)
            if country_name in items:
                file_info = bot.get_file(message.document.file_id)
                downloaded_file = bot.download_file(file_info.file_path)
                temp_admin_data[f"zip_bytes_{user_id}"] = downloaded_file
                user_states[user_id] = "waiting_for_zip_2fa"
                bot.send_message(
                    message.chat.id,
                    f"✅ ZIP File uploaded successfully for {country_name}!\n\n"
                    f"🔐 Now, please send the Password / 2FA Code for this ZIP file:",
                )
                return
        bot.send_message(message.chat.id, "❌ Invalid region/country selected.")
        user_states.pop(user_id, None)
        return
    handle_all_messages(message)


@bot.message_handler(content_types=["text", "photo", "video", "audio"])
def handle_all_messages(message):
    global SUPPORT_USERNAMES, CHANNEL_USERNAME, USDT_TRC20_ADDRESS, USDT_BEP20_ADDRESS, MIN_DEPOSIT_TRC20, MIN_DEPOSIT_BEP20
    user_id = message.from_user.id
    ensure_user_registered(user_id)

    lang_code = get_lang(user_id)
    t = LANG[lang_code]
    text = message.text if message.text else ""

    # 1. Check Main Menu Buttons FIRST
    is_products = text in [LANG["en"]["menu_products"], LANG["zh"]["menu_products"]]
    is_account = text in [LANG["en"]["menu_account"], LANG["zh"]["menu_account"]]
    is_lang = text in [LANG["en"]["menu_lang"], LANG["zh"]["menu_lang"]]
    is_balance = text in [LANG["en"]["menu_balance"], LANG["zh"]["menu_balance"]]
    is_support = text in [LANG["en"]["menu_support"], LANG["zh"]["menu_support"]]
    is_stars = text in [LANG["en"]["menu_stars"], LANG["zh"]["menu_stars"]]
    is_admin_menu = text in [LANG["en"]["menu_admin"], LANG["zh"]["menu_admin"]]

    if any([is_products, is_account, is_lang, is_balance, is_support, is_stars, is_admin_menu]):
        user_states.pop(user_id, None)

        if is_lang:
            current_lang = user_languages.get(user_id, "en")
            user_languages[user_id] = "zh" if current_lang == "en" else "en"
            new_lang_name = "中文" if user_languages[user_id] == "zh" else "English"
            save_user_data(user_id)
            new_lang_code = get_lang(user_id)
            success_msg = f"🌐 Language successfully switched to: {new_lang_name}" if new_lang_code == "en" else f"🌐 语言已成功切换为：{new_lang_name}"
            bot.send_message(message.chat.id, success_msg, reply_markup=get_main_menu_keyboard(user_id))
            return
        if is_admin_menu:
            if not is_admin(user_id):
                bot.send_message(message.chat.id, "❌ 无权访问。" if lang_code == "zh" else "❌ Unauthorized.")
                return
            user_states[user_id] = "waiting_for_admin_password"
            bot.send_message(message.chat.id, "🔐 Please enter the Admin Panel password:")
            return
        if is_products:
            bot.send_message(message.chat.id, t["products"], reply_markup=get_products_regions_keyboard(user_id))
            return
        if is_balance:
            user_states[user_id] = "waiting_for_deposit"
            bot.send_message(message.chat.id, t["deposit"], reply_markup=get_select_amount_keyboard(user_id))
            return
        if is_account:
            account_text = get_account_text(message.from_user, user_id, lang_code)
            bot.send_message(message.chat.id, account_text, reply_markup=get_account_keyboard(user_id))
            return
        if is_support:
            bot.send_message(message.chat.id, t["support"].format(contact_block=format_support_channel_block(lang_code)))
            return
        if is_stars:
            bot.send_message(message.chat.id, t["stars"].format(contact_block=format_support_channel_block(lang_code)))
            return

    # 2. Admin-only states
    state = user_states.get(user_id, "")

    if state == "waiting_for_admin_password" and is_admin(user_id):
        if text.strip() == ADMIN_PASSWORD:
            user_states.pop(user_id, None)
            bot.send_message(message.chat.id, "🛠️ Welcome to Admin Panel\n\nChoose an option below:", reply_markup=get_admin_panel_keyboard(user_id))
        else:
            bot.send_message(message.chat.id, "❌ Incorrect password! Please enter the Admin Panel password again (or send /cancel):")
        return

    if state == "waiting_for_new_trc20" and is_admin(user_id):
        new_addr = text.strip()
        if not new_addr or len(new_addr) < 20:
            bot.send_message(message.chat.id, "❌ Invalid TRC20 address! Please send a valid address (or /cancel):")
            return
        USDT_TRC20_ADDRESS = new_addr
        saved = save_payment_settings()
        user_states.pop(user_id, None)
        status = "saved to Firebase." if saved else "updated in memory (Firebase save failed)."
        bot.send_message(
            message.chat.id,
            f"✅ TRC20 address updated ({status})\n<code>{USDT_TRC20_ADDRESS}</code>",
            parse_mode="HTML",
            reply_markup=get_admin_address_folder_keyboard(),
        )
        return

    if state == "waiting_for_new_bep20" and is_admin(user_id):
        new_addr = text.strip()
        if not new_addr or len(new_addr) < 20:
            bot.send_message(message.chat.id, "❌ Invalid BEP20 address! Please send a valid address (or /cancel):")
            return
        USDT_BEP20_ADDRESS = new_addr
        saved = save_payment_settings()
        user_states.pop(user_id, None)
        status = "saved to Firebase." if saved else "updated in memory (Firebase save failed)."
        bot.send_message(
            message.chat.id,
            f"✅ BEP20 address updated ({status})\n<code>{USDT_BEP20_ADDRESS}</code>",
            parse_mode="HTML",
            reply_markup=get_admin_address_folder_keyboard(),
        )
        return

    if state == "waiting_for_new_trc20_min" and is_admin(user_id):
        try:
            new_min = float(text.strip())
            if new_min <= 0:
                raise ValueError()
        except ValueError:
            bot.send_message(message.chat.id, "❌ Invalid amount! Enter a positive number (e.g., 2 or 5.5):")
            return
        MIN_DEPOSIT_TRC20 = round(new_min, 2)
        saved = save_payment_settings()
        user_states.pop(user_id, None)
        status = "saved to Firebase." if saved else "updated in memory (Firebase save failed)."
        bot.send_message(
            message.chat.id,
            f"✅ TRC20 minimum deposit updated to <b>${MIN_DEPOSIT_TRC20:.2f} USDT</b> ({status})",
            parse_mode="HTML",
            reply_markup=get_admin_address_folder_keyboard(),
        )
        return

    if state == "waiting_for_new_bep20_min" and is_admin(user_id):
        try:
            new_min = float(text.strip())
            if new_min <= 0:
                raise ValueError()
        except ValueError:
            bot.send_message(message.chat.id, "❌ Invalid amount! Enter a positive number (e.g., 2 or 5.5):")
            return
        MIN_DEPOSIT_BEP20 = round(new_min, 2)
        saved = save_payment_settings()
        user_states.pop(user_id, None)
        status = "saved to Firebase." if saved else "updated in memory (Firebase save failed)."
        bot.send_message(
            message.chat.id,
            f"✅ BEP20 minimum deposit updated to <b>${MIN_DEPOSIT_BEP20:.2f} USDT</b> ({status})",
            parse_mode="HTML",
            reply_markup=get_admin_address_folder_keyboard(),
        )
        return

    if state == "waiting_for_new_support_username" and is_admin(user_id):
        raw_items = [x.strip() for x in text.replace(",", " ").split() if x.strip()]
        if not raw_items:
            bot.send_message(message.chat.id, "❌ Please enter at least one valid username:")
            return
        SUPPORT_USERNAMES = [u if u.startswith("@") else f"@{u}" for u in raw_items]
        save_support()
        user_states.pop(user_id, None)
        bot.send_message(
            message.chat.id,
            f"✅ Support usernames updated:\n{format_support_channel_block('en')}",
            reply_markup=get_admin_panel_keyboard(user_id),
        )
        return

    if state == "waiting_for_mgmt_search" and is_admin(user_id):
        user_states.pop(user_id, None)
        try:
            target = int(text.strip())
        except Exception:
            bot.send_message(message.chat.id, "❌ Invalid User ID! Please enter numbers only (e.g., 123456789):", reply_markup=get_admin_panel_keyboard(user_id))
            return
        ensure_user_registered(target)
        bot.send_message(message.chat.id, get_user_detail_text(target), reply_markup=get_user_detail_keyboard(target))
        return

    if state.startswith("waiting_for_mgmt_bal_") and is_admin(user_id):
        parts = state.replace("waiting_for_mgmt_bal_", "").split("_")
        action = parts[0]
        target_uid = int(parts[1])
        try:
            amount = float(text.strip())
            if amount < 0:
                raise ValueError()
        except Exception:
            bot.send_message(message.chat.id, "❌ Invalid amount! Please enter a positive number (e.g., 10 or 5.50):")
            return
        with state_lock:
            old_bal = user_balances.get(target_uid, 0.0)
            if action == "add":
                new_bal = old_bal + amount
                msg_action = f"➕ Added ${amount:.2f}"
            elif action == "sub":
                new_bal = max(0.0, old_bal - amount)
                msg_action = f"➖ Subtracted ${amount:.2f}"
            elif action == "set":
                new_bal = amount
                msg_action = f"✏️ Set to ${amount:.2f}"
            else:
                new_bal = old_bal
                msg_action = ""
            user_balances[target_uid] = round(new_bal, 2)
            save_user_data(target_uid)
        user_states.pop(user_id, None)
        bot.send_message(
            message.chat.id,
            f"✅ Balance Updated!\n\n👤 User ID: {target_uid}\n{msg_action}\n💰 Old Balance: ${old_bal:.2f}\n💰 New Balance: ${new_bal:.2f}",
            reply_markup=get_user_detail_keyboard(target_uid),
        )
        try:
            target_lang = get_lang(target_uid)
            notify_txt = f"💰 管理员已更新您的账户余额！\n\n当前余额：${new_bal:.2f}" if target_lang == "zh" else f"💰 Your balance has been updated by Admin!\n\nNew Balance: ${new_bal:.2f}"
            bot.send_message(target_uid, notify_txt)
        except Exception:
            pass
        return

    # Add new Region with EXACT raw text
    if state == "waiting_for_new_region" and is_admin(user_id):
        raw_title = text.strip() if text else ""
        if not raw_title:
            bot.send_message(message.chat.id, "❌ Please enter the exact button text for the region:")
            return
        with state_lock:
            regions = get_regions_dict(create_if_missing=True)
            r_key = f"reg_{int(time.time())}_{uuid.uuid4().hex[:6]}"
            regions[r_key] = {
                "title": raw_title,
                "label_en": raw_title,
                "label_zh": raw_title,
                "subtitle": "",
                "items": {},
            }
            save_inventory()
        user_states.pop(user_id, None)
        bot.send_message(message.chat.id, f"✅ Region added with exact text:\n{raw_title}", reply_markup=get_admin_region_folder_keyboard(user_id))
        return

    # Rename Region with EXACT raw text
    if state.startswith("waiting_for_rename_region_") and is_admin(user_id):
        r_key = state.replace("waiting_for_rename_region_", "")
        raw_title = text.strip() if text else ""
        if not raw_title:
            bot.send_message(message.chat.id, "❌ Please enter the exact new text:")
            return
        with state_lock:
            regions = get_regions_dict(create_if_missing=True)
            if r_key in regions and isinstance(regions[r_key], dict):
                regions[r_key]["title"] = raw_title
                regions[r_key]["label_en"] = raw_title
                regions[r_key]["label_zh"] = raw_title
                save_inventory()
                msg = f"✅ Updated exact text to:\n{raw_title}"
            else:
                msg = "❌ Region not found."
        user_states.pop(user_id, None)
        bot.send_message(message.chat.id, msg, reply_markup=get_admin_region_folder_keyboard(user_id))
        return

    # Add new Country with auto-region detection
    if state == "waiting_for_new_country" and is_admin(user_id):
        region_key = temp_admin_data.get(f"add_country_region_{user_id}", "reg_asia")
        if not text:
            bot.send_message(message.chat.id, "❌ Please enter a country name:")
            return
        c_name = strip_leading_flag(text.strip()).capitalize()
        existing_region, _ = find_country_in_regions(c_name)
        if existing_region:
            bot.send_message(message.chat.id, f"⚠️ Country {c_name} already exists in {existing_region}.")
            user_states.pop(user_id, None)
            return
        temp_admin_data[user_id] = {"region": region_key, "country": c_name}
        user_states[user_id] = "waiting_for_country_code"
        detected_reg = detect_region_for_country(c_name, "", fallback_region=region_key)
        bot.send_message(
            message.chat.id,
            f"📱 Now enter country phone code for {c_name} (e.g., +880):\n"
            f"📁 Auto-detected region: <code>{detected_reg}</code>",
            parse_mode="HTML",
        )
        return

    if state == "waiting_for_country_code" and is_admin(user_id):
        c_code = text.strip()
        info = temp_admin_data.get(user_id)
        if isinstance(info, dict) and c_code:
            fallback_region = info.get("region", "reg_asia")
            c_name = info["country"]
            target_region = detect_region_for_country(c_name, c_code, fallback_region=fallback_region)
            with state_lock:
                items = get_region_items(target_region, create_if_missing=True)
                zh_name = format_country_display_name(c_name, c_name, "zh")
                items[c_name] = {
                    "code": c_code,
                    "price": 1.00,
                    "names": {"en": c_name, "zh": zh_name},
                    "accounts": [],
                    "zip_files": [],
                }
                reorganize_inventory_by_region(product_inventory)
                save_inventory()
            flag = get_country_flag(c_name, c_code)
            reg_title = get_region_display_text(target_region, get_regions_dict().get(target_region, {}), "en")
            bot.send_message(
                message.chat.id,
                f"✅ Country {flag} {c_name} ({c_code}) added to:\n📁 {reg_title}",
                reply_markup=get_admin_country_folder_keyboard(user_id),
            )
        user_states.pop(user_id, None)
        return

    if state.startswith("waiting_for_edit_price_") and is_admin(user_id):
        rest = state.replace("waiting_for_edit_price_", "")
        region_key, country_name = rest.split("__", 1)
        try:
            new_price = float(text.strip())
            if new_price < 0:
                raise ValueError()
            with state_lock:
                _, c_obj = find_country_in_regions(country_name, preferred_region=region_key)
                if isinstance(c_obj, dict):
                    c_obj["price"] = new_price
                    save_inventory()
                    msg = f"✅ Price for {country_name} updated to ${new_price:.2f}!"
                else:
                    msg = "❌ Country not found."
            bot.send_message(message.chat.id, msg, reply_markup=get_admin_country_folder_keyboard(user_id))
        except ValueError:
            bot.send_message(message.chat.id, "❌ Invalid price! Please enter a valid number (e.g., 1.50 or 2):")
        user_states.pop(user_id, None)
        return

    if state.startswith("waiting_for_rename_country_") and is_admin(user_id):
        rest = state.replace("waiting_for_rename_country_", "")
        region_key, old_country = rest.split("__", 1)
        new_country = strip_leading_flag(text.strip()).capitalize()
        with state_lock:
            items = get_region_items(region_key, create_if_missing=False)
            if new_country in items and new_country != old_country:
                msg = f"⚠️ Country {new_country} already exists in this region!"
            elif old_country in items:
                country_obj = items.pop(old_country)
                if isinstance(country_obj, dict):
                    names = country_obj.setdefault("names", {})
                    names["en"] = new_country
                    names["zh"] = format_country_display_name(new_country, new_country, "zh")
                    c_code = country_obj.get("code", "")
                else:
                    c_code = ""
                target_region = detect_region_for_country(new_country, c_code, fallback_region=region_key)
                target_items = get_region_items(target_region, create_if_missing=True)
                target_items[new_country] = country_obj
                reorganize_inventory_by_region(product_inventory)
                save_inventory()
                msg = f"✅ Renamed {old_country} → {new_country} (Region: {target_region})!"
            else:
                msg = "❌ Country not found."
        bot.send_message(message.chat.id, msg, reply_markup=get_admin_country_folder_keyboard(user_id))
        user_states.pop(user_id, None)
        return

    if state == "waiting_for_broadcast_message" and is_admin(user_id):
        user_states.pop(user_id, None)
        success_count = 0
        fail_count = 0
        bot.send_message(message.chat.id, "⏳ Broadcasting message to all users, please wait...")
        for uid in list(all_users):
            try:
                bot.copy_message(chat_id=uid, from_chat_id=message.chat.id, message_id=message.message_id)
                success_count += 1
            except Exception:
                fail_count += 1
        bot.send_message(
            message.chat.id,
            f"✅ Broadcast Completed!\n\n👥 Successfully sent: {success_count} users\n❌ Failed (Blocked bot): {fail_count} users",
            reply_markup=get_main_menu_keyboard(user_id),
        )
        return

    if state == "waiting_for_zip_2fa" and is_admin(user_id):
        tfa_code = text.strip()
        target = temp_admin_data.get(user_id)
        raw_zip_bytes = temp_admin_data.get(f"zip_bytes_{user_id}")
        if isinstance(target, dict) and raw_zip_bytes and tfa_code:
            region_key = target.get("region")
            country_name = target.get("country")
            _, c_obj = find_country_in_regions(country_name, preferred_region=region_key)
            if isinstance(c_obj, dict):
                zip_bytes = io.BytesIO(raw_zip_bytes)
                try:
                    with pyzipper.AESZipFile(zip_bytes, "r") as zf:
                        zf.setpassword(tfa_code.encode("utf-8"))
                        file_list = zf.namelist()
                        valid_files = [f for f in file_list if not f.endswith("/")]
                        if not valid_files:
                            bot.send_message(message.chat.id, "❌ The ZIP archive contains no valid files.", reply_markup=get_admin_panel_keyboard(user_id))
                        else:
                            with state_lock:
                                c_obj.setdefault("zip_files", [])
                                zip_b64 = base64.b64encode(raw_zip_bytes).decode("utf-8")
                                c_obj["zip_files"].append({
                                    "zip_b64": zip_b64,
                                    "2fa": tfa_code,
                                    "extracted_files": valid_files,
                                })
                                saved = save_inventory()
                            if saved:
                                bot.send_message(
                                    message.chat.id,
                                    f"✅ Added & saved ZIP stock for {country_name}!\n📁 Files: {len(valid_files)}\n🔐 2FA: {tfa_code}",
                                    reply_markup=get_admin_panel_keyboard(user_id),
                                )
                            else:
                                bot.send_message(message.chat.id, "⚠️ Stock added in memory but failed to save to Firebase!", reply_markup=get_admin_panel_keyboard(user_id))
                except Exception as e:
                    bot.send_message(message.chat.id, f"❌ Password Error!\n{str(e)}", reply_markup=get_admin_panel_keyboard(user_id))
        user_states.pop(user_id, None)
        temp_admin_data.pop(user_id, None)
        temp_admin_data.pop(f"zip_bytes_{user_id}", None)
        return

    # 3. User Input States
    if state.startswith("waiting_for_txid_"):
        order_id = state.replace("waiting_for_txid_", "")
        trx_text_clean = text.strip() if text else ""

        with state_lock:
            if trx_text_clean:
                if trx_text_clean.lower() in used_txids:
                    bot.send_message(message.chat.id, t["txid_used"])
                    return
                used_txids.add(trx_text_clean.lower())
                save_used_txids()

            order_meta = temp_admin_data.get(f"order_meta_{order_id}", {})
            dep_amt = float(order_meta.get("amount", user_amounts.get(user_id, get_min_deposit_any())))
            dep_id = f"dep_{user_id}_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
            dep_data = {
                "user_id": user_id,
                "amount": dep_amt,
                "order_id": order_id,
                "txid": trx_text_clean,
                "method": order_meta.get("method", "USDT"),
            }
            pending_deposits[dep_id] = dep_data
            save_pending_deposit(dep_id, dep_data)

        user_states.pop(user_id, None)

        user_name = message.from_user.first_name or "N/A"
        username = f"@{message.from_user.username}" if message.from_user.username else "N/A"

        admin_markup = types.InlineKeyboardMarkup(row_width=2)
        admin_markup.add(
            types.InlineKeyboardButton("✅ Accept", callback_data=f"dep_accept_{dep_id}"),
            types.InlineKeyboardButton("❌ Reject", callback_data=f"dep_reject_{dep_id}"),
        )

        trx_info = trx_text_clean if trx_text_clean else "Screenshot / Media"
        admin_notification = (
            f"💰 New Deposit Request!\n"
            f"──────────────────────\n"
            f"👤 User: {user_name} ({username})\n"
            f"🆔 User ID: {user_id}\n"
            f"📦 Order ID: {order_id}\n"
            f"💵 Amount: ${dep_amt:.2f}\n"
            f"Trx: {trx_info}\n"
            f"──────────────────────\n"
            f"Click buttons below to Accept or Reject:"
        )
        for adm_id in ADMIN_IDS:
            try:
                bot.copy_message(chat_id=adm_id, from_chat_id=message.chat.id, message_id=message.message_id)
                bot.send_message(adm_id, admin_notification, reply_markup=admin_markup)
            except Exception as e:
                print(f"Failed to send proof to admin {adm_id}: {e}")

        bot.send_message(message.chat.id, t["proof_sent"], reply_markup=get_main_menu_keyboard(user_id))
        return

    if state.startswith("waiting_for_custom_qty_"):
        rest = state.replace("waiting_for_custom_qty_", "")
        region_key, item_key = rest.split("__", 1)
        try:
            qty = int(text.strip())
            if qty <= 0:
                bot.send_message(message.chat.id, t["invalid_qty_zero"])
                return
            user_states.pop(user_id, None)
            process_product_purchase(message.chat.id, user_id, region_key, item_key, qty)
        except ValueError:
            bot.send_message(message.chat.id, t["invalid_qty_num"])
        return

    if state == "waiting_for_custom_amount":
        try:
            custom_amount = float(text.strip())
            min_any = get_min_deposit_any()
            if custom_amount < min_any:
                bot.send_message(message.chat.id, t["min_deposit_err"].format(min_limit=min_any))
                return
            user_amounts[user_id] = custom_amount
            user_states[user_id] = "waiting_for_payment_method"
            payment_text = t["selected_amount_pay"].format(amount=custom_amount)
            bot.send_message(message.chat.id, payment_text, reply_markup=get_payment_methods_keyboard(user_id))
        except ValueError:
            bot.send_message(message.chat.id, t["invalid_amount"])
        return


def process_product_purchase(chat_id, user_id, region_key, item_key, qty):
    global product_inventory
    lang_code = get_lang(user_id)
    t = LANG[lang_code]

    with state_lock:
        found_region, c_data = find_country_in_regions(item_key, preferred_region=region_key)
        if not c_data:
            bot.send_message(chat_id, t["product_not_found"])
            return

        try:
            price_per_unit = float(c_data.get("price", 1.00))
        except (TypeError, ValueError):
            price_per_unit = 1.00
        zip_list = c_data.get("zip_files", [])
        accounts_list = c_data.get("accounts", [])

        zip_total_files = sum(len(zf.get("extracted_files", [])) for zf in zip_list if isinstance(zf, dict))
        total_stock = len(accounts_list) + zip_total_files
        if total_stock < qty:
            bot.send_message(chat_id, t["insufficient_stock"].format(stock=total_stock), reply_markup=get_main_menu_keyboard(user_id))
            return

        total_price = round(price_per_unit * qty, 2)
        user_balance = user_balances.get(user_id, 0.00)
        if user_balance < total_price:
            bot.send_message(
                chat_id,
                t["insufficient_balance"].format(required=total_price, balance=user_balance),
                reply_markup=get_main_menu_keyboard(user_id),
            )
            return

        snapshot_inventory = copy.deepcopy(product_inventory)
        snapshot_balance = user_balances.get(user_id, 0.0)
        snapshot_purchases = copy.deepcopy(user_purchases.get(user_id, []))

        _, target_c_data = find_country_in_regions(item_key, preferred_region=found_region)
        zip_list = target_c_data.get("zip_files", [])
        accounts_list = target_c_data.get("accounts", [])

        flag = get_country_flag(item_key, target_c_data.get("code", ""))
        raw_c_name = target_c_data.get("names", {}).get(lang_code, item_key) if isinstance(target_c_data.get("names"), dict) else item_key
        display_country_name = format_country_display_name(item_key, raw_c_name, lang_code)
        clean_en_name = format_country_display_name(item_key, item_key, "en")
        delivered_count = 0

        for _ in range(qty):
            try:
                while len(zip_list) > 0 and len(zip_list[0].get("extracted_files", [])) == 0:
                    zip_list.pop(0)

                if len(zip_list) > 0:
                    zip_item = zip_list[0]
                    orig_zip_bytes = base64.b64decode(zip_item["zip_b64"]) if "zip_b64" in zip_item else bytes(zip_item["zip_bytes"])
                    tfa_code = zip_item["2fa"]
                    files_in_zip = zip_item["extracted_files"]
                    target_file_name = files_in_zip[0]

                    single_zip_buffer = io.BytesIO()
                    with pyzipper.AESZipFile(single_zip_buffer, "w", compression=pyzipper.ZIP_DEFLATED, encryption=pyzipper.WZ_AES) as new_zip:
                        new_zip.setpassword(tfa_code.encode("utf-8"))
                        with pyzipper.AESZipFile(io.BytesIO(orig_zip_bytes), "r") as orig_zip:
                            orig_zip.setpassword(tfa_code.encode("utf-8"))
                            file_data = orig_zip.read(target_file_name)
                            new_zip.writestr(os.path.basename(target_file_name), file_data)
                    single_zip_buffer.seek(0)

                    files_in_zip.pop(0)
                    if len(files_in_zip) == 0:
                        zip_list.pop(0)

                    user_balances[user_id] = round(user_balances.get(user_id, 0.0) - price_per_unit, 2)
                    purchase_text = f"Bought {found_region}/{clean_en_name} (ZIP) for ${price_per_unit:.2f}"
                    user_purchases.setdefault(user_id, []).append({
                        "text": purchase_text,
                        "qty": 1,
                        "amount": round(float(price_per_unit), 2),
                        "timestamp": time.time(),
                    })
                    delivered_count += 1

                    file_short_name = os.path.basename(target_file_name)
                    caption_txt = t["deliver_zip_caption"].format(
                        flag=flag, name=display_country_name, file=file_short_name,
                        tfa=tfa_code, price=price_per_unit, balance=user_balances[user_id],
                    )
                    bot.send_document(
                        chat_id,
                        document=single_zip_buffer,
                        visible_file_name=f"{display_country_name}_{file_short_name}.zip",
                        caption=caption_txt,
                    )
                elif len(accounts_list) > 0:
                    purchased_item = accounts_list.pop(0)
                    acc_num = purchased_item.get("number", "N/A")
                    acc_2fa = purchased_item.get("2fa", "N/A")

                    user_balances[user_id] = round(user_balances.get(user_id, 0.0) - price_per_unit, 2)
                    purchase_text = f"Bought {found_region}/{clean_en_name}: {acc_num} for ${price_per_unit:.2f}"
                    user_purchases.setdefault(user_id, []).append({
                        "text": purchase_text,
                        "qty": 1,
                        "amount": round(float(price_per_unit), 2),
                        "timestamp": time.time(),
                    })
                    delivered_count += 1

                    success_text = t["deliver_acc_text"].format(
                        flag=flag, name=display_country_name, num=acc_num,
                        tfa=acc_2fa, price=price_per_unit, balance=user_balances[user_id],
                    )
                    bot.send_message(chat_id, success_text)
            except Exception as e:
                print(f"Error in delivering product: {e}")
                product_inventory = snapshot_inventory
                user_balances[user_id] = snapshot_balance
                user_purchases[user_id] = snapshot_purchases
                bot.send_message(chat_id, t["deliver_err"].format(err=str(e)))
                return

        if delivered_count > 0:
            save_user_data(user_id)
            save_inventory()


@bot.callback_query_handler(func=lambda call: True)
def handle_inline_clicks(call):
    user_id = call.from_user.id
    ensure_user_registered(user_id)

    lang_code = get_lang(user_id)
    t = LANG[lang_code]

    # Region & Country folder handlers
    if call.data == "admin_region_folder":
        if not is_admin(user_id):
            return
        bot.answer_callback_query(call.id, "Region Folder")
        try:
            bot.edit_message_text(
                "📁 Region Settings\n\nChoose an option below:",
                call.message.chat.id,
                call.message.message_id,
                reply_markup=get_admin_region_folder_keyboard(user_id),
            )
        except Exception:
            pass
        return

    if call.data == "admin_resync_regions":
        if not is_admin(user_id):
            return
        with state_lock:
            reorganize_inventory_by_region(product_inventory)
            saved = save_inventory()
        bot.answer_callback_query(call.id, "Regions Re-synced!" if saved else "Re-synced (save failed)", show_alert=True)
        try:
            bot.edit_message_text(
                "📁 Region Settings\n\n✅ All countries have been auto-sorted into their regions.",
                call.message.chat.id,
                call.message.message_id,
                reply_markup=get_admin_region_folder_keyboard(user_id),
            )
        except Exception:
            pass
        return

    if call.data == "admin_country_folder":
        if not is_admin(user_id):
            return
        bot.answer_callback_query(call.id, "Country Folder")
        try:
            bot.edit_message_text(
                "📁 Country Settings\n\nChoose an option below:",
                call.message.chat.id,
                call.message.message_id,
                reply_markup=get_admin_country_folder_keyboard(user_id),
            )
        except Exception:
            pass
        return

    # Address folder handlers
    if call.data == "admin_address_folder":
        if not is_admin(user_id):
            return
        bot.answer_callback_query(call.id, "Address Settings")
        try:
            bot.edit_message_text(
                get_admin_address_folder_text(),
                call.message.chat.id,
                call.message.message_id,
                parse_mode="HTML",
                reply_markup=get_admin_address_folder_keyboard(),
            )
        except Exception:
            bot.send_message(
                call.message.chat.id,
                get_admin_address_folder_text(),
                parse_mode="HTML",
                reply_markup=get_admin_address_folder_keyboard(),
            )
        return

    if call.data == "admin_change_trc20":
        if not is_admin(user_id):
            return
        user_states[user_id] = "waiting_for_new_trc20"
        bot.answer_callback_query(call.id, "Change TRC20 Address")
        try:
            bot.edit_message_text(
                f"🏦 Change USDT (TRC20) Address\n\nCurrent: <code>{USDT_TRC20_ADDRESS}</code>\n\nSend the new TRC20 address (or /cancel):",
                call.message.chat.id,
                call.message.message_id,
                parse_mode="HTML",
            )
        except Exception:
            pass
        return

    if call.data == "admin_change_bep20":
        if not is_admin(user_id):
            return
        user_states[user_id] = "waiting_for_new_bep20"
        bot.answer_callback_query(call.id, "Change BEP20 Address")
        try:
            bot.edit_message_text(
                f"🏦 Change USDT (BEP20) Address\n\nCurrent: <code>{USDT_BEP20_ADDRESS}</code>\n\nSend the new BEP20 address (or /cancel):",
                call.message.chat.id,
                call.message.message_id,
                parse_mode="HTML",
            )
        except Exception:
            pass
        return

    if call.data == "admin_change_trc20_min":
        if not is_admin(user_id):
            return
        user_states[user_id] = "waiting_for_new_trc20_min"
        bot.answer_callback_query(call.id, "Change TRC20 Min USDT")
        try:
            bot.edit_message_text(
                f"💵 Change TRC20 Minimum Deposit (USDT)\n\nCurrent: <b>${MIN_DEPOSIT_TRC20:.2f} USDT</b>\n\nSend the new minimum USDT amount for TRC20 (e.g., 2 or 5, or /cancel):",
                call.message.chat.id,
                call.message.message_id,
                parse_mode="HTML",
            )
        except Exception:
            pass
        return

    if call.data == "admin_change_bep20_min":
        if not is_admin(user_id):
            return
        user_states[user_id] = "waiting_for_new_bep20_min"
        bot.answer_callback_query(call.id, "Change BEP20 Min USDT")
        try:
            bot.edit_message_text(
                f"💵 Change BEP20 Minimum Deposit (USDT)\n\nCurrent: <b>${MIN_DEPOSIT_BEP20:.2f} USDT</b>\n\nSend the new minimum USDT amount for BEP20 (e.g., 2 or 5, or /cancel):",
                call.message.chat.id,
                call.message.message_id,
                parse_mode="HTML",
            )
        except Exception:
            pass
        return

    if call.data == "admin_change_support":
        if not is_admin(user_id):
            return
        user_states[user_id] = "waiting_for_new_support_username"
        bot.answer_callback_query(call.id, "Change Support Username")
        try:
            bot.edit_message_text("📞 Change Support Username\n\nPlease send support username(s) (e.g., @yanzu555888 @btc88oo):", call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        return

    if call.data.startswith("dep_accept_") or call.data.startswith("dep_reject_"):
        if not is_admin(user_id):
            bot.answer_callback_query(call.id, "Unauthorized", show_alert=True)
            return

        action = "accept" if call.data.startswith("dep_accept_") else "reject"
        dep_id = call.data[len("dep_accept_"):] if action == "accept" else call.data[len("dep_reject_"):]

        with state_lock:
            if dep_id in pending_deposits:
                dep_info = pending_deposits.pop(dep_id)
                remove_pending_deposit(dep_id)
                target_uid = int(dep_info["user_id"])
                amount = float(dep_info["amount"])
                order_id = dep_info["order_id"]
                target_t = LANG[get_lang(target_uid)]

                if action == "accept":
                    old_bal = user_balances.get(target_uid, 0.0)
                    user_balances[target_uid] = round(old_bal + amount, 2)
                    user_deposits.setdefault(target_uid, []).append({
                        "text": f"Deposited ${amount:.2f} (Order: {order_id})",
                        "timestamp": time.time(),
                    })
                    save_user_data(target_uid)

                    bot.answer_callback_query(call.id, "Deposit Accepted & Credited!", show_alert=True)
                    try:
                        bot.edit_message_text(f"✅ Deposit Accepted!\nOrder ID: {order_id}\nCredited Amount: ${amount:.2f} to User {target_uid}", call.message.chat.id, call.message.message_id)
                    except Exception:
                        pass
                    try:
                        bot.send_message(target_uid, target_t["dep_accepted_user"].format(amount=amount))
                    except Exception:
                        pass
                else:
                    txid_val = dep_info.get("txid", "")
                    if txid_val and txid_val.lower() in used_txids:
                        used_txids.remove(txid_val.lower())
                        save_used_txids()

                    bot.answer_callback_query(call.id, "Deposit Rejected!", show_alert=True)
                    try:
                        bot.edit_message_text(f"❌ Deposit Rejected!\nOrder ID: {order_id} for User {target_uid}", call.message.chat.id, call.message.message_id)
                    except Exception:
                        pass
                    try:
                        bot.send_message(target_uid, target_t["dep_rejected_user"].format(order_id=order_id))
                    except Exception:
                        pass
            else:
                bot.answer_callback_query(call.id, "Request already processed or expired!", show_alert=True)
        return

    if call.data.startswith("send_order_id_"):
        order_id = call.data.replace("send_order_id_", "")
        user_states[user_id] = f"waiting_for_txid_{order_id}"
        bot.answer_callback_query(call.id)
        prompt_text = t["txid_prompt"].format(order_id=order_id)
        try:
            bot.edit_message_text(prompt_text, call.message.chat.id, call.message.message_id)
        except Exception:
            bot.send_message(call.message.chat.id, prompt_text)
        return

    # Management handlers
    if call.data == "admin_management":
        if not is_admin(user_id):
            bot.answer_callback_query(call.id, "Unauthorized", show_alert=True)
            return
        bot.answer_callback_query(call.id, "Management")
        total_users = len(all_users)
        text = f"👥 Management\n──────────────────────\n👥 Total Users: {total_users}\n──────────────────────\nSelect option below:"
        try:
            bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=get_management_keyboard(user_id))
        except Exception:
            bot.send_message(call.message.chat.id, text, reply_markup=get_management_keyboard(user_id))
        return

    if call.data.startswith("mgmt_users_"):
        if not is_admin(user_id):
            return
        page = int(call.data.replace("mgmt_users_", "")) if call.data.replace("mgmt_users_", "").isdigit() else 0
        bot.answer_callback_query(call.id, f"Page {page + 1}")
        markup, total_pages, total = get_users_list_keyboard(page)
        text = f"👥 All Users List\n──────────────────────\nTotal Users: {total}\nClick a user to edit balance:"
        try:
            bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=markup)
        except Exception:
            pass
        return

    if call.data == "mgmt_search_user":
        if not is_admin(user_id):
            return
        user_states[user_id] = "waiting_for_mgmt_search"
        bot.answer_callback_query(call.id, "Search User")
        try:
            bot.edit_message_text("🔍 Search User\n\nPlease send User ID (e.g., 123456789):", call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        return

    if call.data == "mgmt_top_balance":
        if not is_admin(user_id):
            return
        bot.answer_callback_query(call.id, "Top Balance")
        top = sorted(all_users, key=lambda u: user_balances.get(int(u), 0.0), reverse=True)[:10]
        markup = types.InlineKeyboardMarkup(row_width=1)
        for uid in top:
            bal = user_balances.get(int(uid), 0.0)
            markup.add(types.InlineKeyboardButton(f"👤 {uid} | 💰 ${bal:.2f}", callback_data=f"mgmt_user_{uid}"))
        markup.add(types.InlineKeyboardButton("🔙 Back to Management", callback_data="admin_management"))
        try:
            bot.edit_message_text("💰 Top 10 Balance Users:", call.message.chat.id, call.message.message_id, reply_markup=markup)
        except Exception:
            pass
        return

    if call.data.startswith("mgmt_user_"):
        if not is_admin(user_id):
            return
        target_uid = int(call.data.replace("mgmt_user_", ""))
        bot.answer_callback_query(call.id, f"User {target_uid}")
        try:
            bot.edit_message_text(get_user_detail_text(target_uid), call.message.chat.id, call.message.message_id, reply_markup=get_user_detail_keyboard(target_uid))
        except Exception:
            bot.send_message(call.message.chat.id, get_user_detail_text(target_uid), reply_markup=get_user_detail_keyboard(target_uid))
        return

    if call.data.startswith("mgmt_bal_add_") or call.data.startswith("mgmt_bal_sub_") or call.data.startswith("mgmt_bal_set_"):
        if not is_admin(user_id):
            return
        rest = call.data.replace("mgmt_bal_", "")
        action, target_uid = rest.split("_")
        user_states[user_id] = f"waiting_for_mgmt_bal_{action}_{target_uid}"
        old_bal = user_balances.get(int(target_uid), 0.0)
        label = {"add": "➕ Add Balance", "sub": "➖ Subtract Balance", "set": "✏️ Set Balance"}[action]
        bot.answer_callback_query(call.id, label)
        try:
            bot.edit_message_text(f"{label}\n\n👤 User ID: {target_uid}\n💰 Current Balance: ${old_bal:.2f}\n\nPlease send amount (e.g., 10):", call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        return

    if call.data.startswith("mgmt_bal_reset_"):
        if not is_admin(user_id):
            return
        target_uid = int(call.data.replace("mgmt_bal_reset_", ""))
        with state_lock:
            old_bal = user_balances.get(target_uid, 0.0)
            user_balances[target_uid] = 0.0
            save_user_data(target_uid)
        bot.answer_callback_query(call.id, "Balance Reset to $0", show_alert=True)
        try:
            bot.edit_message_text(f"✅ Balance Reset!\n\n👤 User ID: {target_uid}\n💰 Old: ${old_bal:.2f} → New: $0.00", call.message.chat.id, call.message.message_id, reply_markup=get_user_detail_keyboard(target_uid))
        except Exception:
            pass
        return

    if call.data.startswith("mgmt_hist_pur_"):
        if not is_admin(user_id):
            return
        target_uid = int(call.data.replace("mgmt_hist_pur_", ""))
        pur = user_purchases.get(target_uid, [])
        txt = "\n".join([p.get("text", "") if isinstance(p, dict) else str(p) for p in pur[-20:]]) or "No purchases yet."
        bot.answer_callback_query(call.id, "Purchase History")
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("🔙 Back", callback_data=f"mgmt_user_{target_uid}"))
        try:
            bot.edit_message_text(f"📦 Purchase History - {target_uid}\n──────────────────────\n{txt}", call.message.chat.id, call.message.message_id, reply_markup=markup)
        except Exception:
            pass
        return

    if call.data.startswith("mgmt_hist_dep_"):
        if not is_admin(user_id):
            return
        target_uid = int(call.data.replace("mgmt_hist_dep_", ""))
        dep = user_deposits.get(target_uid, [])
        txt = "\n".join([d.get("text", "") if isinstance(d, dict) else str(d) for d in dep[-20:]]) or "No deposits yet."
        bot.answer_callback_query(call.id, "Deposit History")
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("🔙 Back", callback_data=f"mgmt_user_{target_uid}"))
        try:
            bot.edit_message_text(f"💰 Deposit History - {target_uid}\n──────────────────────\n{txt}", call.message.chat.id, call.message.message_id, reply_markup=markup)
        except Exception:
            pass
        return

    if call.data == "lang_toggle":
        current_lang = user_languages.get(user_id, "en")
        user_languages[user_id] = "zh" if current_lang == "en" else "en"
        alert_text = "语言已成功切换为中文！" if user_languages[user_id] == "zh" else "Language successfully changed to English!"
        save_user_data(user_id)
        bot.answer_callback_query(call.id, alert_text)
        lang_code = get_lang(user_id)
        t = LANG[lang_code]
        try:
            bot.edit_message_text(t["language"], call.message.chat.id, call.message.message_id, reply_markup=get_language_keyboard(user_id))
        except Exception:
            pass
        try:
            updated_msg = "👇 菜单已更新：" if lang_code == "zh" else "👇 Menu updated:"
            bot.send_message(call.message.chat.id, updated_msg, reply_markup=get_main_menu_keyboard(user_id))
        except Exception:
            pass
        return

    if call.data == "user_my_bills":
        bot.answer_callback_query(call.id)
        purchases = user_purchases.get(user_id, [])
        deposits = user_deposits.get(user_id, [])
        p_lines = [p.get("text", "") if isinstance(p, dict) else str(p) for p in purchases[-10:]]
        d_lines = [d.get("text", "") if isinstance(d, dict) else str(d) for d in deposits[-10:]]
        p_block = "\n".join(p_lines) if p_lines else ("暂无购买记录" if lang_code == "zh" else "No purchases yet.")
        d_block = "\n".join(d_lines) if d_lines else ("暂无充值记录" if lang_code == "zh" else "No deposits yet.")
        bills_text = (
            (f"🧾 我的账单\n\n📦 最近购买：\n{p_block}\n\n💰 最近充值：\n{d_block}")
            if lang_code == "zh"
            else (f"🧾 My Bills\n\n📦 Recent Purchases:\n{p_block}\n\n💰 Recent Deposits:\n{d_block}")
        )
        markup = types.InlineKeyboardMarkup(row_width=1)
        markup.add(types.InlineKeyboardButton(t["back"], callback_data="back_to_account"))
        try:
            bot.edit_message_text(bills_text, call.message.chat.id, call.message.message_id, reply_markup=markup)
        except Exception:
            bot.send_message(call.message.chat.id, bills_text, reply_markup=markup)
        return

    if call.data == "back_to_account":
        bot.answer_callback_query(call.id)
        account_text = get_account_text(call.from_user, user_id, lang_code)
        try:
            bot.edit_message_text(account_text, call.message.chat.id, call.message.message_id, reply_markup=get_account_keyboard(user_id))
        except Exception:
            pass
        return

    # Region -> Country -> Quantity -> Purchase
    if call.data.startswith("select_region_"):
        region_key = call.data.replace("select_region_", "")
        regions = get_regions_dict(create_if_missing=False)
        r_data = regions.get(region_key, {})
        region_label = get_region_display_text(region_key, r_data, lang_code)
        bot.answer_callback_query(call.id, region_label)
        try:
            bot.edit_message_text(
                t["region_countries"].format(region_name=region_label),
                call.message.chat.id,
                call.message.message_id,
                reply_markup=get_region_countries_keyboard(region_key, user_id),
            )
        except Exception:
            pass
        return

    if call.data.startswith("select_country_"):
        rest = call.data.replace("select_country_", "")
        region_key, country = rest.split("__", 1)
        items = get_region_items(region_key, create_if_missing=False)
        c_data = items.get(country, {}) if isinstance(items.get(country), dict) else {}
        try:
            price = float(c_data.get("price", 1.00))
        except (TypeError, ValueError):
            price = 1.00
        c_code = c_data.get("code", "")
        flag = get_country_flag(country, c_code)
        raw_c_name = c_data.get("names", {}).get(lang_code, country) if isinstance(c_data.get("names"), dict) else country
        clean_name = format_country_display_name(country, raw_c_name, lang_code)
        bot.answer_callback_query(call.id, clean_name)
        zip_stock_count = sum(len(zf.get("extracted_files", [])) for zf in c_data.get("zip_files", []) if isinstance(zf, dict))
        stock_count = len(c_data.get("accounts", [])) + zip_stock_count
        markup = types.InlineKeyboardMarkup(row_width=1)
        markup.add(
            types.InlineKeyboardButton(t["select_qty_btn"], callback_data=f"buy_country_{region_key}__{country}"),
            types.InlineKeyboardButton(t["back"], callback_data=f"select_region_{region_key}"),
        )
        try:
            country_detail_text = t["country_detail"].format(flag=flag, name=clean_name, code=c_code, price=price, stock=stock_count)
            bot.edit_message_text(country_detail_text, call.message.chat.id, call.message.message_id, reply_markup=markup)
        except Exception:
            pass
        return

    if call.data.startswith("buy_country_"):
        rest = call.data.replace("buy_country_", "")
        region_key, country = rest.split("__", 1)
        items = get_region_items(region_key, create_if_missing=False)
        c_data = items.get(country, {}) if isinstance(items.get(country), dict) else {}
        flag = get_country_flag(country, c_data.get("code", ""))
        raw_c_name = c_data.get("names", {}).get(lang_code, country) if isinstance(c_data.get("names"), dict) else country
        clean_name = format_country_display_name(country, raw_c_name, lang_code)
        bot.answer_callback_query(call.id, clean_name)
        try:
            proto_qty_text = t["qty_header"].format(flag=flag, name=clean_name)
            bot.edit_message_text(proto_qty_text, call.message.chat.id, call.message.message_id, reply_markup=get_quantity_keyboard(region_key, country, user_id))
        except Exception:
            pass
        return

    if call.data.startswith("qty_other_"):
        token = call.data.replace("qty_other_", "")
        user_states[user_id] = f"waiting_for_custom_qty_{token}"
        bot.answer_callback_query(call.id)
        bot.send_message(call.message.chat.id, t["enter_custom_qty"])
        return

    if call.data.startswith("qty_"):
        remainder = call.data.replace("qty_", "")
        last_underscore = remainder.rfind("_")
        token = remainder[:last_underscore]
        qty = int(remainder[last_underscore + 1:])
        region_key, item_key = token.split("__", 1)
        bot.answer_callback_query(call.id)
        try:
            bot.delete_message(call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        process_product_purchase(call.message.chat.id, user_id, region_key, item_key, qty)
        return

    # Admin Region & Country menus
    if call.data == "admin_add_region":
        if not is_admin(user_id):
            return
        user_states[user_id] = "waiting_for_new_region"
        bot.answer_callback_query(call.id, "Add Region")
        try:
            bot.edit_message_text(
                "🌍 Send the EXACT button text for the new region\n"
                "(e.g., 🌐⚡ Asian countries ⚡ Direct login + agreement):",
                call.message.chat.id,
                call.message.message_id,
            )
        except Exception:
            pass
        return

    if call.data == "admin_edit_regions_menu":
        if not is_admin(user_id):
            return
        markup = types.InlineKeyboardMarkup(row_width=1)
        for r_key, r_data in get_regions_dict(create_if_missing=False).items():
            title = get_region_display_text(r_key, r_data, "en")
            markup.add(
                types.InlineKeyboardButton(f"✏️ Rename: {title}", callback_data=f"admin_rename_region_{r_key}"),
                types.InlineKeyboardButton(f"❌ Delete: {title}", callback_data=f"admin_delete_region_{r_key}"),
            )
        markup.add(types.InlineKeyboardButton(t["back"], callback_data="admin_region_folder"))
        bot.answer_callback_query(call.id, "Edit Regions")
        try:
            bot.edit_message_text("🌐 Manage Regions:", call.message.chat.id, call.message.message_id, reply_markup=markup)
        except Exception:
            pass
        return

    if call.data.startswith("admin_rename_region_"):
        if not is_admin(user_id):
            return
        r_key = call.data.replace("admin_rename_region_", "")
        user_states[user_id] = f"waiting_for_rename_region_{r_key}"
        bot.answer_callback_query(call.id, "Rename Region")
        try:
            bot.edit_message_text("✏️ Send the EXACT new button text for this region:", call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        return

    if call.data.startswith("admin_delete_region_"):
        if not is_admin(user_id):
            return
        r_key = call.data.replace("admin_delete_region_", "")
        with state_lock:
            regions = get_regions_dict(create_if_missing=False)
            if r_key in regions:
                del regions[r_key]
                save_inventory()
                bot.answer_callback_query(call.id, "Region deleted")
        try:
            bot.edit_message_text("📁 Region Settings\n\nChoose an option below:", call.message.chat.id, call.message.message_id, reply_markup=get_admin_region_folder_keyboard(user_id))
        except Exception:
            pass
        return

    if call.data == "admin_add_country_region_menu":
        if not is_admin(user_id):
            return
        markup = types.InlineKeyboardMarkup(row_width=1)
        for r_key, r_data in get_regions_dict(create_if_missing=False).items():
            title = get_region_display_text(r_key, r_data, "en")
            markup.add(types.InlineKeyboardButton(f"➕ Add to {title}", callback_data=f"admin_add_country_in_{r_key}"))
        markup.add(types.InlineKeyboardButton(t["back"], callback_data="admin_country_folder"))
        bot.answer_callback_query(call.id, "Select Region")
        try:
            bot.edit_message_text("Select fallback Region (countries auto-sort by region):", call.message.chat.id, call.message.message_id, reply_markup=markup)
        except Exception:
            pass
        return

    if call.data.startswith("admin_add_country_in_"):
        if not is_admin(user_id):
            return
        r_key = call.data.replace("admin_add_country_in_", "")
        temp_admin_data[f"add_country_region_{user_id}"] = r_key
        user_states[user_id] = "waiting_for_new_country"
        bot.answer_callback_query(call.id, "Add Country")
        try:
            bot.edit_message_text("🌍 Enter new country name (e.g., Canada, Nigeria, Japan):", call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        return

    if call.data == "admin_edit_countries_region_menu":
        if not is_admin(user_id):
            return
        markup = types.InlineKeyboardMarkup(row_width=1)
        for r_key, r_data in get_regions_dict(create_if_missing=False).items():
            title = get_region_display_text(r_key, r_data, "en")
            markup.add(types.InlineKeyboardButton(f"📁 {title}", callback_data=f"admin_edit_countries_in_{r_key}"))
        markup.add(types.InlineKeyboardButton(t["back"], callback_data="admin_country_folder"))
        bot.answer_callback_query(call.id, "Select Region")
        try:
            bot.edit_message_text("Select Region to edit/delete countries:", call.message.chat.id, call.message.message_id, reply_markup=markup)
        except Exception:
            pass
        return

    if call.data.startswith("admin_edit_countries_in_"):
        if not is_admin(user_id):
            return
        r_key = call.data.replace("admin_edit_countries_in_", "")
        items = get_region_items(r_key, create_if_missing=False)
        markup = types.InlineKeyboardMarkup(row_width=1)
        for c_name, c_val in items.items():
            c_dict = c_val if isinstance(c_val, dict) else {}
            flag = get_country_flag(c_name, c_dict.get("code", ""))
            clean_c = format_country_display_name(c_name, c_name, "en")
            markup.add(
                types.InlineKeyboardButton(f"💵 Edit Price: {flag} {clean_c}", callback_data=f"admin_edit_price_{r_key}__{c_name}"),
                types.InlineKeyboardButton(f"✏️ Rename: {flag} {clean_c}", callback_data=f"admin_rename_country_{r_key}__{c_name}"),
                types.InlineKeyboardButton(f"❌ Delete: {flag} {clean_c}", callback_data=f"admin_delete_country_{r_key}__{c_name}"),
            )
        markup.add(types.InlineKeyboardButton(t["back"], callback_data="admin_edit_countries_region_menu"))
        bot.answer_callback_query(call.id, "Countries")
        try:
            bot.edit_message_text("🌐 Manage Countries:", call.message.chat.id, call.message.message_id, reply_markup=markup)
        except Exception:
            pass
        return

    if call.data.startswith("admin_edit_price_"):
        if not is_admin(user_id):
            return
        rest = call.data.replace("admin_edit_price_", "")
        region_key, country_name = rest.split("__", 1)
        user_states[user_id] = f"waiting_for_edit_price_{region_key}__{country_name}"
        items = get_region_items(region_key, create_if_missing=False)
        current_price = float(items.get(country_name, {}).get("price", 1.00))
        bot.answer_callback_query(call.id, country_name)
        try:
            bot.edit_message_text(f"💵 Edit Price for {country_name}\nCurrent: ${current_price:.2f}\nSend new price:", call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        return

    if call.data.startswith("admin_rename_country_"):
        if not is_admin(user_id):
            return
        rest = call.data.replace("admin_rename_country_", "")
        region_key, country_name = rest.split("__", 1)
        user_states[user_id] = f"waiting_for_rename_country_{region_key}__{country_name}"
        bot.answer_callback_query(call.id, country_name)
        try:
            bot.edit_message_text(f"✏️ Enter new name for {country_name}:", call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        return

    if call.data.startswith("admin_delete_country_"):
        if not is_admin(user_id):
            return
        rest = call.data.replace("admin_delete_country_", "")
        region_key, country_name = rest.split("__", 1)
        with state_lock:
            items = get_region_items(region_key, create_if_missing=False)
            if country_name in items:
                del items[country_name]
                save_inventory()
                bot.answer_callback_query(call.id, f"Deleted {country_name}")
        try:
            bot.edit_message_text("📁 Country Settings\n\nChoose an option below:", call.message.chat.id, call.message.message_id, reply_markup=get_admin_country_folder_keyboard(user_id))
        except Exception:
            pass
        return

    if call.data == "admin_add_zip_region_menu":
        if not is_admin(user_id):
            return
        markup = types.InlineKeyboardMarkup(row_width=1)
        for r_key, r_data in get_regions_dict(create_if_missing=False).items():
            title = get_region_display_text(r_key, r_data, "en")
            markup.add(types.InlineKeyboardButton(f"📁 {title}", callback_data=f"admin_zip_countries_in_{r_key}"))
        markup.add(types.InlineKeyboardButton(t["back"], callback_data="admin_back"))
        bot.answer_callback_query(call.id, "ZIP Region")
        try:
            bot.edit_message_text("Select Region for ZIP upload:", call.message.chat.id, call.message.message_id, reply_markup=markup)
        except Exception:
            pass
        return

    if call.data.startswith("admin_zip_countries_in_"):
        if not is_admin(user_id):
            return
        r_key = call.data.replace("admin_zip_countries_in_", "")
        items = get_region_items(r_key, create_if_missing=False)
        markup = types.InlineKeyboardMarkup(row_width=1)
        for c_name, c_val in items.items():
            c_dict = c_val if isinstance(c_val, dict) else {}
            flag = get_country_flag(c_name, c_dict.get("code", ""))
            clean_c = format_country_display_name(c_name, c_name, "en")
            markup.add(types.InlineKeyboardButton(f"🗂️ {flag} {clean_c}", callback_data=f"select_zip_country_{r_key}__{c_name}"))
        markup.add(types.InlineKeyboardButton(t["back"], callback_data="admin_add_zip_region_menu"))
        bot.answer_callback_query(call.id, "Select Country")
        try:
            bot.edit_message_text("Select country to upload ZIP:", call.message.chat.id, call.message.message_id, reply_markup=markup)
        except Exception:
            pass
        return

    if call.data.startswith("select_zip_country_"):
        if not is_admin(user_id):
            return
        rest = call.data.replace("select_zip_country_", "")
        region_key, country_name = rest.split("__", 1)
        temp_admin_data[user_id] = {"region": region_key, "country": country_name}
        user_states[user_id] = "waiting_for_zip_file"
        bot.answer_callback_query(call.id, country_name)
        try:
            bot.edit_message_text(f"📁 Please send the .zip file for {country_name}:", call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        return

    if call.data == "admin_broadcast_start":
        if not is_admin(user_id):
            return
        user_states[user_id] = "waiting_for_broadcast_message"
        bot.answer_callback_query(call.id, "Broadcast Mode")
        try:
            bot.edit_message_text("📢 Broadcast System\n\nPlease send the message, photo, video or file that you want to send to all users:", call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        return

    if call.data == "admin_back":
        if not is_admin(user_id):
            return
        try:
            bot.edit_message_text("🛠️ Welcome to Admin Panel\n\nChoose an option below:", call.message.chat.id, call.message.message_id, reply_markup=get_admin_panel_keyboard(user_id))
        except Exception:
            pass
        return

    if call.data == "noop":
        bot.answer_callback_query(call.id)
        return

    # Deposit flow
    if call.data in ["btn_deposit_open", "dep_confirm", "▲ Deposit"]:
        try:
            bot.answer_callback_query(call.id)
            bot.edit_message_text(t["deposit"], call.message.chat.id, call.message.message_id, reply_markup=get_select_amount_keyboard(user_id))
        except Exception:
            bot.send_message(call.message.chat.id, t["deposit"], reply_markup=get_select_amount_keyboard(user_id))
        return

    if call.data.startswith("amt_"):
        if call.data == "amt_other":
            user_states[user_id] = "waiting_for_custom_amount"
            bot.answer_callback_query(call.id)
            bot.send_message(call.message.chat.id, t["deposit_select_amt"].format(min_limit=get_min_deposit_any()))
        else:
            try:
                selected_val = float(call.data.split("_")[1])
                user_amounts[user_id] = selected_val
                user_states[user_id] = "waiting_for_payment_method"
                payment_text = t["selected_amount_pay"].format(amount=selected_val)
                bot.answer_callback_query(call.id)
                bot.edit_message_text(payment_text, call.message.chat.id, call.message.message_id, reply_markup=get_payment_methods_keyboard(user_id))
            except Exception:
                pass
        return

    if call.data in ["order_usdt_trc20", "order_usdt_bep20"]:
        is_trc = call.data == "order_usdt_trc20"
        net_min = MIN_DEPOSIT_TRC20 if is_trc else MIN_DEPOSIT_BEP20
        current_amount = user_amounts.get(user_id, net_min)
        if current_amount < net_min:
            bot.answer_callback_query(call.id, t["min_network"].format(min_limit=net_min), show_alert=True)
            return
        order_id = f"ORD-{uuid.uuid4().hex[:8].upper()}"
        current_time = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

        if is_trc:
            calculated_val = current_amount * (10.016 / 10.0)
            send_val = f"{calculated_val:.3f} USDT"
            credit_val = f"${current_amount:.2f}"
            currency_type = "USDT · TRC20"
            wallet_address = USDT_TRC20_ADDRESS
            network_name = "Tron (TRC20)"
            net_code = "tron"
        else:
            calculated_val = current_amount * (10.076 / 10.0)
            send_val = f"{calculated_val:.3f} USDT"
            credit_val = f"${current_amount:.2f}"
            currency_type = "USDT · BEP20"
            wallet_address = USDT_BEP20_ADDRESS
            network_name = "BNB Smart Chain (BEP20)"
            net_code = "bsc"

        temp_admin_data[f"order_temp_{user_id}"] = {"order_id": order_id, "method": currency_type}
        temp_admin_data[f"order_meta_{order_id}"] = {"amount": float(current_amount), "method": currency_type}
        deposit_text = f"Order: {order_id} | Amt: ${current_amount:.2f} ({currency_type}) | Time: {current_time}"
        user_deposits.setdefault(user_id, []).append({"text": deposit_text, "timestamp": time.time()})
        save_user_data(user_id)

        order_text = t["order_box"].format(
            currency=currency_type,
            send_num=f"{calculated_val:.3f}",
            credit=credit_val,
            order_id=order_id,
            network=network_name,
            address=wallet_address,
            expires=current_time,
            send_val=send_val,
            amount=current_amount,
        )
        bot.answer_callback_query(call.id)
        try:
            bot.edit_message_text(order_text, call.message.chat.id, call.message.message_id, parse_mode="HTML", reply_markup=get_order_created_keyboard(net_code, order_id, user_id))
        except Exception:
            bot.send_message(call.message.chat.id, order_text, parse_mode="HTML", reply_markup=get_order_created_keyboard(net_code, order_id, user_id))
        return

    if call.data == "back_to_products_menu":
        bot.answer_callback_query(call.id)
        try:
            bot.edit_message_text(t["products"], call.message.chat.id, call.message.message_id, reply_markup=get_products_regions_keyboard(user_id))
        except Exception:
            pass
        return

    if call.data in ["go_main_menu", "dep_cancel"]:
        bot.answer_callback_query(call.id)
        user_states.pop(user_id, None)
        try:
            bot.delete_message(call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        send_welcome(call.message)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    print(f"Webhook Bot is running on port {port}...")
    app.run(host="0.0.0.0", port=port)
