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
STAFF_ROLE_IDS: tuple[int, ...] = ()  # optional, e.g. (123456789,)

ORDER_RE = re.compile(r"^order-(\d+)$")
TOPIC_RE = re.compile(r"buyer:(\d+) product:(\d+)")


def parse_emoji(guild: discord.Guild, text: str):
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


def get_buyer_id(channel: discord.TextChannel):
    match = TOPIC_RE.search(channel.topic or "")
    return int(match.group(1)) if match else None


def is_staff(member: discord.Member) -> bool:
    return (
        member.id == member.guild.owner_id
        or member.guild_permissions.administrator
        or any(role.id in STAFF_ROLE_IDS for role in member.roles)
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

    def __init__(self, cog: "Tickets"):
        super().__init__(timeout=None)
        self.cog = cog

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

        embed = discord.Embed(
            title=f"{self.emoji} {self.product_name}",
            description=self.description.value,
        )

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


class Tickets(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.open_lock = asyncio.Lock()  # stops two clicks getting the same number
        self.closing: set[int] = set()

    async def cog_load(self):
        self.bot.add_view(OrderView(self))
        self.bot.add_view(CloseView(self))

    @app_commands.command(name="product", description="Add a new product")
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    @app_commands.describe(
        emoji="Emoji, e.g. :steal_eggs:",
        name="Product name, e.g. Steal an egg pack",
        category="Category for the product channel",
    )
    async def product(
        self,
        interaction: discord.Interaction,
        emoji: str,
        name: app_commands.Range[str, 1, 80],
        category: str,
    ):
        guild = interaction.guild
        if guild.id != GUILD_ID or interaction.user.id != guild.owner_id:
            return await interaction.response.send_message(
                "Only the server owner can use this.", ephemeral=True
            )

        if category not in {str(i) for i in PRODUCT_CATEGORY_IDS}:
            return await interaction.response.send_message(
                "Pick a category from the list.", ephemeral=True
            )

        parsed = parse_emoji(guild, emoji)
        if parsed is None:
            return await interaction.response.send_message(
                "I can't use that emoji. Use a normal emoji or one from this server.",
                ephemeral=True,
            )

        await interaction.response.send_modal(ProductModal(self, parsed, name, int(category)))

    @product.autocomplete("category")
    async def category_autocomplete(self, interaction: discord.Interaction, current: str):
        # Shows the real category names, limited to your three IDs.
        choices = []
        for category_id in PRODUCT_CATEGORY_IDS:
            category = interaction.guild.get_channel(category_id)
            if category and current.lower() in category.name.lower():
                choices.append(app_commands.Choice(name=category.name, value=str(category_id)))
        return choices

    async def open_ticket(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)

        guild = interaction.guild
        user = interaction.user
        category = guild.get_channel(TICKET_CATEGORY_ID)
        log_channel = guild.get_channel(TRANSCRIPTS_CHANNEL_ID)
        if not isinstance(category, discord.CategoryChannel) or log_channel is None:
            return await interaction.followup.send(
                "⚠️ Tickets aren't set up correctly. Please tell an admin.", ephemeral=True
            )

        product_message = interaction.message
        product_title = product_message.embeds[0].title if product_message.embeds else "Unknown product"
        topic = f"buyer:{user.id} product:{product_message.id}"

        async with self.open_lock:
            # One open ticket per user per product
            existing = discord.utils.get(category.text_channels, topic=topic)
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
                    description=(
                        f"**Product:** {product_title}\n"
                        f"**Buyer:** {user.mention}\n\n"
                        "Please wait, we'll be with you shortly."
                    ),
                )
                await channel.send(content=user.mention, embed=ticket_embed, view=CloseView(self))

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
