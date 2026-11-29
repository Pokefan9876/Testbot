import asyncio
import io
import re

import discord
from discord import app_commands
from discord.ext import commands

from utils import GUILD_ID

TICKET_CATEGORY_ID = 1575928214054764614
TRANSCRIPTS_CHANNEL_ID = 1575928644709257287
PRODUCT_CATEGORY_IDS = (
    1575547969825144963,
    1575548051001581708,
    1575548097713672316,
)
OWNER_ROLE_ID = 1575426579629342863
CUSTOMER_ROLE_ID = 1575427342095097908
PURCHASE_LOG_CHANNEL_ID = 1575547818385350756
STAFF_ROLE_IDS: tuple[int, ...] = (OWNER_ROLE_ID,)  # who can see and close tickets

# EDIT THIS: (name, emoji). Emoji can be ":server_emoji_name:" or a normal emoji.
# 1 to 25 entries, with unique names.
PAYMENT_METHODS = (
    ("UPI", "📱"),
    ("PayPal", "💳"),
    ("Crypto", "🪙"),
)

ORDER_RE = re.compile(r"^order-(\d+)$")
TOPIC_RE = re.compile(r"buyer:(\d+) product:(\d+)")


def resolve_emoji(guild: discord.Guild, text: str):
    """Accepts <:name:id>, :name: or a normal emoji. Returns None if unusable."""
    text = text.strip()
    partial = discord.PartialEmoji.from_str(text)
    if partial.id:
        return guild.get_emoji(partial.id)

    custom = discord.utils.get(guild.emojis, name=text.strip(":"))
    if custom:
        return custom

    # Plain ASCII text isn't a unicode emoji. Discord validates the rest on send.
    return None if text.isascii() else partial


def payment_emoji(guild: discord.Guild, name: str):
    for method, emoji in PAYMENT_METHODS:
        if method == name:
            return resolve_emoji(guild, emoji)
    return None


PAYMENT_CHOICES = [app_commands.Choice(name=n, value=n) for n, _ in PAYMENT_METHODS]


def get_buyer_id(channel: discord.TextChannel):
    match = TOPIC_RE.search(channel.topic or "")
    return int(match.group(1)) if match else None


def is_owner(member: discord.Member) -> bool:
    return member.id == member.guild.owner_id or any(
        role.id == OWNER_ROLE_ID for role in member.roles
    )


def is_staff(member: discord.Member) -> bool:
    return (
        is_owner(member)
        or member.guild_permissions.administrator
        or any(role.id in STAFF_ROLE_IDS for role in member.roles)
    )


async def get_order_details(channel: discord.TextChannel):
    """Reads the order back from the bot's first message in the ticket."""
    async for message in channel.history(limit=10, oldest_first=True):
        if message.author.id != channel.guild.me.id:
            continue
        for embed in message.embeds:
            if embed.title == channel.name:
                fields = {field.name: field.value for field in embed.fields}
                if "Product" in fields:
                    return fields
    return None


async def already_logged(log_channel: discord.TextChannel, order: str) -> bool:
    async for message in log_channel.history(limit=1000):
        if message.author.id == log_channel.guild.me.id and any(
            embed.footer.text == order for embed in message.embeds
        ):
            return True
    return False


def ticket_check(channel) -> bool:
    return (
        isinstance(channel, discord.TextChannel)
        and channel.category_id == TICKET_CATEGORY_ID
        and ORDER_RE.match(channel.name) is not None
        and get_buyer_id(channel) is not None
    )


async def next_order_number(guild: discord.Guild, log_channel: discord.TextChannel) -> int:
    """No database: reads open ticket names and the bot's own logs in Discord."""
    numbers = [0]

    for channel in guild.text_channels:
        if match := ORDER_RE.match(channel.name):
            numbers.append(int(match.group(1)))

    async for message in log_channel.history(limit=500):
        if message.author.id != guild.me.id:
            continue
        for embed in message.embeds:
            if match := ORDER_RE.match(embed.footer.text or ""):
                numbers.append(int(match.group(1)))

    return max(numbers) + 1


