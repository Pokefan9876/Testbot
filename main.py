"""
Market Bot (discord.py 2.6+)
Verification + welcomer + product creator + ticket/purchase system.
Run:  python main.py
"""
import asyncio
import logging
import os
import re
from typing import Optional

import discord
from discord import app_commands

import utils as db
from utils import SETTINGS, for_component, is_unicode, resolve_text
log = logging.getLogger("market-bot")


class UserError(Exception):
    """An error whose message is safe to show to the user."""


# ====================================================================== #
# helpers                                                                #
# ====================================================================== #

def S(key: str) -> str:
    v = db.data["settings"].get(key)
    return SETTINGS[key]["default"] if v is None else v


def fill(s: str, **kw) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: str(kw.get(m.group(1), m.group(0))), s)


def T(guild: Optional[discord.Guild], key: str, **kw) -> str:
    """Setting -> text with {vars} filled and :emoji: resolved."""
    base = {"brand": S("brand_name"), "server": guild.name if guild else ""}
    base.update(kw)
    return resolve_text(guild, fill(S(key), **base))


def color() -> discord.Colour:
    try:
        return discord.Colour(int(S("embed_color").lstrip("#"), 16))
    except ValueError:
        return discord.Colour(0x7C3AED)


def cut(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:80] or "product"


def is_url(s: Optional[str]) -> bool:
    return bool(s) and re.match(r"^https?://", s, re.I) is not None


def norm(v: Optional[str]) -> Optional[str]:
    """None stays None (= option not given); the word 'none' clears a value."""
    if v is None:
        return None
    return "" if v.strip().lower() == "none" else v


def is_staff(member: discord.Member) -> bool:
    if member.guild_permissions.manage_channels:
        return True
    sr = S("staff_role")
    return bool(sr) and any(str(r.id) == sr for r in member.roles)


def get_channel_id(key: str, guild: discord.Guild):
    v = S(key)
    return guild.get_channel(int(v)) if v.isdigit() else None


def with_image(embed: discord.Embed, url: Optional[str]) -> discord.Embed:
    if is_url(url):
        embed.set_image(url=url)
    return embed


def product_emoji(guild, p: dict) -> str:
    return resolve_text(guild, p.get("emoji") or S("emoji_default_product"))


async def reply(i: discord.Interaction, content: Optional[str] = None, **kw):
    """Send an ephemeral message whether or not the interaction was already answered."""
    kw.setdefault("ephemeral", True)
    if i.response.is_done():
        return await i.followup.send(content, **kw)
    return await i.response.send_message(content, **kw)


# ====================================================================== #
# buttons (persistent - they keep working after restarts)                #
# ====================================================================== #

BUTTON_TEMPLATE = (
    r"(?:verify:go|panel:purchase|buy:(?:product|bundle)|product:buy:\d+|ticket:(?:close|confirm|delete))"
)


class Act(discord.ui.DynamicItem[discord.ui.Button], template=BUTTON_TEMPLATE):
    def __init__(self, custom_id: str, label: Optional[str] = None,
                 style: discord.ButtonStyle = discord.ButtonStyle.secondary,
                 emoji: Optional[discord.PartialEmoji] = None):
        super().__init__(discord.ui.Button(custom_id=custom_id, label=label, style=style, emoji=emoji))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(item.custom_id)

    async def callback(self, interaction: discord.Interaction):
        await route(interaction, self.item.custom_id)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        await handle_error(interaction, error)


def btn(guild, custom_id: str, label: str, style: discord.ButtonStyle, emoji_key: Optional[str] = None) -> Act:
    emoji = for_component(guild, S(emoji_key)) if emoji_key else None
    return Act(custom_id, label, style, emoji)


def view_of(*items) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    for it in items:
        v.add_item(it)
    return v


async def handle_error(i: discord.Interaction, error: Exception):
    if isinstance(error, (app_commands.CommandInvokeError,)):
        error = error.original
    if isinstance(error, UserError):
        msg = f"❌ {error}"
    elif isinstance(error, discord.Forbidden):
        msg = "❌ I'm missing permissions (check my role position and Manage Roles / Manage Channels)."
    elif isinstance(error, app_commands.MissingPermissions):
        msg = "❌ You don't have permission to use this."
    else:
        log.exception("Unhandled error", exc_info=error)
        msg = "❌ Something went wrong. Check the bot console."
    try:
        await reply(i, msg)
    except discord.HTTPException:
        pass


