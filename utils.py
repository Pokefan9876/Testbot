"""
============================================================
 VARIABLES - every default lives here.
============================================================
Edit this file, OR change any value live in Discord with:
    /settings set key:<name> value:<new value>
Values changed in Discord are saved to data/db.json and win over this file.
    /settings reset key:<name>   -> goes back to the default below.

EMOJIS: use a normal emoji (🛒), a custom emoji (<:name:123456789>)
or a :shortcode: (:name:). A :name: is looked up in the server's custom
emojis first, then in a small built-in list (see this file (SHORTCODES below)).

TEXT: you can use {user} {username} {server} {count} {ticket} {product} {brand}
"""
import copy
import json
import os
import re
from typing import Optional

import discord


# type: 'id' (role/channel/category ID) | 'text' | 'color' | 'emoji'
SETTINGS = {
    # ---------- ROLES / CHANNELS / CATEGORIES ----------
    "unverified_role": {"type": "id", "default": "", "desc": "Role given on join (before verifying)"},
    "verified_role": {"type": "id", "default": "", "desc": "Role given after pressing Verify"},
    "staff_role": {"type": "id", "default": "", "desc": "Staff role: sees all tickets, can close/delete"},
    "welcome_channel": {"type": "id", "default": "", "desc": "Channel where welcome messages are sent"},
    "category_1": {"type": "id", "default": "", "desc": "Product channel category #1"},
    "category_2": {"type": "id", "default": "", "desc": "Product channel category #2"},
    "category_3": {"type": "id", "default": "", "desc": "Product channel category #3"},
    "ticket_category": {"type": "id", "default": "", "desc": "Category where purchase tickets are created"},
    "closed_category": {"type": "id", "default": "", "desc": "(optional) Category closed tickets get moved to"},

    # ---------- GENERAL ----------
    "brand_name": {"type": "text", "default": "My Store", "desc": "Name shown in embeds/footers"},
    "max_open_tickets": {"type": "text", "default": "3", "desc": "Max open tickets per user (0 = unlimited)"},
    "embed_color": {"type": "color", "default": "#7C3AED", "desc": "Default embed color (hex)"},

    # ---------- EMOJIS ----------
    "emoji_purchase": {"type": "emoji", "default": "🛒", "desc": "Purchase button icon"},
    "emoji_products": {"type": "emoji", "default": "📦", "desc": "Products button icon"},
    "emoji_bundles": {"type": "emoji", "default": "🎁", "desc": "Bundles button icon"},
    "emoji_ticket": {"type": "emoji", "default": "🎫", "desc": "Buy button icon on product channels"},
    "emoji_close": {"type": "emoji", "default": "🔒", "desc": "Close ticket button icon"},
    "emoji_confirm_close": {"type": "emoji", "default": "🔒", "desc": "Yes, close ticket button icon"},
    "emoji_delete": {"type": "emoji", "default": "🗑️", "desc": "Delete ticket button icon"},
    "emoji_ready": {"type": "emoji", "default": "✅", "desc": "Ticket ready icon"},
    "emoji_verify": {"type": "emoji", "default": "✅", "desc": "Verify button icon"},
    "emoji_default_product": {"type": "emoji", "default": "🛍️", "desc": "Icon for products without their own emoji"},

    # ---------- VERIFY ----------
    "verify_title": {"type": "text", "default": "Verification", "desc": "Verify panel title"},
    "verify_description": {"type": "text", "default": "Press the button below to verify yourself and unlock the server.", "desc": "Verify panel text"},
    "verify_button": {"type": "text", "default": "Verify", "desc": "Verify button label"},
    "verify_image": {"type": "text", "default": "", "desc": "Verify panel image URL"},
    "verify_success": {"type": "text", "default": "✅ You are verified! Welcome to {server}.", "desc": "Reply after verifying"},
    "verify_already": {"type": "text", "default": "You are already verified.", "desc": "Reply if already verified"},

    # ---------- WELCOMER ----------
    "welcome_title": {"type": "text", "default": "Welcome to {server}!", "desc": "Welcome embed title"},
    "welcome_message": {"type": "text", "default": "Hey {user}, you are member #{count}. Head to the verify channel to get access!", "desc": "Welcome embed text"},
    "welcome_image": {"type": "text", "default": "", "desc": "Welcome embed image URL"},

    # ---------- PURCHASE PANEL ----------
    "panel_title": {"type": "text", "default": "{brand}", "desc": "Purchase panel title"},
    "panel_description": {"type": "text", "default": "Pick your next system with **Purchase** below.\nSend us your selection and payment method — we'll take care of your order in a private ticket.", "desc": "Purchase panel text"},
    "panel_image": {"type": "text", "default": "", "desc": "Purchase panel image URL"},
    "panel_button": {"type": "text", "default": "Purchase", "desc": "Purchase button label"},
    "panel_payment_field": {"type": "text", "default": "Payment options", "desc": "Name of payment options field"},

    # ---------- "WHAT WOULD YOU LIKE TO BUY?" ----------
    "choose_title": {"type": "text", "default": "What would you like to buy?", "desc": "Chooser title"},
    "choose_description": {"type": "text", "default": "Choose **Products** for a single system or UI pack, or **Bundles** for a collection at a special price.", "desc": "Chooser text"},
    "choose_products_button": {"type": "text", "default": "Products", "desc": "Products button label"},
    "choose_bundles_button": {"type": "text", "default": "Bundles", "desc": "Bundles button label"},

    # ---------- ORDER FORM (modal) ----------
    "modal_title": {"type": "text", "default": "Choose your product", "desc": "Form title (max 45 chars)"},
    "modal_product_label": {"type": "text", "default": "Your product", "desc": "Product dropdown label"},
    "modal_product_hint": {"type": "text", "default": "Select the product you would like to purchase.", "desc": "Product dropdown hint"},
    "modal_product_placeholder": {"type": "text", "default": "Browse available products", "desc": "Product dropdown placeholder"},
    "modal_payment_label": {"type": "text", "default": "Payment preference", "desc": "Payment dropdown label"},
    "modal_payment_hint": {"type": "text", "default": "Let us know how you would like to pay.", "desc": "Payment dropdown hint"},
    "modal_payment_placeholder": {"type": "text", "default": "Select payment option", "desc": "Payment dropdown placeholder"},
    "modal_promo_label": {"type": "text", "default": "Promo code", "desc": "Promo input label"},
    "modal_promo_hint": {"type": "text", "default": "Have a discount? Enter your code here, or skip this field.", "desc": "Promo input hint"},
    "modal_promo_placeholder": {"type": "text", "default": "Enter your code", "desc": "Promo input placeholder"},

    # ---------- TICKET ----------
    "ticket_ready": {"type": "text", "default": "{emoji} Your purchase ticket is ready: {channel}", "desc": "Ephemeral reply after ordering"},
    "ticket_thanks": {"type": "text", "default": "Thanks, {user}! Your order is with our team.", "desc": "Ticket embed description"},
    "ticket_field_payment": {"type": "text", "default": "Payment", "desc": "Field name"},
    "ticket_field_price": {"type": "text", "default": "Price", "desc": "Field name"},
    "ticket_field_link": {"type": "text", "default": "Payment Link", "desc": "Field name"},
    "ticket_field_details": {"type": "text", "default": "Payment details", "desc": "Field name"},
    "ticket_field_promo": {"type": "text", "default": "Promo code", "desc": "Field name"},
    "payment_details": {"type": "text", "default": "Wait for our team to confirm the order before sending payment.", "desc": "Default payment details text"},
    "close_button": {"type": "text", "default": "Close ticket", "desc": "Close button label"},
    "close_title": {"type": "text", "default": "Close this ticket?", "desc": "Close confirm title"},
    "close_description": {"type": "text", "default": "The channel will be locked for you and kept as an archive for staff. Your order history will be preserved.", "desc": "Close confirm text"},
    "close_confirm_button": {"type": "text", "default": "Yes, close ticket", "desc": "Close confirm button label"},
    "close_done": {"type": "text", "default": "🔒 Ticket closed.", "desc": "Reply after closing"},
    "closed_notice": {"type": "text", "default": "Ticket closed by {user}.", "desc": "Message posted in channel after closing"},
    "delete_button": {"type": "text", "default": "Delete ticket", "desc": "Staff delete button label"},

    # ---------- PRODUCT CHANNELS ----------
    "product_button": {"type": "text", "default": "Buy / Open ticket", "desc": "Button on product channel embeds"},
    "product_field_price": {"type": "text", "default": "Price", "desc": "Field name on product embed"},
    "product_field_type": {"type": "text", "default": "Type", "desc": "Field name on product embed"},
    "product_channel_separator": {"type": "text", "default": "｜", "desc": "Between emoji and name in product channel names"},
}

