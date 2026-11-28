import discord

GUILD_ID = 1575192410441388162
WELCOME_CHANNEL_ID = 1575929196650299582
UNVERIFIED_ROLE_NAME = "Unverified"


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


async def assign_unverified(member: discord.Member):
    if member.bot or member.guild.id != GUILD_ID:
        return

    role = discord.utils.get(member.guild.roles, name=UNVERIFIED_ROLE_NAME)
    if role is None:
        print(f"Role '{UNVERIFIED_ROLE_NAME}' not found in {member.guild.name}")
        return

    try:
        await member.add_roles(role, reason="New member - awaiting verification")
    except discord.Forbidden:
        print("Missing Manage Roles permission, or the bot's role is below Unverified")
    except discord.HTTPException as e:
        print(f"Failed to assign Unverified role: {e}")