# ====================================================================== #
# embeds / messages                                                      #
# ====================================================================== #

def verify_message(guild):
    e = with_image(
        discord.Embed(color=color(), title=T(guild, "verify_title"), description=T(guild, "verify_description")),
        S("verify_image"),
    )
    return e, view_of(btn(guild, "verify:go", S("verify_button"), discord.ButtonStyle.success, "emoji_verify"))


def panel_message(guild):
    pays = "  ".join(f"{resolve_text(guild, p['emoji'])} {p['label']}" for p in db.payments())
    e = with_image(
        discord.Embed(color=color(), title=T(guild, "panel_title"), description=T(guild, "panel_description")),
        S("panel_image"),
    )
    e.add_field(name=T(guild, "panel_payment_field"), value=pays or "—", inline=False)
    return e, view_of(btn(guild, "panel:purchase", S("panel_button"), discord.ButtonStyle.primary, "emoji_purchase"))


def product_message(guild, p: dict):
    e = with_image(
        discord.Embed(color=color(), title=f"{product_emoji(guild, p)} {p['name']}", description=p["description"]),
        p.get("image"),
    )
    e.set_footer(text=S("brand_name"))
    if p.get("price"):
        e.add_field(name=S("product_field_price"), value=p["price"])
    e.add_field(name=S("product_field_type"), value="Bundle" if p["type"] == "bundle" else "Product")
    v = view_of(btn(guild, f"product:buy:{p['id']}", S("product_button"), discord.ButtonStyle.primary, "emoji_ticket"))
    return e, v


# ====================================================================== #
# order form (modal with dropdowns)                                      #
# ====================================================================== #

class OrderModal(discord.ui.Modal):
    def __init__(self, guild: discord.Guild, type_: str, preset: Optional[str]):
        super().__init__(title=cut(T(guild, "modal_title"), 45))
        self.type_ = type_
        self.preset = preset
        self.product_select: Optional[discord.ui.Select] = None

        if not preset:
            options = [
                discord.SelectOption(
                    label=cut(p["name"], 100),
                    value=p["id"],
                    emoji=for_component(guild, p.get("emoji") or S("emoji_default_product")),
                )
                for p in db.data["products"].values()
                if p["type"] == type_
            ][:25]
            self.product_select = discord.ui.Select(
                placeholder=cut(T(guild, "modal_product_placeholder"), 150), options=options
            )
            self.add_item(discord.ui.Label(
                text=cut(T(guild, "modal_product_label"), 45),
                description=cut(T(guild, "modal_product_hint"), 100),
                component=self.product_select,
            ))

        self.pay_select = discord.ui.Select(
            placeholder=cut(T(guild, "modal_payment_placeholder"), 150),
            options=[
                discord.SelectOption(label=cut(p["label"], 100), value=p["id"], emoji=for_component(guild, p["emoji"]))
                for p in db.payments()
            ][:25],
        )
        self.add_item(discord.ui.Label(
            text=cut(T(guild, "modal_payment_label"), 45),
            description=cut(T(guild, "modal_payment_hint"), 100),
            component=self.pay_select,
        ))

        self.promo = discord.ui.TextInput(
            placeholder=cut(T(guild, "modal_promo_placeholder"), 100), required=False, max_length=50
        )
        self.add_item(discord.ui.Label(
            text=cut(T(guild, "modal_promo_label"), 45),
            description=cut(T(guild, "modal_promo_hint"), 100),
            component=self.promo,
        ))

    async def on_submit(self, interaction: discord.Interaction):
        product_id = self.preset or self.product_select.values[0]
        await handle_order(interaction, product_id, self.pay_select.values[0], (self.promo.value or "").strip().upper())

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        await handle_error(interaction, error)


# ====================================================================== #
# tickets                                                                #
# ====================================================================== #

