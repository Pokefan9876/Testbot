import os

import discord
from discord.ext import commands

from utils import assign_unverified, send_welcome

intents = discord.Intents.default()
intents.members = True  # needed for on_member_join
bot = commands.Bot(command_prefix="!", intents=intents)


@bot.event
async def setup_hook():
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


bot.run(os.getenv('APP_TOKEN'))