# Payment methods shown in the panel + order form (edit with /payment add|remove)
DEFAULT_PAYMENTS = [
    {"id": "robux", "label": "Robux", "emoji": "🪙"},
    {"id": "stripe", "label": "Stripe", "emoji": "💳"},
    {"id": "paypal", "label": "PayPal", "emoji": "🅿️"},
    {"id": "other", "label": "Other", "emoji": "➕"},
]


# ====================================================================== #
# storage (data/db.json)                                                  #
# ====================================================================== #

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "db.json")

data = {
    "settings": {},        # key -> value (overrides config.py defaults)
    "payments": None,      # None = use DEFAULT_PAYMENTS
    "promos": {},          # CODE -> percent
    "products": {},        # id -> product dict
    "tickets": {},         # channel id (str) -> {num, owner, product_id, status}
    "counter": 0,          # ticket counter
    "next_product_id": 1,
}

try:
    with open(FILE, "r", encoding="utf-8") as f:
        data.update(json.load(f))
except (FileNotFoundError, json.JSONDecodeError):
    pass


def save() -> None:
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    tmp = FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, FILE)


def payments() -> list:
    return data["payments"] if data["payments"] is not None else copy.deepcopy(DEFAULT_PAYMENTS)


# ====================================================================== #
# emoji helpers                                                           #
# ====================================================================== #