async def handle_order(i: discord.Interaction, product_id: str, pay_id: str, promo: str):
    p = db.data["products"].get(product_id)
    pay = next((x for x in db.payments() if x["id"] == pay_id), None)
    if not p or not pay:
        raise UserError("That product or payment method no longer exists.")
    if promo and promo not in db.data["promos"]:
        raise UserError(f"The promo code `{promo}` is not valid.")

    await i.response.defer(ephemeral=True, thinking=True)
    channel = await create_ticket(i, p, pay, promo or None)
    await i.edit_original_response(content=T(
        i.guild, "ticket_ready", emoji=resolve_text(i.guild, S("emoji_ready")), channel=channel.mention
    ))


async def create_ticket(i: discord.Interaction, p: dict, pay: dict, promo: Optional[str]) -> discord.TextChannel:
    guild = i.guild
    category = get_channel_id("ticket_category", guild)
    if not isinstance(category, discord.CategoryChannel):
        raise UserError("No ticket category is configured. An admin must run `/settings set key:ticket_category`.")

    max_open = int(S("max_open_tickets")) if S("max_open_tickets").isdigit() else 0
    if max_open:
        open_count = sum(1 for t in db.data["tickets"].values()
                         if t["owner"] == i.user.id and t["status"] == "open")
        if open_count >= max_open:
            raise UserError(f"You already have {open_count} open ticket(s). Please close one first.")

    db.data["counter"] += 1
    num = f"{db.data['counter']:04d}"
    name = f"ticket-{num}"

    member_perms = discord.PermissionOverwrite(
        view_channel=True, send_messages=True, read_message_history=True, attach_files=True, embed_links=True
    )
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        i.user: member_perms,
        guild.me: discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True, embed_links=True,
            manage_channels=True, manage_permissions=True,
        ),
    }
    staff_role = guild.get_role(int(S("staff_role"))) if S("staff_role").isdigit() else None
    if staff_role:
        overwrites[staff_role] = member_perms

    channel = await guild.create_text_channel(
        name=name, category=category, overwrites=overwrites,
        topic=cut(f"Order {name} • {i.user} • {p['name']}", 1024),
    )
    db.data["tickets"][str(channel.id)] = {"num": num, "owner": i.user.id, "product_id": p["id"], "status": "open"}
    db.save()

    price = p.get("prices", {}).get(pay["id"]) or p.get("price") or "—"
    link = p.get("links", {}).get(pay["id"]) or p.get("link") or "—"
    details = p.get("details") or S("payment_details")

    e = with_image(discord.Embed(
        color=color(),
        title=f"{product_emoji(guild, p)} {p['name']}",
        description=T(guild, "ticket_thanks", user=i.user.mention, ticket=name, product=p["name"]),
    ), p.get("image"))
    e.add_field(name=T(guild, "ticket_field_payment"), value=f"{resolve_text(guild, pay['emoji'])} {pay['label']}", inline=False)
    e.add_field(name=T(guild, "ticket_field_price"), value=str(price), inline=False)
    e.add_field(name=T(guild, "ticket_field_link"), value=str(link), inline=False)
    e.add_field(name=T(guild, "ticket_field_details"), value=resolve_text(guild, details), inline=False)
    if promo:
        e.add_field(name=T(guild, "ticket_field_promo"),
                    value=f"`{promo}` ({db.data['promos'][promo]}% off)", inline=False)
    e.set_footer(text=f"{S('brand_name')} • {name}")

    ping = i.user.mention + (f" {staff_role.mention}" if staff_role else "")
    await channel.send(
        content=ping, embed=e,
        view=view_of(btn(guild, "ticket:close", S("close_button"), discord.ButtonStyle.secondary, "emoji_close")),
        allowed_mentions=discord.AllowedMentions(users=True, roles=True),
    )
    return channel


async def close_ticket(i: discord.Interaction):
    t = db.data["tickets"].get(str(i.channel_id))
    if not t:
        raise UserError("This is not a ticket.")
    if i.user.id != t["owner"] and not is_staff(i.user):
        raise UserError("Only the ticket owner or staff can close this ticket.")
    if t["status"] != "open":
        raise UserError("This ticket is already closed.")
    e = discord.Embed(color=color(), title=T(i.guild, "close_title"), description=T(i.guild, "close_description"))
    e.set_footer(text=S("brand_name"))
    await i.response.send_message(
        embed=e, ephemeral=True,
        view=view_of(btn(i.guild, "ticket:confirm", S("close_confirm_button"),
                         discord.ButtonStyle.danger, "emoji_confirm_close")),
    )


