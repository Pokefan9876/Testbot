import os

import discord
from discord.ext import commands

from utils import GUILD_ID, assign_unverified, send_welcome, verify_member

intents = discord.Intents.default()
intents.members = True  # needed for on_member_join
intents.message_content = True  # needed for ticket transcripts
bot = commands.Bot(command_prefix="!", intents=intents)


@bot.event
async def setup_hook():
    await bot.load_extension("tickets")  # must load before syncing
    await bot.tree.sync()  # registers slash commands globally


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} ({bot.user.id})")


@bot.event
async def on_member_join(member: discord.Member):
    await assign_unverified(member)
    await send_welcome(member)


@bot.tree.command(name="ping", description="Check the bot's latency")
async def ping(interaction: discord.Interaction):
    latency_ms = round(bot.latency * 1000)
    await interaction.response.send_message(f"🏓 Pong! `{latency_ms}ms`")


@bot.tree.command(name="verify", description="Verify yourself to get access to the server")
@discord.app_commands.guild_only()
async def verify(interaction: discord.Interaction):
    if interaction.guild_id != GUILD_ID:
        return await interaction.response.send_message(
            "This command can't be used here.", ephemeral=True
        )

    status = await verify_member(interaction.user)
    messages = {
        "ok": "✅ You're verified! Welcome in.",
        "already": "You're already verified.",
        "no_role": "⚠️ The Unverified or Verified role is missing. Please tell an admin.",
        "forbidden": "⚠️ I can't update your roles. Please tell an admin to check my permissions.",
        "error": "⚠️ Something went wrong. Please try again.",
    }
    await interaction.response.send_message(messages[status], ephemeral=True)


bot.run(os.getenv('APP_TOKEN'))
