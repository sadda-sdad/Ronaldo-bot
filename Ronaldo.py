import discord
from discord.ext import commands
import yt_dlp
import asyncio

# ----------------- CONFIG -----------------
intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True
bot = commands.Bot(command_prefix="R!", intents=intents)

YDL_OPTS = {
    "format": "bestaudio/best",
    "quiet": True,
    "default_search": "auto",
    "noplaylist": True,
    "nocheckcertificate": True,
}

FFMPEG_OPTS = {
    "before_options": "-nostdin -reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5",
    "options": "-vn"
}

# ----------------- STATE -----------------
queue = {}
volume = {}
panel_message = {}
now_playing = {}
song_duration = {}
song_start = {}
paused_at = {}
time_task = {}
panel_owner = {}           # คนที่เปิด panel/เล่นเพลง
current_player_owner = {}  # เจ้าของเพลงปัจจุบัน
panel_locked = {}          # True = ล็อคคนอื่น, False = ปลดล็อคทุกคน

# ----------------- UTILS -----------------
def fmt(sec):
    m = sec // 60
    s = sec % 60
    return f"{m:02}:{s:02}"

# ----------------- YTDLP -----------------
class YTDLSource(discord.PCMVolumeTransformer):
    def __init__(self, source, *, data, vol):
        super().__init__(source, volume=vol)
        self.title = data.get("title", "ไม่ทราบชื่อ")
        self.duration = int(data.get("duration", 0))
        self.thumbnail = data.get("thumbnail")

    @classmethod
    async def from_url(cls, url, loop, vol):
        loop = loop or asyncio.get_event_loop()
        with yt_dlp.YoutubeDL(YDL_OPTS) as ydl:
            data = await loop.run_in_executor(None, lambda: ydl.extract_info(url, download=False))
            if "entries" in data:
                data = data["entries"][0]
            return cls(
                discord.FFmpegPCMAudio(data["url"], **FFMPEG_OPTS),
                data=data,
                vol=vol
            )

# ----------------- PANEL UPDATE -----------------
async def update_panel(gid, status: str = None):
    player = now_playing.get(gid)
    title = player.title if player else "​【 𝅘𝅥𝅮 ยังไม่มีเพลง 】"
    elapsed = int(asyncio.get_running_loop().time() - song_start.get(gid,0)) if song_start.get(gid) else 0
    total = song_duration.get(gid,0)
    
    embed = discord.Embed(
        title="​【 𝅘𝅥𝅮  กำลังเล่น 】" if player else "​𝅘𝅥𝅮 หยุดเพลง",
        description=f"**{title}**\n⏱ {fmt(elapsed)} / {fmt(total)}\n{status or ''}",
        color=0x3498db
    )
    if player and hasattr(player, "thumbnail") and player.thumbnail:
        embed.set_thumbnail(url=player.thumbnail)
    if gid in panel_message:
        await panel_message[gid].edit(embed=embed)

# ----------------- TIME UPDATE -----------------
async def time_updater(gid):
    try:
        while True:
            await asyncio.sleep(1)
            if gid not in song_start or gid not in panel_message:
                break
            await update_panel(gid)
    except asyncio.CancelledError:
        pass

# ----------------- PLAY NEXT -----------------
async def play_next(ctx):
    vc = ctx.guild.voice_client
    gid = ctx.guild.id
    if not vc:
        return

    if queue.get(gid):
        url = queue[gid].pop(0)
        player = await YTDLSource.from_url(url, bot.loop, volume.get(gid, 0.5))
        now_playing[gid] = player
        song_duration[gid] = player.duration
        song_start[gid] = asyncio.get_running_loop().time()

        # ตั้งเจ้าของเพลงปัจจุบัน
        current_player_owner[gid] = panel_owner.get(gid)
        panel_locked[gid] = True

        await update_panel(gid)

        if gid in time_task:
            time_task[gid].cancel()
        time_task[gid] = asyncio.create_task(time_updater(gid))

        def after_play(err):
            if err:
                print(f"Player error: {err}")
            fut = asyncio.run_coroutine_threadsafe(play_next(ctx), bot.loop)
            try:
                fut.result()
            except Exception as e:
                print(f"Error in after callback: {e}")
            # ปลดล็อคทุกคนเมื่อเพลงจบ
            panel_locked[gid] = False
            current_player_owner.pop(gid, None)
            asyncio.run_coroutine_threadsafe(update_panel(gid, "𝅘𝅥𝅮 เพลงจบแล้ว"), bot.loop)

        vc.play(player, after=after_play)

    else:
        if vc:
            await vc.disconnect()
        now_playing.pop(gid, None)
        song_start.pop(gid, None)
        song_duration.pop(gid, None)
        panel_locked[gid] = False
        current_player_owner.pop(gid, None)
        await update_panel(gid, "𝅘𝅥𝅮 หยุดเพลงแล้ว")

# ----------------- MODALS -----------------
class AddSongModal(discord.ui.Modal, title="​【  เพิ่มเพลง​  】"):
    song = discord.ui.TextInput(label="ชื่อเพลง หรือ ลิ้งurl", required=True)

    def __init__(self, ctx):
        super().__init__(timeout=None)
        self.ctx = ctx

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        gid = interaction.guild.id
        queue.setdefault(gid, []).append(self.song.value)

        vc = interaction.guild.voice_client
        if not vc:
            if interaction.user.voice and interaction.user.voice.channel:
                vc = await interaction.user.voice.channel.connect()
                volume[gid] = 0.5
            else:
                await interaction.followup.send("❌ คุณไม่ได้อยู่ในช่องเสียง", ephemeral=True)
                return

        if not vc.is_playing():
            await play_next(self.ctx)

        await interaction.followup.send("✅ เพิ่มเพลงเรียบร้อยแล้ว", ephemeral=True)