async def confirm_close(i: discord.Interaction):
    t = db.data["tickets"].get(str(i.channel_id))
    if not t or t["status"] != "open":
        return await i.response.edit_message(content="This ticket is already closed.", embed=None, view=None)
    if i.user.id != t["owner"] and not is_staff(i.user):
        raise UserError("Only the ticket owner or staff can close this ticket.")

    await i.response.edit_message(content=T(i.guild, "close_done"), embed=None, view=None)
    t["status"] = "closed"
    db.save()

    ch = i.channel
    await ch.set_permissions(discord.Object(id=t["owner"]), view_channel=False, send_messages=False)
    kw = {"name": f"closed-{t['num']}"}
    closed_cat = get_channel_id("closed_category", i.guild)
    if isinstance(closed_cat, discord.CategoryChannel):
        kw["category"] = closed_cat
    try:
        await ch.edit(**kw)
    except discord.HTTPException as ex:
        log.warning("rename/move failed: %s", ex)
    await ch.send(
        embed=discord.Embed(color=discord.Colour(0x6B7280),
                            description=T(i.guild, "closed_notice", user=i.user.mention, ticket=ch.name)),
        view=view_of(btn(i.guild, "ticket:delete", S("delete_button"), discord.ButtonStyle.danger, "emoji_delete")),
    )


async def delete_ticket(i: discord.Interaction):
    if not is_staff(i.user):
        raise UserError("Staff only.")
    await i.response.send_message("Deleting this channel in 5 seconds…", ephemeral=True)
    await asyncio.sleep(5)
    db.data["tickets"].pop(str(i.channel_id), None)
    db.save()
    try:
        await i.channel.delete()
    except discord.HTTPException:
        pass


# ====================================================================== #
# verify                                                                 #
# ====================================================================== #

async def verify_button(i: discord.Interaction):
    ve, un = S("verified_role"), S("unverified_role")
    verified = i.guild.get_role(int(ve)) if ve.isdigit() else None
    if not verified:
        raise UserError("Verification is not set up yet.")
    if verified in i.user.roles:
        return await reply(i, T(i.guild, "verify_already"))
    await i.user.add_roles(verified, reason="Verified via bot")
    unverified = i.guild.get_role(int(un)) if un.isdigit() else None
    if unverified and unverified in i.user.roles:
        await i.user.remove_roles(unverified, reason="Verified via bot")
    await reply(i, T(i.guild, "verify_success", user=i.user.mention))


# ====================================================================== #
# button router                                                          #
# ====================================================================== #

async def route(i: discord.Interaction, cid: str):
    if cid == "verify:go":
        return await verify_button(i)
    if cid == "panel:purchase":
        e = discord.Embed(color=color(), title=T(i.guild, "choose_title"), description=T(i.guild, "choose_description"))
        e.set_footer(text=S("brand_name"))
        return await i.response.send_message(embed=e, ephemeral=True, view=view_of(
            btn(i.guild, "buy:product", S("choose_products_button"), discord.ButtonStyle.primary, "emoji_products"),
            btn(i.guild, "buy:bundle", S("choose_bundles_button"), discord.ButtonStyle.primary, "emoji_bundles"),
        ))
    if cid in ("buy:product", "buy:bundle"):
        type_ = cid.split(":")[1]
        if not any(p["type"] == type_ for p in db.data["products"].values()):
            raise UserError(f"No {type_}s are available yet. Check back soon!")
        return await i.response.send_modal(OrderModal(i.guild, type_, None))
    if cid.startswith("product:buy:"):
        p = db.data["products"].get(cid.split(":")[2])
        if not p:
            raise UserError("This product is no longer available.")
        return await i.response.send_modal(OrderModal(i.guild, p["type"], p["id"]))
    if cid == "ticket:close":
        return await close_ticket(i)
    if cid == "ticket:confirm":
        return await confirm_close(i)
    if cid == "ticket:delete":
        return await delete_ticket(i)


# ====================================================================== #
# bot                                                                    #
# ====================================================================== #