# Small built-in list for standard emojis by :shortcode:. Add your own here.
SHORTCODES = {
    "lock": "🔒", "unlock": "🔓", "white_check_mark": "✅", "check": "✅", "x": "❌",
    "shopping_cart": "🛒", "shopping_bags": "🛍️", "ticket": "🎫", "package": "📦", "gift": "🎁",
    "moneybag": "💰", "money_with_wings": "💸", "credit_card": "💳", "coin": "🪙",
    "heavy_plus_sign": "➕", "star": "⭐", "sparkles": "✨", "fire": "🔥", "tada": "🎉",
    "wave": "👋", "warning": "⚠️", "wastebasket": "🗑️", "pumpkin": "🎃", "ghost": "👻",
    "video_game": "🎮", "egg": "🥚", "dog": "🐶", "crown": "👑", "gem": "💎", "rocket": "🚀",
    "robot": "🤖", "shield": "🛡️", "key": "🔑", "bell": "🔔", "envelope": "✉️",
}

CUSTOM_RE = re.compile(r"<a?:\w+:\d+>")
_TOKEN_RE = re.compile(r"<a?:\w+:\d+>|:(\w+):")


def resolve_text(guild: Optional[discord.Guild], s: str) -> str:
    if not s:
        return ""

    def repl(m: re.Match) -> str:
        name = m.group(1)
        if not name:  # already a full custom emoji
            return m.group(0)
        if guild:
            for e in guild.emojis:
                if e.name.lower() == name.lower():
                    return str(e)
        return SHORTCODES.get(name.lower(), m.group(0))

    return _TOKEN_RE.sub(repl, str(s))


def for_component(guild: Optional[discord.Guild], s: str) -> Optional[discord.PartialEmoji]:
    r = resolve_text(guild, s).strip()
    if not r:
        return None
    if CUSTOM_RE.fullmatch(r):
        return discord.PartialEmoji.from_str(r)
    if re.fullmatch(r":\w+:", r):  # unresolved shortcode
        return None
    return discord.PartialEmoji(name=r)


def is_unicode(guild: Optional[discord.Guild], s: str) -> bool:
    r = resolve_text(guild, s).strip()
    return bool(r) and not CUSTOM_RE.search(r) and not re.fullmatch(r":\w+:", r)
