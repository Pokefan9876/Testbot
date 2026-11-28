import discord

GUILD_ID = 1575192410441388162
WELCOME_CHANNEL_ID = 1575929196650299582
UNVERIFIED_ROLE_ID = 1575431208123240479  # TODO: paste your Unverified role ID
VERIFIED_ROLE_ID = 1575427454871543901  # TODO: paste your Verified role ID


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

    role = member.guild.get_role(UNVERIFIED_ROLE_ID)
    if role is None:
        print(f"Unverified role (ID {UNVERIFIED_ROLE_ID}) not found in {member.guild.name}")
        return

    try:
        await member.add_roles(role, reason="New member - awaiting verification")
    except discord.Forbidden:
        print("Missing Manage Roles permission, or the bot's role is below Unverified")
    except discord.HTTPException as e:
        print(f"Failed to assign Unverified role: {e}")


async def verify_member(member: discord.Member) -> str:
    """Swaps Unverified for Verified. Returns: ok, already, no_role, forbidden, error."""
    unverified = member.guild.get_role(UNVERIFIED_ROLE_ID)
    verified = member.guild.get_role(VERIFIED_ROLE_ID)
    if unverified is None or verified is None:
        return "no_role"
    if verified in member.roles and unverified not in member.roles:
        return "already"

    try:
        await member.add_roles(verified, reason="Verified via /verify")
        if unverified in member.roles:
            await member.remove_roles(unverified, reason="Verified via /verify")
    except discord.Forbidden:
        return "forbidden"
    except discord.HTTPException:
        return "error"
    return "ok"