class MarketBot(discord.Client):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True  # privileged: enable "Server Members Intent" in the dev portal
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        self.add_dynamic_items(Act)
        gid = os.getenv("GUILD_ID")
        if gid:
            guild = discord.Object(id=int(gid))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()
        log.info("Slash commands synced.")


bot = MarketBot()
tree = bot.tree


@tree.error
async def on_tree_error(i: discord.Interaction, error: app_commands.AppCommandError):
    await handle_error(i, error)


@bot.event
async def on_ready():
    log.info("Logged in as %s", bot.user)


# ---------------------------- welcomer ------------------------------- #

@bot.event
async def on_member_join(m: discord.Member):
    if m.bot:
        return
    un = S("unverified_role")
    role = m.guild.get_role(int(un)) if un.isdigit() else None
    if role:
        try:
            await m.add_roles(role, reason="Unverified on join")
        except discord.HTTPException as ex:
            log.warning("unverified role failed: %s", ex)
    ch = get_channel_id("welcome_channel", m.guild)
    if not isinstance(ch, discord.TextChannel):
        return
    vars_ = {"user": m.mention, "username": m.name, "count": m.guild.member_count}
    e = with_image(discord.Embed(
        color=color(),
        title=T(m.guild, "welcome_title", **vars_),
        description=T(m.guild, "welcome_message", **vars_),
    ), S("welcome_image"))
    e.set_thumbnail(url=m.display_avatar.url)
    try:
        await ch.send(content=m.mention, embed=e)
    except discord.HTTPException:
        pass


# ====================================================================== #
# slash commands                                                         #
# ====================================================================== #

ADMIN = dict(administrator=True)


# ---- /verify --------------------------------------------------------- #

@tree.command(name="verify", description="Set the verification roles and post the verify panel")
@app_commands.guild_only()
@app_commands.default_permissions(**ADMIN)
@app_commands.describe(unverified_role="Role new members get (removed on verify)",
                       verified_role="Role given after verifying",
                       channel="Where to post the panel (default: here)")
async def verify_cmd(i: discord.Interaction, unverified_role: Optional[discord.Role] = None,
                     verified_role: Optional[discord.Role] = None,
                     channel: Optional[discord.TextChannel] = None):
    if unverified_role:
        db.data["settings"]["unverified_role"] = str(unverified_role.id)
    if verified_role:
        db.data["settings"]["verified_role"] = str(verified_role.id)
    db.save()
    if not S("verified_role"):
        raise UserError("Set at least the `verified_role` (run `/verify` with the role options).")
    target = channel or i.channel
    e, v = verify_message(i.guild)
    await target.send(embed=e, view=v)
    un = f"<@&{S('unverified_role')}>" if S("unverified_role") else "*none*"
    await reply(i, f"✅ Verify panel posted in {target.mention}.\nUnverified: {un} → Verified: <@&{S('verified_role')}>",
                allowed_mentions=discord.AllowedMentions.none())


# ---- /panel ---------------------------------------------------------- #

@tree.command(name="panel", description="Post the purchase panel (Purchase button)")
@app_commands.guild_only()
@app_commands.default_permissions(**ADMIN)
@app_commands.describe(channel="Where to post it (default: here)")
async def panel_cmd(i: discord.Interaction, channel: Optional[discord.TextChannel] = None):
    target = channel or i.channel
    e, v = panel_message(i.guild)
    await target.send(embed=e, view=v)
    await reply(i, f"✅ Panel posted in {target.mention}.")


# ---- autocompletes --------------------------------------------------- #

def _filter(items: list, current: str):
    q = current.lower()
    return [app_commands.Choice(name=cut(n, 100), value=v) for n, v in items if q in n.lower()][:25]


async def ac_category(i: discord.Interaction, current: str):
    items = []
    for n in (1, 2, 3):
        cid = S(f"category_{n}")
        if cid:
            ch = i.guild.get_channel(int(cid)) if cid.isdigit() else None
            items.append((f"{n}. {ch.name if ch else cid}", cid))
    return _filter(items, current)


async def ac_product(i: discord.Interaction, current: str):
    return _filter([(f"{p['id']}. {p['name']}", p["id"]) for p in db.data["products"].values()], current)


async def ac_payment(i: discord.Interaction, current: str):
    return _filter([(f"{p['label']} ({p['id']})", p["id"]) for p in db.payments()], current)


