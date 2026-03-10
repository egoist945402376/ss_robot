import discord
from discord.ext import commands
from discord import ui
import re

# ---------------- Modal to join a room ----------------
class JoinRoomModal(ui.Modal):
    def __init__(self, cog, author):
        super().__init__(title="输入房间号")
        self.cog = cog
        self.author = author
        self.add_item(
            ui.InputText(
                label="房间号",
                placeholder="例如：2 或 A 或 AA"
            )
        )

    async def callback(self, interaction: discord.Interaction):
        room_input = self.children[0].value.strip().upper()

        # Allow only numbers OR letters (case insensitive)
        if not re.fullmatch(r"\d+|[A-Z]+", room_input):
            await interaction.response.send_message(
                "❌ 无效的房间号！请输入数字或字母（如 2 / A / AA）",
                ephemeral=True
            )
            return  # Exit early, no need to defer response

        # Find matching voice channel
        target_channel = None
        for v in interaction.guild.voice_channels:
            match = re.match(r"房 (\d+|[A-Z]+)", v.name)
            if match and match.group(1).upper() == room_input:  # Use .upper() for case-insensitivity
                target_channel = v
                break

        if not target_channel:
            await interaction.response.send_message(
                f"❌ 房间 {room_input} 未找到！",
                ephemeral=True
            )

            return  # Exit early, no need to defer response

        # Move user
        try:
            await self.author.move_to(target_channel)
            await interaction.response.send_message(
                f"✅ 您已被移动到房间 {room_input}。",
                ephemeral=True
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                "❌ 我不能将您移动到该房间。",
                ephemeral=True
            )


# ---------------- User invite view ----------------
class InviteUserView(ui.View):
    def __init__(self, current_vc: discord.VoiceChannel):
        super().__init__(timeout=None)
        self.current_vc = current_vc

    @ui.user_select(
        placeholder="选择一个成员",
        custom_id="invite_user_select"
    )
    async def select_user(self, select: ui.Select, interaction: discord.Interaction):
        try:
            invite = await self.current_vc.create_invite(
                max_age=3600,
                max_uses=1,
                unique=True
            )

            embed = discord.Embed(
                title="语音频道邀请",
                description=f"您被邀请加入语音频道：\n**{self.current_vc.name}**",
                color=discord.Color.blurple()
            )

            await select.values[0].send(embed=embed)
            await select.values[0].send(invite.url)

            await interaction.response.send_message(
                f"✅ 邀请已发送给 {select.values[0].display_name}。",
                ephemeral=True
            )

        except discord.Forbidden:
            await interaction.response.send_message(
                f"❌ 无法发送DM给 {select.values[0].display_name}。",
                ephemeral=True
            )


# ---------------- Combined panel ----------------
class CombinedPanel(ui.View):
    def __init__(self, cog):
        super().__init__(timeout=None)
        self.cog = cog

    # Button 1 — Join room
    @ui.button(
        label="加入房间",
        style=discord.ButtonStyle.green,
        custom_id="join_room_btn"
    )
    async def join_room(self, button: ui.Button, interaction: discord.Interaction):
        modal = JoinRoomModal(self.cog, interaction.user)
        await interaction.response.send_modal(modal)

    # Button 2 — Invite user
    @ui.button(
        label="邀请用户",
        style=discord.ButtonStyle.blurple,
        custom_id="invite_user_btn"
    )
    async def invite_user(self, button: ui.Button, interaction: discord.Interaction):
        if not interaction.user.voice or not interaction.user.voice.channel:
            return await interaction.response.send_message(
                "❌ 您必须在语音频道中才能邀请其他用户！",
                ephemeral=True
            )

        view = InviteUserView(interaction.user.voice.channel)
        await interaction.response.send_message(
            "请选择一个要邀请的成员：",
            ephemeral=True,
            view=view
        )


# ---------------- COG ----------------
class Panels(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.slash_command(
        name="panel",
        description="显示控制面板"
    )
    async def panel(self, ctx):
        embed = discord.Embed(
            title="控制面板",
            description=( 
                "请选择以下操作：\n\n"
                "🟢 **加入房间**：输入房间号（数字或字母）\n"
                "🔵 **邀请用户**：向用户发送语音邀请（私信）"
            ),
            color=discord.Color.blurple()
        )

        await ctx.respond(embed=embed, view=CombinedPanel(self))


def setup(bot):
    bot.add_cog(Panels(bot))
