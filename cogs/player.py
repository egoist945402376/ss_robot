import discord
from discord.ext import commands, tasks
from datetime import datetime, timedelta
import uuid
import json
import os
import re

CONFIG_FILE = "config.json"

# ===================== HELPERS =====================

def extract_search_id(embed: discord.Embed) -> str | None:
    if not embed.footer or not embed.footer.text:
        return None
    m = re.search(r"搜索ID:\s*([a-f0-9\-]+)", embed.footer.text)
    return m.group(1) if m else None

# ===================== VIEWS =====================

class SearchPanelView(discord.ui.View):
    def __init__(self, cog):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="➕ 创建新搜索", style=discord.ButtonStyle.green, custom_id="create_search_btn")
    async def create(self, button: discord.ui.Button, interaction: discord.Interaction):
        await interaction.response.send_modal(CreateSearchModal(self.cog, interaction.user))

class CreateSearchModal(discord.ui.Modal):
    def __init__(self, cog, author):
        super().__init__(title="创建玩家搜索")
        self.cog = cog
        self.author = author

        self.game = discord.ui.InputText(label="🎮 游戏")
        self.players = discord.ui.InputText(label="👥 需要的玩家数")
        self.duration = discord.ui.InputText(label="⏱️ 持续时间 (分钟)")

        self.add_item(self.game)
        self.add_item(self.players)
        self.add_item(self.duration)

    async def callback(self, interaction):
        try:
            players_needed = int(self.players.value)
            duration = int(self.duration.value)
        except ValueError:
            await interaction.response.send_message(
                "❌ 玩家数和持续时间必须是数字。",
                ephemeral=True
            )
            return

        await self.cog.create_search(
            interaction,
            self.author,
            self.game.value,
            players_needed,
            duration
        )

class SearchView(discord.ui.View):
    def __init__(self, cog):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="✅ 加入", style=discord.ButtonStyle.green, custom_id="join_search_btn")
    async def join(self, button: discord.ui.Button, interaction: discord.Interaction):
        search_id = extract_search_id(interaction.message.embeds[0])
        if not search_id:
            return await interaction.response.send_message("❌ 未找到搜索。", ephemeral=True)
        await self.cog.join_search(interaction, search_id)

    @discord.ui.button(label="❌ 离开", style=discord.ButtonStyle.red, custom_id="leave_search_btn")
    async def leave(self, button: discord.ui.Button, interaction: discord.Interaction):
        search_id = extract_search_id(interaction.message.embeds[0])
        if not search_id:
            return await interaction.response.send_message("❌ 未找到搜索。", ephemeral=True)
        await self.cog.leave_search(interaction, search_id)

# ===================== COG =====================

class PlayerSearchBot(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.default_channel_id = None
        self.searches: dict[str, dict] = {}

        self.load_config()
        self.check_searches.start()

        # persistent views registrieren
        bot.loop.create_task(self.register_views())

    async def register_views(self):
        await self.bot.wait_until_ready()
        self.bot.add_view(SearchPanelView(self))
        self.bot.add_view(SearchView(self))

    # ---------- CONFIG ----------
    def load_config(self):
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE, "r") as f:
                self.default_channel_id = json.load(f).get("default_channel_id")

    def save_config(self):
        with open(CONFIG_FILE, "w") as f:
            json.dump({"default_channel_id": self.default_channel_id}, f, indent=4)

    # ---------- COMMANDS ----------
    @commands.slash_command(name="set_search_channel")
    @commands.has_permissions(administrator=True)
    async def set_search_channel(self, ctx, channel: discord.TextChannel):
        self.default_channel_id = channel.id
        self.save_config()
        await ctx.respond(f"✅ 搜索频道已设置为 {channel.mention}", ephemeral=True)

    @commands.slash_command(name="search_panel")
    async def search_panel(self, ctx):
        embed = discord.Embed(
            title="🎮 玩家搜索",
            description="使用下面的按钮创建新的玩家搜索。"
        )
        await ctx.respond(embed=embed, view=SearchPanelView(self))

    # ---------- SEARCH LOGIC ----------
    async def create_search(self, interaction, author, game, needed, duration):
        if not self.default_channel_id:
            await interaction.response.send_message(
                "❌ 未配置搜索频道。",
                ephemeral=True
            )
            return

        search_id = str(uuid.uuid4())
        end_time = datetime.utcnow() + timedelta(minutes=duration)

        self.searches[search_id] = {
            "creator": author.id,
            "game": game,
            "needed": needed,
            "players": [],
            "end_time": end_time,
            "active": True
        }

        embed = discord.Embed(
            title=f"🎮 {game}",
            description=(
                f"👥 玩家: **0 / {needed}**\n"
                f"⏱️ 持续时间: **{duration} 分钟**"
            ),
            color=discord.Color.blue()
        )
        embed.add_field(name="玩家", value="暂无", inline=False)
        embed.set_footer(text=f"搜索ID: {search_id}")

        channel = self.bot.get_channel(self.default_channel_id)
        msg = await channel.send(embed=embed, view=SearchView(self))
        self.searches[search_id]["message_id"] = msg.id

        await interaction.response.send_message("✅ 搜索已创建。", ephemeral=True)

    async def join_search(self, interaction, search_id):
        search = self.searches.get(search_id)
        if not search or not search["active"]:
            return await interaction.response.send_message(
                "❌ 此搜索已结束。",
                ephemeral=True
            )

        if interaction.user.id in search["players"]:
            return await interaction.response.send_message(
                "❌ 你已经加入了此搜索。",
                ephemeral=True
            )

        search["players"].append(interaction.user.id)
        await self.update_search_message(search_id)
        await interaction.response.send_message("✅ 你已加入搜索。", ephemeral=True)

    async def leave_search(self, interaction, search_id):
        search = self.searches.get(search_id)
        if search and interaction.user.id in search["players"]:
            search["players"].remove(interaction.user.id)
            await self.update_search_message(search_id)

        await interaction.response.send_message("❌ 你已离开搜索。", ephemeral=True)

    async def update_search_message(self, search_id):
        search = self.searches[search_id]
        channel = self.bot.get_channel(self.default_channel_id)
        msg = await channel.fetch_message(search["message_id"])

        embed = discord.Embed(
            title=f"🎮 {search['game']}",
            description=f"👥 玩家: **{len(search['players'])} / {search['needed']}**",
            color=discord.Color.blue()
        )

        if search["players"]:
            embed.add_field(
                name="玩家",
                value=", ".join(f"<@{p}>" for p in search["players"]),
                inline=False
            )
        else:
            embed.add_field(name="玩家", value="暂无", inline=False)

        embed.set_footer(text=f"搜索ID: {search_id}")
        await msg.edit(embed=embed)

    # ---------- FINISH SEARCH ----------
    async def finish_search(self, search_id):
        search = self.searches.get(search_id)
        if not search or not search["active"]:
            return

        search["active"] = False
        guild = self.bot.guilds[0]

        voice = await guild.create_voice_channel(f"{search['game']} 队伍")

        for uid in search["players"]:
            user = self.bot.get_user(uid)
            if user:
                await user.send(
                    f"🎧 你的语音频道已创建:\n{voice.mention}"
                )

    # ---------- LOOP ----------
    @tasks.loop(seconds=30)
    async def check_searches(self):
        now = datetime.utcnow()
        for sid, search in list(self.searches.items()):
            if search["active"] and (
                now >= search["end_time"]
                or len(search["players"]) >= search["needed"]
            ):
                await self.finish_search(sid)

def setup(bot):
    bot.add_cog(PlayerSearchBot(bot))