async def ac_key(i: discord.Interaction, current: str):
    return _filter([(f"{k} — {v['desc']}", k) for k, v in SETTINGS.items()], current)


# ---- /product -------------------------------------------------------- #

product = app_commands.Group(name="product", description="Create and manage products",
                             guild_only=True, default_permissions=discord.Permissions(**ADMIN))


async def make_product_channel(guild: discord.Guild, p: dict, category: discord.CategoryChannel):
    emoji = p.get("emoji") or S("emoji_default_product")
    prefix = resolve_text(guild, emoji) + S("product_channel_separator") if is_unicode(guild, emoji) else ""
    channel = await guild.create_text_channel(
        name=f"{prefix}{slug(p['name'])}", category=category,
        overwrites={guild.default_role: discord.PermissionOverwrite(
            send_messages=False, add_reactions=False, create_public_threads=False)},
    )
    e, v = product_message(guild, p)
    msg = await channel.send(embed=e, view=v)
    p["channel_id"], p["message_id"] = channel.id, msg.id
    return channel


@product.command(name="create", description="Create a product channel with an embed and a ticket button")
@app_commands.describe(name="Product name", category="Category for the channel", description="Embed description",
                       type_="Product or bundle (default: product)", price="Default price text, e.g. 7,500 Robux",
                       link="Default payment link", details="Payment details (overrides the default text)",
                       image="Image URL (https://...)", emoji="Emoji or :shortcode:")
@app_commands.rename(type_="type")
@app_commands.choices(type_=[app_commands.Choice(name="Product", value="product"),
                             app_commands.Choice(name="Bundle", value="bundle")])
@app_commands.autocomplete(category=ac_category)
async def product_create(i: discord.Interaction, name: str, category: str, description: str,
                         type_: Optional[str] = "product", price: Optional[str] = None,
                         link: Optional[str] = None, details: Optional[str] = None,
                         image: Optional[str] = None, emoji: Optional[str] = None):
    allowed = [S(f"category_{n}") for n in (1, 2, 3) if S(f"category_{n}")]
    if category not in allowed:
        raise UserError("Pick one of the configured categories (set them with `/settings set key:category_1`).")
    cat = i.guild.get_channel(int(category))
    if not isinstance(cat, discord.CategoryChannel):
        raise UserError("That category no longer exists.")
    if image and not is_url(image):
        raise UserError("Image must be an https:// URL.")

    await i.response.defer(ephemeral=True)
    pid = str(db.data["next_product_id"])
    db.data["next_product_id"] += 1
    p = {"id": pid, "name": name, "description": description, "type": type_ or "product",
         "price": price or "", "link": link or "", "details": details or "", "image": image or "",
         "emoji": emoji or "", "prices": {}, "links": {}}
    ch = await make_product_channel(i.guild, p, cat)
    db.data["products"][pid] = p
    db.save()
    await i.followup.send(f"✅ Product **{name}** created in {ch.mention}.", ephemeral=True)


@product.command(name="edit", description="Edit a product (leave options empty to keep them; 'none' clears)")
@app_commands.describe(product="Product", name="New name", description="New description", price="New price text",
                       link="New payment link", details="New payment details", image="New image URL",
                       emoji="New emoji or :shortcode:", payment="Apply price/link only to this payment method")