class VolumeModal(discord.ui.Modal, title="​​【 🔊 𝐕𝐎𝐋 ตั้งค่าเสียง 0-100 "):
    vol = discord.ui.TextInput(label="ระดับเสียง", placeholder="0-100", required=True)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            v = int(self.vol.value)
            if not 0 <= v <= 100:
                raise ValueError
            gid = interaction.guild.id
            volume[gid] = v / 100
            vc = interaction.guild.voice_client
            if vc and hasattr(vc,"source") and vc.source:
                vc.source.volume = volume[gid]
            await interaction.response.send_message(f"🔊 ตั้งเสียงเป็น {v}%", ephemeral=True)
        except:
            await interaction.response.send_message("❌ กรุณาใส่ตัวเลข 0-100 เท่านั้น", ephemeral=True)

# ----------------- PANEL -----------------
class MusicPanel(discord.ui.View):
    def __init__(self, ctx):
        super().__init__(timeout=None)
        self.ctx = ctx

    # 🔑 interaction_check ล็อคทุกปุ่มสำหรับคนอื่น
    async def interaction_check(self, interaction: discord.Interaction):
        gid = interaction.guild.id
        owner = current_player_owner.get(gid)  # เจ้าของเพลงปัจจุบัน
        if panel_locked.get(gid, False) and interaction.user.id != owner:
            await interaction.response.send_message(
                "❌ คุณไม่ได้เปิดเพลง กรุณารอเพลงจบ", ephemeral=True
            )
            return False
        return True

    @discord.ui.button(label="​【​ ✚ 𝐀𝐃𝐃 เพิ่มเพลง 】", style=discord.ButtonStyle.secondary)
    async def add(self, interaction, _):
        await interaction.response.send_modal(AddSongModal(self.ctx))

    @discord.ui.button(label="​​【​ ⏯ 𝐏𝐋𝐀𝐘-𝐒𝐓𝐎𝐏 หยุด/เล่นต่อ 】", style=discord.ButtonStyle.primary)
    async def pause(self, interaction, _):
        vc = interaction.guild.voice_client
        gid = interaction.guild.id
        if vc:
            if vc.is_playing():
                paused_at[gid] = asyncio.get_running_loop().time()
                vc.pause()
            else:
                p = paused_at.pop(gid, None)
                if p:
                    song_start[gid] += asyncio.get_running_loop().time() - p
                vc.resume()
        await update_panel(gid)

    @discord.ui.button(label="​【 ⏭ 𝐒𝐊𝐈𝐏 ข้ามเพลง 】", style=discord.ButtonStyle.danger)
    async def skip(self, interaction, _):
        vc = interaction.guild.voice_client
        if vc:
            vc.stop()
        await update_panel(interaction.guild.id)

    @discord.ui.button(label="​​【  ⏹️ 𝐒𝐓𝐎𝐏 หยุดสนิท​】", style=discord.ButtonStyle.danger)
    async def stop(self, interaction, _):
        vc = interaction.guild.voice_client
        gid = interaction.guild.id
        if vc:
            await vc.disconnect()
        now_playing.pop(gid, None)
        song_start.pop(gid, None)
        song_duration.pop(gid, None)
        panel_locked[gid] = False
        current_player_owner.pop(gid, None)
        await update_panel(gid)

    @discord.ui.button(label="​​【 🔊 𝐕𝐎𝐋 ตั้งค่าเสียง 】", style=discord.ButtonStyle.success)
    async def vol(self, interaction, _):
        await interaction.response.send_modal(VolumeModal())

    @discord.ui.button(label="​​【 📋 𝐐𝐔𝐄𝐔𝐄 ดูคิวเพลง 】", style=discord.ButtonStyle.secondary)
    async def queue_list(self, interaction, _):
        gid = interaction.guild.id
        q = queue.get(gid, [])
        if not q:
            await interaction.response.send_message("​​【 📋 𝐐𝐔𝐄𝐔𝐄 คิวว่าง 】", ephemeral=True)
            return
        desc = ""
        for i, song in enumerate(q, start=1):
            desc += f"{i}. {song}\n"
        embed = discord.Embed(
            title="​​【 📋 𝐐𝐔𝐄𝐔𝐄 คิวเพลงปัจจุบัน 】",
            description=desc,
            color=0x1abc9c
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

# ----------------- COMMANDS -----------------
@bot.command()
async def join(ctx):
    if ctx.author.voice:
        await ctx.author.voice.channel.connect()
        volume[ctx.guild.id] = 0.5

@bot.command()
async def play(ctx, *, q):
    queue.setdefault(ctx.guild.id,[]).append(q)
    panel_owner[ctx.guild.id] = ctx.author.id  # คนเปิดเพลงคือเจ้าของ
    if not ctx.voice_client:
        await ctx.invoke(bot.get_command("join"))
    if not ctx.voice_client.is_playing():
        await play_next(ctx)

@bot.command()
async def panel(ctx):
    panel_owner[ctx.guild.id] = ctx.author.id  # คนสร้าง panel เป็นเจ้าของ
    embed = discord.Embed(title="​【 𝅘𝅥𝅮 กำลังเล่น 】", description="​【 ยังไม่มีเพลง 】", color=0x3498db)
    msg = await ctx.send(embed=embed, view=MusicPanel(ctx))
    panel_message[ctx.guild.id] = msg
    panel_locked[ctx.guild.id] = False  # เริ่มต้นปลดล็อค

# ----------------- RUN -----------------
bot.run("YOUR_DISCORD_TOKEN_HERE")  # <-- ใส่ Token ของบอท