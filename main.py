import discord
from discord.ext import commands, tasks
import yt_dlp
import asyncio
import json
import datetime
import threading
import logging
import os
import sys
import time
import signal

# --- إعدادات الكتم التام ---
logging.getLogger('discord').setLevel(logging.CRITICAL)
logging.getLogger('yt_dlp').setLevel(logging.CRITICAL)

class QuietLogger:
    def debug(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass

LIKES_FILE = 'user_likes.json'

def load_likes_database():
    if not os.path.exists(LIKES_FILE):
        with open(LIKES_FILE, 'w', encoding='utf-8') as f: json.dump({}, f)
        return {}
    try:
        with open(LIKES_FILE, 'r', encoding='utf-8') as f: return json.load(f)
    except: return {}

def save_to_database(data):
    with open(LIKES_FILE, 'w', encoding='utf-8') as f: json.dump(data, f, indent=4, ensure_ascii=False)

try:
    with open('config.json', 'r', encoding='utf-8') as f: config = json.load(f)
except: sys.exit("❌ config.json missing!")

all_bots = []

FILTERS_DATA = {
    "None": {"ffmpeg": "dynaudnorm", "desc": "صوت طبيعي"},
    "Bass Boost": {"ffmpeg": "bass=g=15,dynaudnorm", "desc": "بيس قوي"},
    "Nightcore": {"ffmpeg": "asetrate=44100*1.25,aresample=44100,atempo=1.0", "desc": "سريع"},
    "Slowed": {"ffmpeg": "aecho=0.8:0.9:1000:0.3,atempo=0.82,asetrate=44100*0.9,lowpass=f=3000", "desc": "هدوء"},
    "8D Audio": {"ffmpeg": "apulsator=hz=0.08,aecho=0.8:0.88:60:0.4,extrastereo=m=2.5", "desc": "محيطي"} 
}

def run_bot(bot_index):
    try:
        bot_cfg = config['bots'][bot_index]
        TOKEN, VOICE_ID = bot_cfg['TOKEN'], int(bot_cfg['VOICE_CHANNEL_ID'])
        BOT_NAME = bot_cfg.get('NAME', f'Echo {bot_index+1}')
    except: return

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    intents = discord.Intents.default()
    intents.message_content = True
    bot = commands.Bot(command_prefix=['p ', 'ش '], intents=intents, help_command=None, loop=loop)
    bot.bot_name = BOT_NAME
    all_bots.append(bot)

    class BotState:
        def __init__(self):
            self.queue, self.vol, self.filter = [], 0.1, "None"
            self.autoplay, self.is_switching = False, False
            self.current_info, self.msg, self.start_time, self.elapsed = None, None, 0, 0

    st = BotState()
    bot.state = st
    next_song_event = asyncio.Event()
    ytdl = yt_dlp.YoutubeDL({'format': 'bestaudio/best', 'quiet': True, 'no_warnings': True, 'logger': QuietLogger()})

    def create_embed(info, elapsed=0):
        embed = discord.Embed(title=f"Now Playing: {info['title']}", url=info['url'], color=0x5865F2)
        total_sec = info.get('duration_raw', 1)
        progress = min(elapsed / (total_sec if total_sec > 0 else 1), 1.0)
        bar = "▬" * int(progress * 15) + "⚪" + "▬" * (15 - int(progress * 15))
        curr_str = str(datetime.timedelta(seconds=int(elapsed)))
        total_str = info.get('duration', '00:00')
        embed.set_author(name=f"{BOT_NAME}", icon_url="https://i.imgur.com/pZfA0zS.gif")
        embed.description = f"\n`{curr_str}`  {bar}  `{total_str}`\n"
        embed.add_field(name="🎙️ Artist", value=f"`{info.get('artist', 'Unknown')}`", inline=True)
        embed.add_field(name="🎛️ Filter", value=f"`{st.filter}`", inline=True)
        embed.add_field(name="🔊 Volume", value=f"`{int(st.vol*100)}%`", inline=True)
        if info.get('thumbnail'): embed.set_image(url=info['thumbnail'])
        embed.set_footer(text="© 2026 Echo Community | Premium Quality")
        return embed

    async def play_music(ctx):
        vc = ctx.voice_client
        while True:
            if not st.queue:
                if st.msg:
                    try: await st.msg.delete()
                    except: pass
                    st.msg = None
                break
            track = st.queue.pop(0)
            st.current_info = track
            try:
                res = await bot.loop.run_in_executor(None, lambda: ytdl.extract_info(track['url'], download=False))
                if not track.get('thumbnail'): track['thumbnail'] = res.get('thumbnail')
                st.elapsed, st.start_time = 0, time.time()
                db = load_likes_database()
                is_fav = any(i['url'] == track['url'] for i in db.get(str(ctx.author.id), []))
                view = DJView(vc, st, next_song_event, ytdl, create_embed, is_fav)
                vc.play(discord.PCMVolumeTransformer(discord.FFmpegPCMAudio(res['url'], 
                        before_options='-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5',
                        options=f'-vn -af "{FILTERS_DATA[st.filter]["ffmpeg"]}"'), volume=st.vol), 
                        after=lambda e: bot.loop.call_soon_threadsafe(next_song_event.set))
                if st.msg:
                    try: await st.msg.delete()
                    except: pass
                st.msg = await ctx.send(embed=create_embed(track), view=view)
                while vc.is_playing() or vc.is_paused() or st.is_switching:
                    await asyncio.sleep(4)
                    if vc.is_playing() and not st.is_switching:
                        st.elapsed = time.time() - st.start_time
                        try: await st.msg.edit(embed=create_embed(track, st.elapsed))
                        except: pass
                await next_song_event.wait(); next_song_event.clear()
            except: continue

    @tasks.loop(seconds=10)
    async def auto_join():
        try:
            ch = bot.get_channel(VOICE_ID) or await bot.fetch_channel(VOICE_ID)
            if not discord.utils.get(bot.voice_clients, guild=ch.guild): await ch.connect(self_deaf=True)
        except: pass

    @bot.event
    async def on_ready():
        if not auto_join.is_running(): auto_join.start()
        
        # --- إضافة ميزة "يشاهد الآن" (Activity Status) مثل الصورة ---
        activity = discord.Activity(type=discord.ActivityType.watching, name="Echo On Top 💎")
        await bot.change_presence(status=discord.Status.online, activity=activity)

    @bot.event
    async def on_message(message):
        if message.author.bot: return
        content = message.content.strip()
        prefix = next((p for p in ['p ', 'ش '] if content.startswith(p)), None)
        if not prefix: return
        if not message.author.voice or message.author.voice.channel.id != VOICE_ID: return
        query = content[len(prefix):].strip()
        if not query: return
        try: await message.delete()
        except: pass
        vc = discord.utils.get(bot.voice_clients, guild=message.guild) or await bot.get_channel(VOICE_ID).connect(self_deaf=True)
        ctx = await bot.get_context(message)

        if "http" in query:
            data = await bot.loop.run_in_executor(None, lambda: ytdl.extract_info(query, download=False))
            st.queue.append({'url': query, 'title': data['title'], 'artist': data.get('uploader'), 'duration_raw': data.get('duration', 0), 'duration': str(datetime.timedelta(seconds=data.get('duration', 0))), 'thumbnail': data.get('thumbnail')})
            if not vc.is_playing(): bot.loop.create_task(play_music(ctx))
        else:
            data = await bot.loop.run_in_executor(None, lambda: ytdl.extract_info(f"ytsearch5:{query}", download=False))
            if data and data['entries']:
                valid = [r for r in data['entries'] if r]
                view = discord.ui.View(timeout=30)
                opts = [discord.SelectOption(label=f"{i+1}. {r['title'][:50]}", value=str(i)) for i, r in enumerate(valid)]
                sel = discord.ui.Select(placeholder="🔍 Select the song...", options=opts)
                async def cb(i):
                    if i.user.id != message.author.id: return
                    res = valid[int(i.data['values'][0])]
                    st.queue.append({'url': res['webpage_url'], 'title': res['title'], 'artist': res.get('uploader'), 'duration_raw': res.get('duration', 0), 'duration': res.get('duration_string'), 'thumbnail': res.get('thumbnail')})
                    await i.message.delete()
                    if not vc.is_playing(): bot.loop.create_task(play_music(ctx))
                sel.callback = cb; view.add_item(sel)
                await message.channel.send(f"Search results for **{query}**:", view=view, delete_after=30)

    async def cleanup():
        if st.msg:
            try: await st.msg.delete()
            except: pass
        for vc in bot.voice_clients: await vc.disconnect(force=True)
        await bot.close()

    bot.cleanup = cleanup
    loop.run_until_complete(bot.start(TOKEN))

class DJView(discord.ui.View):
    def __init__(self, vc, st, next_song_event, ytdl, create_embed, is_fav):
        super().__init__(timeout=None)
        self.vc, self.st, self.next_song_event, self.ytdl, self.create_embed = vc, st, next_song_event, ytdl, create_embed
        if is_fav: self.like_btn.style = discord.ButtonStyle.danger

    @discord.ui.button(emoji="⏮️", style=discord.ButtonStyle.primary)
    async def prev(self, intr, btn): await intr.response.defer()
    @discord.ui.button(emoji="🔉", style=discord.ButtonStyle.gray)
    async def vol_down(self, intr, btn):
        self.st.vol = max(0.0, self.st.vol - 0.05)
        if self.vc.source: self.vc.source.volume = self.st.vol
        await intr.response.edit_message(embed=self.create_embed(self.st.current_info, self.st.elapsed))
    @discord.ui.button(emoji="⏸️", style=discord.ButtonStyle.primary)
    async def pp(self, intr, btn):
        if self.vc.is_playing(): self.vc.pause(); btn.emoji = "▶️"
        else: self.vc.resume(); btn.emoji = "⏸️"
        await intr.response.edit_message(view=self)
    @discord.ui.button(emoji="🔊", style=discord.ButtonStyle.gray)
    async def vol_up(self, intr, btn):
        self.st.vol = min(1.0, self.st.vol + 0.05)
        if self.vc.source: self.vc.source.volume = self.st.vol
        await intr.response.edit_message(embed=self.create_embed(self.st.current_info, self.st.elapsed))
    @discord.ui.button(emoji="⏭️", style=discord.ButtonStyle.primary)
    async def skip(self, intr, btn): self.vc.stop(); await intr.response.defer()

    @discord.ui.button(emoji="❤️", style=discord.ButtonStyle.gray, row=1)
    async def like_btn(self, intr, btn):
        db = load_likes_database(); u_id = str(intr.user.id)
        if u_id not in db: db[u_id] = []
        exists = next((i for i in db[u_id] if i['url'] == self.st.current_info['url']), None)
        if exists: db[u_id].remove(exists); btn.style = discord.ButtonStyle.gray
        else:
            db[u_id].append({'url': self.st.current_info['url'], 'title': self.st.current_info['title'], 'artist': self.st.current_info.get('artist'), 'duration_raw': self.st.current_info.get('duration_raw'), 'duration': self.st.current_info.get('duration'), 'thumbnail': self.st.current_info.get('thumbnail')})
            btn.style = discord.ButtonStyle.danger
        save_to_database(db); await intr.response.edit_message(view=self)

    @discord.ui.button(emoji="📜", style=discord.ButtonStyle.gray, row=1)
    async def playlist_btn(self, intr, btn):
        db = load_likes_database(); favs = db.get(str(intr.user.id), [])
        if not favs: return await intr.response.send_message("❌", ephemeral=True)
        view = discord.ui.View(); opts = [discord.SelectOption(label=s['title'][:50], value=str(i)) for i, s in enumerate(favs[-25:])]
        sel = discord.ui.Select(placeholder="🎵 Favorites...", options=opts)
        async def p_cb(i):
            song = favs[-25:][int(i.data['values'][0])]
            self.st.queue.append(song); await i.response.send_message(f"✅ {song['title']}", ephemeral=True)
            if not self.vc.is_playing(): i.client.loop.create_task(play_music(await i.client.get_context(i.message)))
        sel.callback = p_cb; view.add_item(sel); await intr.response.send_message("🎶 Favorites:", view=view, ephemeral=True)

    @discord.ui.button(emoji="🔄", style=discord.ButtonStyle.danger, row=1)
    async def toggle_ap(self, intr, btn):
        self.st.autoplay = not self.st.autoplay
        btn.style = discord.ButtonStyle.success if self.st.autoplay else discord.ButtonStyle.danger
        await intr.response.edit_message(view=self)

    @discord.ui.button(label="Filters", emoji="🪄", style=discord.ButtonStyle.gray, row=1)
    async def filters(self, intr, btn):
        opts = [discord.SelectOption(label=k, value=k) for k in FILTERS_DATA.keys()]
        view = discord.ui.View(); sel = discord.ui.Select(placeholder="🪄 Filters", options=opts)
        async def f_cb(i):
            self.st.is_switching = True; self.st.filter = i.data['values'][0]; await i.response.defer()
            curr = int(time.time() - self.st.start_time)
            res = await i.client.loop.run_in_executor(None, lambda: self.ytdl.extract_info(self.st.current_info['url'], download=False))
            self.vc.stop()
            self.vc.play(discord.PCMVolumeTransformer(discord.FFmpegPCMAudio(res['url'], before_options=f'-reconnect 1 -reconnect_streamed 1 -ss {curr}', options=f'-vn -af "{FILTERS_DATA[self.st.filter]["ffmpeg"]}"'), volume=self.st.vol), after=lambda e: i.client.loop.call_soon_threadsafe(self.next_song_event.set))
            self.st.start_time = time.time() - curr
            self.st.is_switching = False; await i.followup.send(f"✅ Applied: {self.st.filter}", ephemeral=True)
        sel.callback = f_cb; view.add_item(sel); await intr.response.send_message("🪄 Filters:", view=view, ephemeral=True)

def signal_handler(sig, frame):
    for bot in all_bots: bot.loop.create_task(bot.cleanup())
    time.sleep(2); sys.exit(0)

if __name__ == "__main__":
    signal.signal(signal.SIGINT, signal_handler)
    os.system('cls' if os.name == 'nt' else 'clear')
    load_likes_database()
    print(r"""
    ███████╗ ██████╗██╗  ██╗ ██████╗      ██████╗ ██████╗ ███╗   ███╗███╗   ███╗██╗   ██╗███╗   ██╗██╗████████╗██╗   ██╗
    ██╔════╝██╔════╝██║  ██║██╔═══██╗    ██╔════╝██╔═══██╗████╗ ████║████╗ ████║██║   ██║████╗  ██║██║╚══██╔══╝╚██╗ ██╔╝
    █████╗  ██║     ███████║██║   ██║    ██║     ██║   ██║██╔████╔██║██╔████╔██║██║   ██║██╔██╗ ██║██║   ██║    ╚████╔╝ 
    ██╔══╝  ██║     ██╔══██║██║   ██║    ██║     ██║   ██║██║╚██╔╝██║██║╚██╔╝██║██║   ██║██║╚██╗██║██║   ██║     ╚██╔╝  
    ███████╗╚██████╗██║  ██║╚██████╔╝    ╚██████╗╚██████╔╝██║ ╚═╝ ██║██║ ╚═╝ ██║╚██████╔╝██║ ╚████║██║   ██║      ██║   
    ╚══════╝ ╚═════╝╚═╝  ╚═╝ ╚═════╝      ╚═════╝ ╚═════╝ ╚═╝     ╚═╝╚═╝     ╚═╝ ╚═════╝ ╚═╝  ╚═══╝╚═╝   ╚═╝      ╚═╝   
    """)
    print(" " * 30 + "💎 ECHO COMMUNITY - MUSIC SYSTEM 💎")
    print(" " * 28 + "═" * 45)
    for i, bot_cfg in enumerate(config['bots']):
        b_name = bot_cfg.get('NAME', f'Echo {i+1}')
        print(f" {i+1:02}   │ 🎵 {b_name:<18} │ 🟢 ONLINE     │ 🆔 {bot_cfg['VOICE_CHANNEL_ID']}")
        threading.Thread(target=run_bot, args=(i,), daemon=True).start()
        time.sleep(0.5)
    print(" ─────┴──────────────────────┴──────────────┴───────────────────────────")
    while True: time.sleep(1)