@app_commands.autocomplete(product=ac_product, payment=ac_payment)
async def product_edit(i: discord.Interaction, product: str, name: Optional[str] = None,
                       description: Optional[str] = None, price: Optional[str] = None,
                       link: Optional[str] = None, details: Optional[str] = None,
                       image: Optional[str] = None, emoji: Optional[str] = None,
                       payment: Optional[str] = None):
    p = db.data["products"].get(product)
    if not p:
        raise UserError("Product not found.")
    if payment and not any(x["id"] == payment for x in db.payments()):
        raise UserError("Unknown payment method.")
    image = norm(image)
    if image and not is_url(image):
        raise UserError("Image must be an https:// URL (or `none`).")

    await i.response.defer(ephemeral=True)
    renamed = name is not None or emoji is not None
    for key, val in (("name", name), ("description", description), ("details", norm(details)),
                     ("emoji", norm(emoji)), ("image", image)):
        if val is not None:
            p[key] = val
    price, link = norm(price), norm(link)
    if payment:
        p.setdefault("prices", {})
        p.setdefault("links", {})
        if price is not None:
            p["prices"][payment] = price
        if link is not None:
            p["links"][payment] = link
    else:
        if price is not None:
            p["price"] = price
        if link is not None:
            p["link"] = link

    ch = i.guild.get_channel(p.get("channel_id", 0))
    if isinstance(ch, discord.TextChannel):
        e, v = product_message(i.guild, p)
        try:
            msg = await ch.fetch_message(p["message_id"])
            await msg.edit(embed=e, view=v)
        except (discord.NotFound, KeyError):
            p["message_id"] = (await ch.send(embed=e, view=v)).id
        if renamed:
            emo = p.get("emoji") or S("emoji_default_product")
            prefix = resolve_text(i.guild, emo) + S("product_channel_separator") if is_unicode(i.guild, emo) else ""
            try:
                await ch.edit(name=f"{prefix}{slug(p['name'])}")
            except discord.HTTPException:
                pass
    db.save()
    await i.followup.send(f"✅ Updated **{p['name']}**.", ephemeral=True)


@product.command(name="delete", description="Delete a product and its channel")
@app_commands.describe(product="Product")
@app_commands.autocomplete(product=ac_product)
async def product_delete(i: discord.Interaction, product: str):
    p = db.data["products"].get(product)
    if not p:
        raise UserError("Product not found.")
    await i.response.defer(ephemeral=True)
    ch = i.guild.get_channel(p.get("channel_id", 0))
    if ch:
        try:
            await ch.delete()
        except discord.HTTPException:
            pass
    del db.data["products"][product]
    db.save()
    await i.followup.send(f"🗑️ Deleted **{p['name']}**.", ephemeral=True)


@product.command(name="list", description="List all products")
async def product_list(i: discord.Interaction):
    if not db.data["products"]:
        return await reply(i, "No products yet. Use `/product create`.")
    lines = [f"**{p['id']}.** {product_emoji(i.guild, p)} {p['name']} — {p['type']}"
             f"{' — ' + p['price'] if p.get('price') else ''}"
             f"{' — <#' + str(p['channel_id']) + '>' if p.get('channel_id') else ''}"
             for p in db.data["products"].values()]
    await reply(i, cut("\n".join(lines), 2000))


tree.add_command(product)


# ---- /payment -------------------------------------------------------- #

payment = app_commands.Group(name="payment", description="Manage payment methods",
                             guild_only=True, default_permissions=discord.Permissions(**ADMIN))


def _mutable_payments() -> list:
    if db.data["payments"] is None:
        db.data["payments"] = db.payments()
    return db.data["payments"]


@payment.command(name="add", description="Add or update a payment method")
@app_commands.describe(id="Short id, e.g. robux", label="Display name", emoji="Emoji or :shortcode:")
async def payment_add(i: discord.Interaction, id: str, label: str, emoji: Optional[str] = ""):
    lst = _mutable_payments()
    pid = re.sub(r"[^a-z0-9_-]", "", id.lower())
    if not pid:
        raise UserError("Invalid id.")
    entry = {"id": pid, "label": label, "emoji": emoji or ""}
    for n, p in enumerate(lst):
        if p["id"] == pid:
            lst[n] = entry
            break
    else:
        if len(lst) >= 25:
            raise UserError("Max 25 payment methods.")
        lst.append(entry)
    db.save()
    await reply(i, f"✅ Saved {resolve_text(i.guild, entry['emoji'])} **{label}**.")


@payment.command(name="remove", description="Remove a payment method")
@app_commands.describe(id="Payment")
@app_commands.autocomplete(id=ac_payment)
async def payment_remove(i: discord.Interaction, id: str):
    db.data["payments"] = [p for p in _mutable_payments() if p["id"] != id]
    db.save()
    await reply(i, f"🗑️ Removed `{id}`.")


@payment.command(name="list", description="List payment methods")
async def payment_list(i: discord.Interaction):
    await reply(i, "\n".join(f"`{p['id']}` {resolve_text(i.guild, p['emoji'])} {p['label']}"
                             for p in db.payments()) or "None")


tree.add_command(payment)


