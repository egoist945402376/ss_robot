import discord
from discord.ext import commands, tasks
import aiomysql
import asyncio
import datetime
from discord.commands import option
from collections import OrderedDict
import os
from dotenv import load_dotenv

load_dotenv()

DB_CONFIG = {
    "host": os.getenv("db_host"),
    "user": os.getenv("db_user"),
    "password": os.getenv("db_password"),
    "db": os.getenv("db_name"),
}
print(DB_CONFIG)  # Debugging-Ausgabe


# A bounded dict that automatically removes oldest items when full
class BoundedDict(OrderedDict):
    def __init__(self, max_size=5000, *args, **kwargs):
        self.max_size = max_size
        super().__init__(*args, **kwargs)

    def __setitem__(self, key, value):
        if key not in self and len(self) >= self.max_size:
            self.popitem(last=False)  # remove oldest
        super().__setitem__(key, value)

class RoleManager(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.pool = None
        self.msg_cache = BoundedDict(max_size=5000)  # safe cache for messages

    async def cog_load(self):
        if not self.pool:  # Sicherstellen, dass der Pool initialisiert ist
            self.pool = await aiomysql.create_pool(**DB_CONFIG, autocommit=True)
        await self.init_db()

        # Start background tasks only after pool is ready
        self.update_livestream_roles.start()
        self.update_voice_roles.start()

    async def cog_unload(self):
        if self.update_livestream_roles.is_running():
            self.update_livestream_roles.stop()
        if self.update_voice_roles.is_running():
            self.update_voice_roles.stop()
        if self.pool:
            self.pool.close()
            await self.pool.wait_closed()

    async def init_db(self):
        print("Initializing database...")
        async with self.pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS role_conditions (
                        role_id BIGINT PRIMARY KEY,
                        condition_type VARCHAR(20),
                        threshold BIGINT,
                        cooldown_sec INT DEFAULT 10
                    )
                """)

                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS role_tracking (
                        user_id BIGINT,
                        role_id BIGINT,
                        last_tracking VARCHAR(50),
                        PRIMARY KEY(user_id, role_id)
                    )
                """)

                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS voice_tracking (
                        user_id BIGINT,
                        month_year VARCHAR(7),
                        seconds_in_voice BIGINT DEFAULT 0,
                        PRIMARY KEY(user_id, month_year)
                    )
                """)

                # ✅ FEHLENDE TABELLE
                await cur.execute("""
                    CREATE TABLE IF NOT EXISTS livestream (
                        user_id BIGINT,
                        month_year VARCHAR(7),
                        seconds_streamed BIGINT DEFAULT 0,
                        PRIMARY KEY (user_id, month_year)
                    )
                """)

        print("All tables ready.")

    # -------------------------------
    # Slash command to set a role condition
    # -------------------------------
    @commands.slash_command(
        name="set_role_condition",
        description="[Admin] Set a role with a condition"
    )
    @commands.has_permissions(administrator=True)
    @option("role", description="The role to assign", type=discord.Role)
    @option("condition", description="Condition type: invite/message/stream/voice", choices=["invite", "message", "stream", "voice"])
    @option("threshold", description="Threshold (number of invites/messages or hours)", type=float)
    @option("cooldown", description="Cooldown in seconds for messages (optional)", type=int, required=False, default=10)
    async def set_role_condition(self, ctx, role: discord.Role, condition: str, threshold: float, cooldown: int):
        # Sicherstellen, dass der Pool initialisiert ist
        if not self.pool:
            self.pool = await aiomysql.create_pool(**DB_CONFIG, autocommit=True)

        async with self.pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute("""
                    INSERT INTO role_conditions (role_id, condition_type, threshold, cooldown_sec)
                    VALUES (%s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE condition_type=%s, threshold=%s, cooldown_sec=%s
                """, (role.id, condition, threshold, cooldown, condition, threshold, cooldown))
        await ctx.respond(f"✅ Role **{role.name}** set: {condition} >= {threshold}, cooldown {cooldown}s", ephemeral=True)

    @commands.slash_command(
    name="reset_role_condition",
    description="[Admin] Reset a role condition and all related tracking data"
    )
    @commands.has_permissions(administrator=True)
    @option("role", description="The role to reset", type=discord.Role)
    @option(
        "remove_role_from_users",
        description="Remove the role from all users",
        type=bool,
        required=False,
        default=True
    )
    async def reset_role_condition(
        self,
        ctx,
        role: discord.Role,
        remove_role_from_users: bool
    ):
        if not self.pool:
            self.pool = await aiomysql.create_pool(**DB_CONFIG, autocommit=True)

        async with self.pool.acquire() as conn:
            async with conn.cursor() as cur:

                # Prüfen ob Rolle existiert
                await cur.execute(
                    "SELECT condition_type FROM role_conditions WHERE role_id=%s",
                    (role.id,)
                )
                row = await cur.fetchone()

                if not row:
                    return await ctx.respond(
                        f"❌ No condition found for role **{role.name}**.",
                        ephemeral=True
                    )

                condition_type = row[0]

                # Condition löschen
                await cur.execute(
                    "DELETE FROM role_conditions WHERE role_id=%s",
                    (role.id,)
                )

                # Tracking löschen
                await cur.execute(
                    "DELETE FROM role_tracking WHERE role_id=%s",
                    (role.id,)
                )

                if condition_type == "voice":
                    await cur.execute("DELETE FROM voice_tracking")

                if condition_type == "stream":
                    await cur.execute("DELETE FROM livestream")

        # Rolle von allen Usern entfernen
        removed_count = 0
        if remove_role_from_users:
            for member in ctx.guild.members:
                if role in member.roles:
                    try:
                        await member.remove_roles(
                            role,
                            reason="Role condition reset"
                        )
                        removed_count += 1
                    except Exception:
                        pass

        await ctx.respond(
            f"✅ Role condition for **{role.name}** has been reset.\n"
            f"🧹 Tracking data cleared\n"
            f"👥 Role removed from **{removed_count}** users",
            ephemeral=True
        )

    # -------------------------------
    # Message tracking
    # -------------------------------
    @commands.Cog.listener()
    async def on_message(self, message):
        if message.author.bot:
            return

        now_ts = int(datetime.datetime.utcnow().timestamp())
        last_ts = self.msg_cache.get(message.author.id, 0)

        # Sicherstellen, dass der Pool initialisiert ist
        if not self.pool:
            self.pool = await aiomysql.create_pool(**DB_CONFIG, autocommit=True)

        async with self.pool.acquire() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cur:
                await cur.execute("""
                    SELECT role_id, threshold, cooldown_sec FROM role_conditions
                    WHERE condition_type='message'
                """)
                roles = await cur.fetchall()

                for r in roles:
                    if now_ts - last_ts < r["cooldown_sec"]:
                        continue

                    # Count messages
                    await cur.execute("""
                        SELECT COUNT(*) FROM role_tracking
                        WHERE user_id=%s AND role_id=%s
                    """, (message.author.id, r["role_id"]))
                    row = await cur.fetchone()
                    current_count = row["COUNT(*)"] if row else 0
                    current_count += 1

                    # Assign role if threshold reached
                    if current_count >= r["threshold"]:
                        role_obj = message.guild.get_role(r["role_id"])
                        if role_obj and role_obj not in message.author.roles:
                            try:
                                await message.author.add_roles(role_obj, reason="Message threshold reached")
                            except Exception:
                                pass
                        last_tracking = "message"
                    else:
                        last_tracking = None

                    # Update DB tracking
                    await cur.execute("""
                        INSERT INTO role_tracking (user_id, role_id, last_tracking)
                        VALUES (%s,%s,%s)
                        ON DUPLICATE KEY UPDATE last_tracking=%s
                    """, (message.author.id, r["role_id"], last_tracking, last_tracking))

        # Update cache
        self.msg_cache[message.author.id] = now_ts

    # -------------------------------
    # Livestream roles
    # -------------------------------
    async def track_streaming(self, member: discord.Member):
        activity = member.activity
        if not activity or activity.type != discord.ActivityType.streaming:
            return

        now = datetime.datetime.utcnow()
        month_year = f"{now.year}-{now.month:02d}"

        async with self.pool.acquire() as conn:
            async with conn.cursor(aiomysql.DictCursor) as cur:

                # Zeit hochzählen
                await cur.execute("""
                    INSERT INTO livestream (user_id, month_year, seconds_streamed)
                    VALUES (%s,%s,300)
                    ON DUPLICATE KEY UPDATE seconds_streamed = seconds_streamed + 300
                """, (member.id, month_year))

                # Streaming-Rollen prüfen
                await cur.execute("""
                    SELECT role_id, threshold FROM role_conditions
                    WHERE condition_type='stream'
                """)
                roles = await cur.fetchall()

                await cur.execute("""
                    SELECT seconds_streamed FROM livestream
                    WHERE user_id=%s AND month_year=%s
                """, (member.id, month_year))
                row = await cur.fetchone()

                if not row:
                    return

                for r in roles:
                    if row["seconds_streamed"] >= r["threshold"] * 3600:
                        role = member.guild.get_role(r["role_id"])
                        if role and role not in member.roles:
                            try:
                                await member.add_roles(role, reason="Streaming threshold reached")
                            except Exception as e:
                                print(f"Streaming role error: {e}")

    @tasks.loop(minutes=5)
    async def update_livestream_roles(self):
        if not self.pool:
            return  # Skip the task if the pool is not initialized
        await self.bot.wait_until_ready()
        for guild in self.bot.guilds:
            async with self.pool.acquire() as conn:
                async with conn.cursor(aiomysql.DictCursor) as cur:
                    for member in guild.members:
                        await self.track_streaming(member)

    # -------------------------------
    # Voice roles
    # -------------------------------
    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        # Prüfen ob Pool initialisiert ist
        if not self.pool:
            return

        if after.channel or before.channel:
            now = datetime.datetime.utcnow()
            month_year = f"{now.year}-{now.month:02d}"
            try:
                async with self.pool.acquire() as conn:
                    async with conn.cursor(aiomysql.DictCursor) as cur:
                        # Alle Voice-Rollen abrufen
                        await cur.execute("""
                            SELECT role_id, threshold FROM role_conditions
                            WHERE condition_type='voice'
                        """)
                        roles = await cur.fetchall()

                        # Tracking aktualisieren
                        for r in roles:
                            await cur.execute("""
                                INSERT INTO voice_tracking (user_id, month_year, seconds_in_voice)
                                VALUES (%s,%s,%s)
                                ON DUPLICATE KEY UPDATE seconds_in_voice = seconds_in_voice + %s
                            """, (member.id, month_year, 0, 0))
            except Exception as e:
                print(f"[Voice Tracking Fehler] {e}")

    @tasks.loop(minutes=5)
    async def update_voice_roles(self):
        if not self.pool:
            return  # Skip task until pool exists
        await self.bot.wait_until_ready()
        current_month = f"{datetime.datetime.utcnow().year}-{datetime.datetime.utcnow().month:02d}"

        # Sicherstellen, dass der Pool initialisiert ist
        if not self.pool:
            self.pool = await aiomysql.create_pool(**DB_CONFIG, autocommit=True)

        for guild in self.bot.guilds:
            try:
                async with self.pool.acquire() as conn:
                    async with conn.cursor(aiomysql.DictCursor) as cur:
                        for member in guild.members:
                            if member.voice and member.voice.channel:
                                # Update Voice Tracking: Sekundenzähler erhöhen
                                await cur.execute("""
                                    INSERT INTO voice_tracking (user_id, month_year, seconds_in_voice)
                                    VALUES (%s,%s,%s)
                                    ON DUPLICATE KEY UPDATE seconds_in_voice = seconds_in_voice + 300
                                """, (member.id, current_month, 300))

                                # Rollen prüfen
                                await cur.execute("""
                                    SELECT role_id, threshold FROM role_conditions
                                    WHERE condition_type='voice'
                                """)
                                roles = await cur.fetchall()
                                for r in roles:
                                    role_obj = guild.get_role(r["role_id"])
                                    
                                    # Prüfen, wie viele Sekunden der Benutzer im Voice-Channel war
                                    await cur.execute("""
                                        SELECT seconds_in_voice FROM voice_tracking
                                        WHERE user_id=%s AND month_year=%s
                                    """, (member.id, current_month))
                                    row = await cur.fetchone()

                                    if row and row["seconds_in_voice"] >= r["threshold"] * 3600:
                                        if role_obj and role_obj not in member.roles:
                                            try:
                                                await member.add_roles(role_obj, reason="Voice threshold reached")
                                            except Exception as e:
                                                print(f"Error adding role: {e}")

            except Exception as e:
                print(f"[Voice Update Task Fehler] {e}")

def setup(bot):
    cog = RoleManager(bot)
    bot.add_cog(cog)
    bot.loop.create_task(cog.cog_load()) 