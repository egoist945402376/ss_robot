import discord
from  dotenv import load_dotenv
from discord.ext import commands, tasks
from discord.ui import View, Button, Select
import os
import json
from datetime import datetime, timezone
from discord.commands import slash_command

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.messages = True
intents = discord.Intents.all()

bot = commands.Bot(command_prefix="!", intents=intents)
