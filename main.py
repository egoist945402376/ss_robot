import os
import asyncio 
from dotenv import load_dotenv
from discord.ext import commands

from utils import * 
from cogs.panel import *

class BotManager:
    def __init__(self, bot):
        self.bot = bot

    def load_cogs(self):
        for filename in os.listdir("cogs"):
            if filename.endswith(".py"):
                cog_name = f"cogs.{filename[:-3]}"
                try:
                    self.bot.load_extension(cog_name)
                    print(f"✅ Loaded {cog_name}")
                except Exception as e:
                    print(f"❌ Failed to load {cog_name}: {e}")

class Main(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self):
        print(f'✅ Logged in as: {self.bot.user.name}')
        print(f'🆔 Bot ID: {self.bot.user.id}')
        self.bot.add_view(CombinedPanel(self))
        from cogs.temp_channel import JoinToCreate
       
        join_to_create_cog = JoinToCreate(self.bot)
        
        # Überprüfe, ob der Task bereits läuft, bevor er gestartet wird
        if not join_to_create_cog.update_names.is_running():
            join_to_create_cog.update_names.start()  # Starte den Loop nur, wenn er nicht bereits läuft
        else:
            print("❌ update_names-Loop läuft bereits!")

if __name__ == "__main__":
    load_dotenv()
    bot_manager = BotManager(bot)
    bot_manager.load_cogs()
    bot.add_cog(Main(bot))
    try:
        bot.run(os.getenv("TOKEN"))
    except Exception as e:
        print(f"❌ Bot crashed with error: {e}")
