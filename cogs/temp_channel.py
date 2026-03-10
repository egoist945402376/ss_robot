import asyncio
import time
import discord
from discord.ext import commands, tasks
from discord import ActivityType
import re
import json
from collections import Counter
import os
from discord.commands import option


def clean_name(text: str) -> str:
    if not text:
        return ""
    banned_words = ["discord.gg", "http", "https", "@everyone", "@here"]
    for word in banned_words:
        text = text.replace(word, "")
    text = re.sub(r"[(){}\[\]<>]", "", text)
    return text.strip()


def number_to_letter(n: int) -> str:
    result = ""
    while n > 0:
        n -= 1
        result = chr(65 + (n % 26)) + result
        n //= 26
    return result


class JoinToCreate(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.config_file = "join_to_create_config.json"
        self.temp_channels_file = "temp_channels.json"

        self.jtc = {
            "numeric": {"join_id": None, "category_id": None, "temp": {}},
            "alpha":   {"join_id": None, "category_id": None, "temp": {}},
        }

        self.load_config()
        self.load_temp_channels()
        self.update_names.start()

    def load_config(self):
        if not os.path.exists(self.config_file):
            return

        with open(self.config_file, "r") as f:
            data = json.load(f)

        self.jtc["numeric"]["join_id"] = data.get("numeric_join_id")
        self.jtc["numeric"]["category_id"] = data.get("numeric_category_id")
        self.jtc["alpha"]["join_id"] = data.get("alpha_join_id")
        self.jtc["alpha"]["category_id"] = data.get("alpha_category_id")

        print("[DEBUG] Config geladen:", self.jtc)

    def save_config(self):
        with open(self.config_file, "w") as f:
            json.dump({
                "numeric_join_id": self.jtc["numeric"]["join_id"],
                "numeric_category_id": self.jtc["numeric"]["category_id"],
                "alpha_join_id": self.jtc["alpha"]["join_id"],
                "alpha_category_id": self.jtc["alpha"]["category_id"],
            }, f, indent=4)

    def load_temp_channels(self):
        if not os.path.exists(self.temp_channels_file):
            return

        with open(self.temp_channels_file, "r") as f:
            data = json.load(f)

        for mode in ("numeric", "alpha"):
            for cid, value in data.get(mode, {}).items():
                self.jtc[mode]["temp"][int(cid)] = {
                    "number": value.get("number"),
                    "empty_since": value.get("empty_since"),
                }

    def save_temp_channels(self):
        data = {"numeric": {}, "alpha": {}}
        for mode in ("numeric", "alpha"):
            for cid, val in self.jtc[mode]["temp"].items():
                data[mode][str(cid)] = val

        with open(self.temp_channels_file, "w") as f:
            json.dump(data, f, indent=4)

    @commands.slash_command(
        name="set_join_to_create",
        description="[Admin] Set Join-to-Create Channels & Kategorien"
    )
    @commands.has_permissions(administrator=True)
    @option("numeric_join", type=discord.VoiceChannel)
    @option("numeric_category", type=discord.CategoryChannel)
    @option("alpha_join", type=discord.VoiceChannel)
    @option("alpha_category", type=discord.CategoryChannel)
    async def set_join_to_create(
        self,
        ctx,
        numeric_join,
        numeric_category,
        alpha_join,
        alpha_category
    ):
        self.jtc["numeric"]["join_id"] = numeric_join.id
        self.jtc["numeric"]["category_id"] = numeric_category.id
        self.jtc["alpha"]["join_id"] = alpha_join.id
        self.jtc["alpha"]["category_id"] = alpha_category.id

        self.save_config()

        await ctx.respond(
            f"✅ Numeric: {numeric_join.name} → {numeric_category.name}\n"
            f"✅ Alpha: {alpha_join.name} → {alpha_category.name}",
            ephemeral=True
        )

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        guild = member.guild

        if after.channel and before.channel != after.channel:
            for mode in ("numeric", "alpha"):
                join_id = self.jtc[mode]["join_id"]
                category_id = self.jtc[mode]["category_id"]

                if not join_id or not category_id:
                    continue
                if after.channel.id != join_id:
                    continue

                category = guild.get_channel(category_id)
                if not category:
                    continue

                existing = []
                for c in category.voice_channels:
                    if mode == "numeric":
                        m = re.match(r"房 (\d+)", c.name)
                        if m:
                            existing.append(int(m.group(1)))
                    else:
                        m = re.match(r"房 ([A-Z]+)", c.name)
                        if m:
                            existing.append(m.group(1))

                index = 1
                while True:
                    name = f"房 {index}" if mode == "numeric" else f"房 {number_to_letter(index)}"
                    if (mode == "numeric" and index not in existing) or (
                        mode == "alpha" and number_to_letter(index) not in existing
                    ):
                        break
                    index += 1

                new_channel = await guild.create_voice_channel(name, category=category)
                self.jtc[mode]["temp"][new_channel.id] = {
                    "number": index,
                    "empty_since": None
                }
                self.save_temp_channels()

                await member.move_to(new_channel)
                return

        if before.channel:
            for mode in ("numeric", "alpha"):
                temp = self.jtc[mode]["temp"]
                if before.channel.id not in temp:
                    continue

                await asyncio.sleep(0.5)
                if len(before.channel.members) == 0:
                    try:
                        await before.channel.delete()
                    except Exception as e:
                        print("[DEBUG] Delete Fehler:", e)

                    temp.pop(before.channel.id, None)
                    self.save_temp_channels()

    @tasks.loop(minutes=5)
    async def update_names(self):
        await self.bot.wait_until_ready()
        now = time.time()

        for mode in ("numeric", "alpha"):
            temp = self.jtc[mode]["temp"]

            for cid, data in list(temp.items()):
                channel = self.bot.get_channel(cid)
                if not channel:
                    temp.pop(cid, None)
                    self.save_temp_channels()
                    continue

                if data.get("empty_since") and now - data["empty_since"] > 10 and not channel.members:
                    try:
                        await channel.delete()
                    except Exception as e:
                        print("[DEBUG] Fehler beim Löschen:", e)
                    temp.pop(cid, None)
                    self.save_temp_channels()
                    continue

                if not channel.members:
                    data["empty_since"] = data.get("empty_since") or now
                else:
                    data["empty_since"] = None

                self.save_temp_channels()

                game_names = []
                for m in channel.members:
                    a = m.activity
                    if isinstance(a, discord.Game) and a.name:
                        game_names.append(a.name)
                    elif a and a.type == ActivityType.playing and a.name:
                        game_names.append(a.name)

                if mode == "numeric":
                    base = f"房 {data['number']}"
                else:  # alpha
                    base = f"房 {number_to_letter(data['number'])}"

                if game_names:
                    most_common = Counter(game_names).most_common(1)[0][0]
                    base += f" ▪️ 多数人在玩 {clean_name(most_common)}"

                if channel.name != base:
                    try:
                        await channel.edit(name=base)
                    except Exception as e:
                        print("[DEBUG] Fehler beim Umbenennen:", e)

    async def cog_unload(self):
        if self.update_names.is_running():
            self.update_names.stop()


def setup(bot):
    bot.add_cog(JoinToCreate(bot))