async def build_transcript(channel: discord.TextChannel) -> discord.File:
    lines = [f"Transcript of #{channel.name}", ""]

    async for message in channel.history(limit=None, oldest_first=True):
        time = message.created_at.strftime("%Y-%m-%d %H:%M UTC")
        lines.append(f"[{time}] {message.author} ({message.author.id}): {message.clean_content}")
        for embed in message.embeds:
            text = " | ".join(filter(None, (embed.title, embed.description)))
            lines.append(f"    [embed] {text}")
        for attachment in message.attachments:
            lines.append(f"    [attachment] {attachment.filename}: {attachment.url}")

    data = io.BytesIO("\n".join(lines).encode("utf-8"))
    return discord.File(data, filename=f"{channel.name}.txt")


class ConfirmCloseView(discord.ui.View):
    def __init__(self, cog: "Tickets"):
        super().__init__(timeout=30)
        self.cog = cog

    @discord.ui.button(label="Confirm close", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.close_ticket(interaction)


class CloseView(discord.ui.View):
    """Persistent: keeps working after a restart."""

    def __init__(self, cog: "Tickets", payment: str | None = None, emoji=None):
        super().__init__(timeout=None)
        self.cog = cog
        if payment:
            # Display only: shows the chosen method with its emoji
            self.add_item(
                discord.ui.Button(
                    label=payment, emoji=emoji, disabled=True, custom_id="ticket:payment"
                )
            )

    @discord.ui.button(
        label="Close", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="ticket:close"
    )
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not (is_staff(interaction.user) or interaction.user.id == get_buyer_id(interaction.channel)):
            return await interaction.response.send_message(
                "You can't close this ticket.", ephemeral=True
            )
        await interaction.response.send_message(
            "Close this ticket? The channel will be deleted.",
            view=ConfirmCloseView(self.cog),
            ephemeral=True,
        )


class OrderView(discord.ui.View):
    """Persistent: one handler serves every product message."""

    def __init__(self, cog: "Tickets", emoji=None):
        super().__init__(timeout=None)
        self.cog = cog
        if emoji:
            self.order.emoji = emoji

    @discord.ui.button(label="Order", style=discord.ButtonStyle.success, custom_id="ticket:order")
    async def order(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.open_ticket(interaction)


class ProductModal(discord.ui.Modal, title="New product"):
    description = discord.ui.TextInput(
        label="Embed description",
        style=discord.TextStyle.paragraph,
        max_length=4000,
    )

    def __init__(self, cog: "Tickets", emoji, name: str, category_id: int):
        super().__init__()
        self.cog = cog
        self.emoji = emoji
        self.product_name = name
        self.category_id = category_id

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)

        category = interaction.guild.get_channel(self.category_id)
        if not isinstance(category, discord.CategoryChannel):
            return await interaction.followup.send("⚠️ That category wasn't found.", ephemeral=True)

        slug = re.sub(r"[^\w]+", "-", self.product_name.lower()).strip("-") or "product"
        # Channel names can't contain custom emojis, only unicode ones.
        if not self.emoji.id:
            slug = f"{self.emoji.name}・{slug}"

        # No emoji in the embed: it only goes on the button
        embed = discord.Embed(title=self.product_name, description=self.description.value)

        channel = None
        try:
            # No overwrites passed, so it syncs with the category's permissions.
            channel = await category.create_text_channel(slug[:100], reason="New product")
            await channel.send(embed=embed, view=OrderView(self.cog, self.emoji))
        except discord.HTTPException as e:
            print(f"Failed to create product: {e}")
            if channel:
                try:
                    await channel.delete(reason="Product setup failed")
                except discord.HTTPException:
                    pass
            return await interaction.followup.send(
                "⚠️ Couldn't create the product. Check the emoji, my permissions, "
                "and that the category has room.",
                ephemeral=True,
            )

        await interaction.followup.send(f"✅ Product created: {channel.mention}", ephemeral=True)


class EmojiPickerView(discord.ui.View):
    """Dropdown of server emojis, 25 per page (Discord's limit)."""

    PER_PAGE = 25

    def __init__(self, cog: "Tickets", emojis: list, name: str, category_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.emojis = emojis
        self.product_name = name
        self.category_id = category_id
        self.page = 0
        self.pages = (len(emojis) - 1) // self.PER_PAGE + 1
        self.refresh()

    def refresh(self):
        start = self.page * self.PER_PAGE
        self.pick.options = [
            discord.SelectOption(label=e.name, value=str(e.id), emoji=e)
            for e in self.emojis[start : start + self.PER_PAGE]
        ]
        self.pick.placeholder = f"Choose an emoji (page {self.page + 1}/{self.pages})"
        self.previous.disabled = self.page == 0
        self.next.disabled = self.page >= self.pages - 1

    @discord.ui.select(row=0)
    async def pick(self, interaction: discord.Interaction, select: discord.ui.Select):
        emoji = interaction.guild.get_emoji(int(select.values[0]))
        if emoji is None:
            return await interaction.response.send_message(
                "That emoji no longer exists.", ephemeral=True
            )
        # The view stays usable, so closing the popup by mistake is harmless
        await interaction.response.send_modal(
            ProductModal(self.cog, emoji, self.product_name, self.category_id)
        )

    @discord.ui.button(label="Previous", row=1)
    async def previous(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page = max(self.page - 1, 0)
        self.refresh()
        await interaction.response.edit_message(view=self)

    @discord.ui.button(label="Next", row=1)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page = min(self.page + 1, self.pages - 1)
        self.refresh()
        await interaction.response.edit_message(view=self)


class OrderModal(discord.ui.Modal, title="Order details"):
    def __init__(self, cog: "Tickets", guild: discord.Guild, product_message: discord.Message):
        super().__init__()
        self.cog = cog
        self.product_message = product_message

        self.payment = discord.ui.Select(
            placeholder="Choose a payment method",
            options=[
                discord.SelectOption(label=name, value=name, emoji=resolve_emoji(guild, emoji))
                for name, emoji in PAYMENT_METHODS
            ],
        )
        self.promo = discord.ui.TextInput(required=False, max_length=100)

        self.add_item(discord.ui.Label(text="Payment preference", component=self.payment))
        self.add_item(
            discord.ui.Label(
                text="Promo code",
                description="Leave empty if you don't have one",
                component=self.promo,
            )
        )

    async def on_submit(self, interaction: discord.Interaction):
        promo = discord.utils.escape_markdown(self.promo.value.strip()) or "None"
        await self.cog.create_ticket(
            interaction, self.product_message, self.payment.values[0], promo[:1024]
        )


class Tickets(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.open_lock = asyncio.Lock()  # stops two clicks getting the same number
        self.verify_lock = asyncio.Lock()
        self.closing: set[int] = set()

    async def cog_load(self):
        self.bot.add_view(OrderView(self))
        self.bot.add_view(CloseView(self))

    @app_commands.command(name="product", description="Add a new product")
    @app_commands.guild_only()
    @app_commands.describe(
        name="Product name, e.g. Steal an egg pack",
        category="Category for the product channel",
        standard_emoji="Optional: a normal emoji. Leave empty to pick a server emoji",
    )
    async def product(
        self,
        interaction: discord.Interaction,
        name: app_commands.Range[str, 1, 80],
        category: str,
        standard_emoji: str | None = None,
    ):
        guild = interaction.guild
        if guild.id != GUILD_ID or not is_owner(interaction.user):
            return await interaction.response.send_message(
                "Only owners can use this.", ephemeral=True
            )

        if category not in {str(i) for i in PRODUCT_CATEGORY_IDS}:
            return await interaction.response.send_message(
                "Pick a category from the list.", ephemeral=True
            )

        if standard_emoji:
            emoji = resolve_emoji(guild, standard_emoji)
            if emoji is None:
                return await interaction.response.send_message(
                    "I can't use that emoji.", ephemeral=True
                )
            return await interaction.response.send_modal(
                ProductModal(self, emoji, name, int(category))
            )

        emojis = sorted((e for e in guild.emojis if e.is_usable()), key=lambda e: e.name.lower())
        if not emojis:
            return await interaction.response.send_message(
                "I found no usable server emojis. Run the command again with `standard_emoji`.",
                ephemeral=True,
            )
        await interaction.response.send_message(
            "Pick the emoji for the Order button:",
            view=EmojiPickerView(self, emojis, name, int(category)),
            ephemeral=True,
        )

    @product.autocomplete("category")
    async def category_autocomplete(self, interaction: discord.Interaction, current: str):
        # Shows the real category names, limited to your three IDs.
        choices = []
        for category_id in PRODUCT_CATEGORY_IDS:
            category = interaction.guild.get_channel(category_id)
            if category and current.lower() in category.name.lower():
                choices.append(app_commands.Choice(name=category.name, value=str(category_id)))
        return choices

    @app_commands.command(name="invoice", description="Send your payment proof to the owners")
    @app_commands.guild_only()
    @app_commands.describe(
        payment_method="How you paid", proof="Screenshot or PDF of your payment"
    )
    @app_commands.choices(payment_method=PAYMENT_CHOICES)
    async def invoice(
        self,
        interaction: discord.Interaction,
        payment_method: app_commands.Choice[str],
        proof: discord.Attachment,
    ):
        channel = interaction.channel
        if not ticket_check(channel) or interaction.user.id != get_buyer_id(channel):
            return await interaction.response.send_message(
                "Use this inside your own order ticket.", ephemeral=True
            )

        kind = proof.content_type or ""
        if not (kind.startswith("image/") or kind == "application/pdf"):
            return await interaction.response.send_message(
                "The proof must be an image or a PDF.", ephemeral=True
            )
        if proof.size > 8 * 1024 * 1024:
            return await interaction.response.send_message(
                "The file must be 8 MB or smaller.", ephemeral=True
            )

        await interaction.response.defer(ephemeral=True, thinking=True)

        role = interaction.guild.get_role(OWNER_ROLE_ID)
        owners = [m for m in role.members if not m.bot] if role else []
        if not owners:
            return await interaction.followup.send(
                "⚠️ No owner could be found. Please tell an admin.", ephemeral=True
            )

        try:
            details = await get_order_details(channel) or {}
            data = await proof.read()
        except discord.HTTPException as e:
            print(f"Failed to read invoice for {channel.name}: {e}")
            return await interaction.followup.send(
                "⚠️ Couldn't read your file. Please try again.", ephemeral=True
            )

        user = interaction.user
        method = payment_method.value
        extension = "pdf" if kind == "application/pdf" else kind.split("/")[1].split(";")[0]
        filename = f"{channel.name}-proof.{extension}"

        embed = discord.Embed(title=f"Invoice for {channel.name}", timestamp=discord.utils.utcnow())
        embed.add_field(name="Product", value=details.get("Product", "Unknown"), inline=False)
        embed.add_field(name="Buyer", value=f"{user.mention} (`{user.id}`)", inline=False)
        embed.add_field(name="Payment method", value=method)
        embed.add_field(name="Promo code", value=details.get("Promo code", "None"))
        if kind.startswith("image/"):
            embed.set_image(url=f"attachment://{filename}")

        delivered = 0
        for owner in owners:
            view = discord.ui.View(timeout=None)
            view.add_item(
                discord.ui.Button(label="Buyer profile", url=f"https://discord.com/users/{user.id}")
            )
            view.add_item(discord.ui.Button(label="Open ticket", url=channel.jump_url))
            view.add_item(
                discord.ui.Button(
                    label=method,
                    emoji=payment_emoji(interaction.guild, method),
                    disabled=True,
                    custom_id="invoice:payment",
                )
            )
            try:
                # A file object can only be sent once, so make one per owner
                file = discord.File(io.BytesIO(data), filename=filename)
                await owner.send(embed=embed, file=file, view=view)
                delivered += 1
            except discord.HTTPException as e:
                print(f"Couldn't DM invoice to {owner}: {e}")

        if not delivered:
            return await interaction.followup.send(
                "⚠️ The invoice couldn't be delivered. Please send your proof in this ticket.",
                ephemeral=True,
            )

        await interaction.followup.send("✅ Invoice sent to the owners.", ephemeral=True)
        try:
            await channel.send(f"Invoice submitted by {user.mention}. Awaiting verification.")
        except discord.HTTPException:
            pass

    @app_commands.command(
        name="verifypurchase", description="Approve this ticket's buyer as a verified customer"
    )
    @app_commands.guild_only()
    @app_commands.describe(payment_method="Only if they paid differently from what they first chose")
    @app_commands.choices(payment_method=PAYMENT_CHOICES)
    async def verifypurchase(
        self,
        interaction: discord.Interaction,
        payment_method: app_commands.Choice[str] | None = None,
    ):
        guild = interaction.guild
        channel = interaction.channel
        if guild.id != GUILD_ID or not is_owner(interaction.user):
            return await interaction.response.send_message(
                "Only owners can use this.", ephemeral=True
            )
        if not ticket_check(channel):
            return await interaction.response.send_message(
                "Use this inside an order ticket.", ephemeral=True
            )

        await interaction.response.defer(ephemeral=True, thinking=True)

        async def reply(text: str):
            await interaction.followup.send(text, ephemeral=True)

        role = guild.get_role(CUSTOMER_ROLE_ID)
        log_channel = guild.get_channel(PURCHASE_LOG_CHANNEL_ID)
        if role is None or log_channel is None:
            return await reply("⚠️ The customer role or purchase log channel wasn't found.")
        # Checked first, so nothing gets logged if the role can't be given
        if not guild.me.guild_permissions.manage_roles or role >= guild.me.top_role:
            return await reply(
                "⚠️ I need Manage Roles, and my role must be above the customer role."
            )

        buyer_id = get_buyer_id(channel)
        try:
            buyer = guild.get_member(buyer_id) or await guild.fetch_member(buyer_id)
        except discord.NotFound:
            return await reply("⚠️ The buyer has left the server.")
        except discord.HTTPException:
            return await reply("⚠️ Couldn't look up the buyer. Please try again.")

        async with self.verify_lock:  # stops two owners logging the same order
            try:
                details = await get_order_details(channel)
                if details is None:
                    return await reply("⚠️ I couldn't find the order details in this ticket.")

                logged = await already_logged(log_channel, channel.name)
                if not logged:
                    method = (
                        payment_method.value
                        if payment_method
                        else details.get("Payment method", "Unknown")
                    )
                    embed = discord.Embed(
                        title="Verified purchase",
                        color=discord.Color.green(),
                        timestamp=discord.utils.utcnow(),
                    )
                    embed.add_field(name="Customer", value=buyer.mention, inline=False)
                    embed.add_field(name="Pack", value=details["Product"], inline=False)
                    embed.add_field(name="Payment method", value=method)
                    embed.add_field(name="Promo code", value=details.get("Promo code", "None"))
                    embed.set_thumbnail(url=buyer.display_avatar.url)
                    embed.set_footer(text=channel.name)

                    view = discord.ui.View(timeout=None)
                    view.add_item(
                        discord.ui.Button(
                            label=method,
                            emoji=payment_emoji(guild, method),
                            disabled=True,
                            custom_id="purchase:payment",
                        )
                    )
                    await log_channel.send(embed=embed, view=view)
            except discord.HTTPException as e:
                print(f"Failed to log {channel.name}: {e}")
                return await reply("⚠️ Couldn't log the purchase. Check my channel permissions.")

            try:
                await buyer.add_roles(role, reason=f"{channel.name} verified by {interaction.user}")
            except discord.HTTPException as e:
                print(f"Failed to give customer role: {e}")
                return await reply(
                    "⚠️ The purchase is logged, but I couldn't give the role. "
                    "Run the command again to retry."
                )

        if logged:
            return await reply("This order was already logged. I made sure they have the role.")
        await reply(f"✅ {buyer.mention} is now a verified customer.")
        try:
            await channel.send(f"{buyer.mention}, your purchase has been verified. Thank you!")
        except discord.HTTPException:
            pass

    def find_ticket(self, guild: discord.Guild, user_id: int, product_id: int):
        category = guild.get_channel(TICKET_CATEGORY_ID)
        if not isinstance(category, discord.CategoryChannel):
            return None
        return discord.utils.get(
            category.text_channels, topic=f"buyer:{user_id} product:{product_id}"
        )

    async def open_ticket(self, interaction: discord.Interaction):
        # No defer here: a modal must be the first response
        existing = self.find_ticket(interaction.guild, interaction.user.id, interaction.message.id)
        if existing:
            return await interaction.response.send_message(
                f"You already have a ticket for this: {existing.mention}", ephemeral=True
            )
        await interaction.response.send_modal(
            OrderModal(self, interaction.guild, interaction.message)
        )

    async def create_ticket(
        self,
        interaction: discord.Interaction,
        product_message: discord.Message,
        payment: str,
        promo: str,
    ):
        await interaction.response.defer(ephemeral=True, thinking=True)

        guild = interaction.guild
        user = interaction.user
        category = guild.get_channel(TICKET_CATEGORY_ID)
        log_channel = guild.get_channel(TRANSCRIPTS_CHANNEL_ID)
        if not isinstance(category, discord.CategoryChannel) or log_channel is None:
            return await interaction.followup.send(
                "⚠️ Tickets aren't set up correctly. Please tell an admin.", ephemeral=True
            )

        title = product_message.embeds[0].title if product_message.embeds else None
        # Strips the custom emoji that older product embeds had in the title
        product_title = re.sub(r"<a?:\w+:\d+>", "", title or "").strip() or "Unknown product"
        topic = f"buyer:{user.id} product:{product_message.id}"

        async with self.open_lock:
            # One open ticket per user per product
            # Checked again: they may have submitted two forms
            existing = self.find_ticket(guild, user.id, product_message.id)
            if existing:
                return await interaction.followup.send(
                    f"You already have a ticket for this: {existing.mention}", ephemeral=True
                )

            member_access = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            )
            overwrites = {
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
                user: member_access,
                guild.me: member_access,
            }
            for role_id in STAFF_ROLE_IDS:
                if role := guild.get_role(role_id):
                    overwrites[role] = member_access

            channel = None
            try:
                number = await next_order_number(guild, log_channel)
                channel = await category.create_text_channel(
                    f"order-{number}",
                    overwrites=overwrites,
                    topic=topic,
                    reason=f"Order by {user}",
                )

                ticket_embed = discord.Embed(
                    title=f"order-{number}",
                    description="After paying, use /invoice here to send your payment proof.",
                )
                ticket_embed.add_field(name="Product", value=product_title, inline=False)
                ticket_embed.add_field(name="Buyer", value=user.mention, inline=False)
                ticket_embed.add_field(name="Payment method", value=payment)
                ticket_embed.add_field(name="Promo code", value=promo)
                await channel.send(
                    content=user.mention,
                    embed=ticket_embed,
                    view=CloseView(self, payment, payment_emoji(guild, payment)),
                )

                # This log is also what keeps the order numbers going
                log_embed = discord.Embed(
                    title="Ticket opened",
                    description=f"**Product:** {product_title}\n**Buyer:** {user.mention}",
                    color=discord.Color.green(),
                )
                log_embed.set_footer(text=f"order-{number}")
                await log_channel.send(embed=log_embed)
            except discord.HTTPException as e:
                print(f"Failed to open ticket: {e}")
                if channel:
                    try:
                        await channel.delete(reason="Ticket setup failed")
                    except discord.HTTPException:
                        pass
                return await interaction.followup.send(
                    "⚠️ Couldn't open a ticket. Please tell an admin.", ephemeral=True
                )

        await interaction.followup.send(f"✅ Ticket created: {channel.mention}", ephemeral=True)

    async def close_ticket(self, interaction: discord.Interaction):
        channel = interaction.channel
        if channel.id in self.closing:
            return await interaction.response.send_message("Already closing.", ephemeral=True)
        self.closing.add(channel.id)

        try:
            await interaction.response.defer(ephemeral=True, thinking=True)
            log_channel = interaction.guild.get_channel(TRANSCRIPTS_CHANNEL_ID)
            if log_channel is None:
                return await interaction.followup.send(
                    "⚠️ Transcripts channel not found, so the ticket stays open.", ephemeral=True
                )

            buyer_id = get_buyer_id(channel)
            embed = discord.Embed(
                title="Ticket closed",
                description=(
                    f"**Buyer:** {f'<@{buyer_id}>' if buyer_id else 'Unknown'}\n"
                    f"**Closed by:** {interaction.user.mention}"
                ),
                color=discord.Color.red(),
            )
            embed.set_footer(text=channel.name)

            # The channel is only deleted once the transcript has been saved
            await log_channel.send(embed=embed, file=await build_transcript(channel))
            await channel.delete(reason=f"Closed by {interaction.user}")
        except discord.HTTPException as e:
            print(f"Failed to close {channel.name}: {e}")
            try:
                await interaction.followup.send(
                    "⚠️ Couldn't close the ticket. Check my permissions.", ephemeral=True
                )
            except discord.HTTPException:
                pass
        finally:
            self.closing.discard(channel.id)


async def setup(bot: commands.Bot):
    await bot.add_cog(Tickets(bot))
