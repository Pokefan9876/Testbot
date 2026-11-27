import discord

GUILD_ID = 1575192410441388162
WELCOME_CHANNEL_ID = 1575929196650299582


async def send_welcome(member: discord.Member):
    if member.guild.id != GUILD_ID:
        return

    channel = member.guild.get_channel(WELCOME_CHANNEL_ID)
    if channel is None:
        return

    embed = discord.Embed(
        description=(
            f"Welcome to the server {member.mention}, "
            f"we are now {member.guild.member_count} in the Community!"
        )
    )
    await channel.send(embed=embed)