# ---- /promo ---------------------------------------------------------- #

promo = app_commands.Group(name="promo", description="Manage promo codes",
                           guild_only=True, default_permissions=discord.Permissions(**ADMIN))


@promo.command(name="add", description="Add or update a promo code")
@app_commands.describe(code="Code", percent="Discount percent")
async def promo_add(i: discord.Interaction, code: str, percent: app_commands.Range[int, 1, 100]):
    db.data["promos"][code.strip().upper()] = percent
    db.save()
    await reply(i, f"✅ `{code.strip().upper()}` = {percent}% off.")


@promo.command(name="remove", description="Remove a promo code")
@app_commands.describe(code="Code")
async def promo_remove(i: discord.Interaction, code: str):
    db.data["promos"].pop(code.strip().upper(), None)
    db.save()
    await reply(i, f"🗑️ Removed `{code.strip().upper()}`.")


@promo.command(name="list", description="List promo codes")
async def promo_list(i: discord.Interaction):
    await reply(i, "\n".join(f"`{c}` — {p}%" for c, p in db.data["promos"].items()) or "No promo codes.")


tree.add_command(promo)


# ---- /settings ------------------------------------------------------- #

settings = app_commands.Group(name="settings", description="View and edit every bot variable",
                              guild_only=True, default_permissions=discord.Permissions(**ADMIN))


def parse_setting(key: str, raw: str) -> str:
    t = SETTINGS[key]["type"]
    v = raw.strip()
    if t == "id":
        if v.lower() == "none" or not v:
            return ""
        digits = re.sub(r"\D", "", v)
        if not re.fullmatch(r"\d{15,25}", digits):
            raise UserError("Give a role/channel mention or a numeric ID (or `none` to clear).")
        return digits
    if t == "color":
        if not re.fullmatch(r"#?[0-9a-fA-F]{6}", v):
            raise UserError("Color must be hex like #7C3AED.")
        return "#" + v.lstrip("#").upper()
    return "" if v.lower() == "none" else v


def render_setting(key: str) -> str:
    v = S(key)
    if not v:
        return "*(empty)*"
    if SETTINGS[key]["type"] == "id":
        return f"`{v}`"
    return "`" + cut(v.replace("`", "'").replace("\n", " "), 80) + "`"


@settings.command(name="view", description="Show all variables and their values")
async def settings_view(i: discord.Interaction):
    lines = [f"**{k}** — {render_setting(k)}\n-# {d['desc']}" for k, d in SETTINGS.items()]
    chunks, cur = [], ""
    for line in lines:
        if len(cur) + len(line) + 1 > 3800:
            chunks.append(cur)
            cur = ""
        cur += ("\n" if cur else "") + line
    chunks.append(cur)
    embeds = [discord.Embed(color=color(), description=c, title="Bot variables" if n == 0 else None)
              for n, c in enumerate(chunks)]
    for n in range(0, len(embeds), 3):
        await reply(i, embeds=embeds[n:n + 3])


@settings.command(name="set", description="Change a variable")
@app_commands.describe(key="Variable", value="New value (role/channel: mention or ID; emoji: 🛒 or :name:)")
@app_commands.autocomplete(key=ac_key)
async def settings_set(i: discord.Interaction, key: str, value: str):
    if key not in SETTINGS:
        raise UserError("Unknown variable. Use the autocomplete list.")
    db.data["settings"][key] = parse_setting(key, value)
    db.save()
    preview = f" → {resolve_text(i.guild, S(key))}" if SETTINGS[key]["type"] == "emoji" else ""
    await reply(i, f"✅ `{key}` updated{preview}")


@settings.command(name="reset", description="Reset a variable to its default")
@app_commands.describe(key="Variable")
@app_commands.autocomplete(key=ac_key)
async def settings_reset(i: discord.Interaction, key: str):
    if key not in SETTINGS:
        raise UserError("Unknown variable. Use the autocomplete list.")
    db.data["settings"].pop(key, None)
    db.save()
    await reply(i, f"↩️ `{key}` reset to default.")


tree.add_command(settings)


# ====================================================================== #

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise SystemExit("Missing DISCORD_TOKEN environment variable. Set it in your host panel (or your shell).")
    bot.run(token, log_handler=None)
