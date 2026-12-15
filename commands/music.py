import discord
from discord.ext import commands
import numpy as np
from utils.helpers import format_duration, valid_playlist_link
from utils.embeds import QueueEmbed, PageButtons
from utils.track import TrackInfo, search_track, fetch_playlist_tracks, get_audio_source, ensure_stream_url, make_source
import asyncio
import modules.spotify as spotify

JOIN_SOUND_URL = "https://www.youtube.com/watch?v=EVVp0J1-aU8"

class Music(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.music_queue = {}
        self.idle_counters = set()
        self.active_players = set()  # vc.token of voice clients with a running play_queue loop

    def get_queue(self, vc):
        """Queue for this voice connection; created on demand so it can never go missing."""
        return self.music_queue.setdefault(vc.token, [])

    async def connect(self, ctx, channel, voice):
        if voice is not None:
            return voice
        vc = await channel.connect()
        self.get_queue(vc)
        await ctx.send(f"> :musical_note: **Gary na área** :musical_note:\n> no canal `{channel.name}`")
        return vc

    @commands.command(name='join')
    async def join_command(self, ctx):
        author = ctx.author
        channel = author.voice.channel
        voice = discord.utils.get(self.bot.voice_clients, guild=ctx.guild)
        if voice:
            await ctx.send(":exclamation: O bot já está conectado!")
            return
        vc = await self.connect(ctx, channel, None)
        join_sound = TrackInfo(title='join', watch_url=JOIN_SOUND_URL, length=0, _yt_query=JOIN_SOUND_URL)
        try:
            vc.play(await get_audio_source(join_sound))
        except Exception as e:
            print(f"Falha ao tocar o som de entrada: {e}")
        await self.idle_disconnect(vc, ctx.channel)

    @commands.command(name='play')
    async def play_command(self, ctx, *, link: str):
        if ctx.author.voice is None:
            await ctx.send(":exclamation: Entre em um canal de voz primeiro, agente!")
            return
        channel = ctx.author.voice.channel
        voice = discord.utils.get(self.bot.voice_clients, guild=ctx.guild)

        if 'open.spotify.com/' in link:
            await self.handle_spotify_link(ctx, link, voice, channel)
        else:
            await self.handle_link(ctx, link, voice, channel)

    async def handle_spotify_link(self, ctx, link, voice, channel):
        try:
            name_playlist, playlist = await asyncio.to_thread(spotify.playlist_musics, link)
        except spotify.SpotifyError as e:
            print(f"[spotify] {e}")
            if ' 404 ' in str(e):
                await ctx.send(":question: Não consegui acessar essa playlist. Playlists criadas pelo próprio Spotify "
                               "(Top 50, This Is, Daily Mix...) e playlists privadas não são suportadas.")
            else:
                await ctx.send(":question: Ocorreu um erro ao acessar o Spotify!")
            return

        if not playlist:
            await ctx.send(":question: Não encontrei músicas nessa playlist/álbum!")
            return

        vc = await self.connect(ctx, channel, voice)
        curr_q = self.get_queue(vc)
        for music in playlist:
            curr_q.append({'from': 'spotify', 'obj': spotify.dict_to_object(music)})

        await ctx.send(f"> :arrow_double_down: **Adicionado à fila** : {len(playlist)} músicas de `{name_playlist}`")
        await self.play_queue(ctx, vc, curr_q)

    async def handle_link(self, ctx, link, voice, channel):
        is_playlist = valid_playlist_link(link)
        try:
            if not is_playlist:
                tracks = [await search_track(link)]
            else:
                playlist_title, tracks = await fetch_playlist_tracks(link)
        except Exception as e:
            print(f"[yt-dlp] falha ao buscar '{link}': {e}")
            await ctx.send(":question: Não consegui encontrar essa música!")
            return
        if not tracks:
            await ctx.send(":question: Ocorreu um erro inesperado com a playlist!")
            return

        vc = await self.connect(ctx, channel, voice)
        curr_q = self.get_queue(vc)
        was_empty = not curr_q
        for t in tracks:
            curr_q.append({'from': 'youtube', 'obj': t})

        if is_playlist:
            await ctx.send(f"> :arrow_double_down: **Adicionado à fila** : {len(tracks)} músicas de `{playlist_title}`")
        elif was_empty:
            await ctx.send(f"> :notes: **Tocando** :notes: : `{tracks[0].title}`")
        else:
            await ctx.send(f"> :arrow_double_down: **Adicionado à fila** [{len(curr_q)}] : `{tracks[0].title}`")

        await self.play_queue(ctx, vc, curr_q)

    async def resolve_spotify(self, entry):
        """Replace a Spotify queue entry's metadata with the matching YouTube track (in place)."""
        obj = entry['obj']
        artists = ", ".join(obj.artists)
        query = f"{obj.title} - {artists} (lyrics)"
        track = await search_track(query)
        # Play YouTube's audio, but keep showing Spotify's metadata in messages/queue.
        track.title = f"{obj.title} - {artists}" if artists else obj.title
        track.watch_url = obj.watch_url or track.watch_url
        track.length = obj.length or track.length
        entry['obj'] = track
        entry['from'] = 'youtube'

    async def _prepare(self, entry):
        if entry['from'] == 'spotify':
            await self.resolve_spotify(entry)
        await ensure_stream_url(entry['obj'])

    def prepare(self, entry):
        """Start (once) resolving an entry to a playable stream; returns the task."""
        task = entry.get('prep')
        if task is None or (task.done() and not task.cancelled() and task.exception() is None
                            and not entry['obj'].has_fresh_stream()):
            task = asyncio.create_task(self._prepare(entry))
            # Consume the exception if nobody awaits it (e.g. the entry got removed).
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
            entry['prep'] = task
        return task

    async def play_queue(self, ctx, vc, curr_q):
        # Only one player loop per voice connection; later calls just enqueue.
        if vc.token in self.active_players:
            return
        self.active_players.add(vc.token)
        try:
            if curr_q:
                self.prepare(curr_q[0])  # resolve while a non-queue sound (>join) finishes
            while vc.is_connected() and (vc.is_playing() or vc.is_paused()):
                await asyncio.sleep(0.5)

            while curr_q and vc.is_connected():
                entry = curr_q[0]
                try:
                    await self.prepare(entry)
                    vc.play(make_source(entry['obj']))
                except Exception as e:
                    print(f"[music] falha ao tocar '{entry['obj'].title}': {e}")
                    await ctx.send(f":warning: Não consegui tocar `{entry['obj'].title}`, pulando...")
                    if curr_q and curr_q[0] is entry:
                        curr_q.pop(0)
                    continue

                # Prefetch the next track while this one plays.
                if len(curr_q) > 1:
                    self.prepare(curr_q[1])

                while vc.is_playing() or vc.is_paused():
                    await asyncio.sleep(0.5)
                    if len(curr_q) > 1 and curr_q[0] is entry:
                        self.prepare(curr_q[1])  # queue may have changed (>play, >move, >shuffle)

                if curr_q and curr_q[0] is entry:
                    curr_q.pop(0)
        finally:
            self.active_players.discard(vc.token)

        if vc.is_connected():
            await self.idle_disconnect(vc, ctx.channel)

    @commands.command(name='queue')
    async def queue_command(self, ctx):
        voice = discord.utils.get(self.bot.voice_clients, guild=ctx.guild)
        if voice is None or not self.get_queue(voice):
            await ctx.send("A fila de reprodução está vazia!")
            return
        queue_embed = QueueEmbed(7, self.get_queue(voice))
        main_msg = await ctx.send(content=":clock9: Carregando...")
        queue_view = PageButtons(main_msg, queue_embed)
        await main_msg.edit(content="", embed=queue_embed.embed, view=queue_view)

    @commands.command(name='skip')
    async def skip_command(self, ctx):
        voice = discord.utils.get(self.bot.voice_clients, guild=ctx.guild)
        if voice is None:
            await ctx.send(":exclamation: O bot não está tocando nenhuma música no momento")
            return
        if len(self.get_queue(voice)) > 1:
            await ctx.send(f":fast_forward: **Pulando para**: `{self.get_queue(voice)[1]['obj'].title}`")
        else:
            await ctx.send(":arrow_down_small: A fila de reprodução chegou ao fim!")
        voice.stop()

    @commands.command(name='pause')
    async def pause_command(self, ctx):
        voice = discord.utils.get(self.bot.voice_clients, guild=ctx.guild)
        if voice is None:
            await ctx.send(":exclamation: O bot não está tocando nenhuma música no momento")
            return
        voice.pause()
        await ctx.send(":pause_button: Música pausada")

    @commands.command(name='resume')
    async def resume_command(self, ctx):
        voice = discord.utils.get(self.bot.voice_clients, guild=ctx.guild)
        if voice is None:
            await ctx.send(":exclamation: O bot não está tocando nenhuma música no momento")
            return
        voice.resume()
        await ctx.send(":arrow_forward: Música despausada")

    @commands.command(name='shuffle')
    async def shuffle_command(self, ctx):
        voice = discord.utils.get(self.bot.voice_clients, guild=ctx.guild)
        if voice is None:
            await ctx.send(":exclamation: O bot não está tocando nenhuma música no momento")
            return
        if len(self.get_queue(voice)) > 1:
            mq_slice = self.get_queue(voice)[1:]
            np.random.shuffle(mq_slice)
            self.get_queue(voice)[1:] = mq_slice
            await ctx.send(":twisted_rightwards_arrows: A fila de reprodução foi embaralhada!")
        else:
            await ctx.send(":exclamation: A fila é pequena demais para ser embaralhada!")

    @commands.command(name='move')
    async def move_command(self, ctx, num_at: int, num_to: int):
        voice = discord.utils.get(self.bot.voice_clients, guild=ctx.guild)
        if voice is None:
            await ctx.send(":exclamation: O bot não está tocando nenhuma música no momento")
            return
        if 1 < num_at <= len(self.get_queue(voice)) and 1 < num_to <= len(self.get_queue(voice)):
            music_at = self.get_queue(voice).pop(num_at - 1)
            self.get_queue(voice).insert(num_to - 1, music_at)
            await ctx.send(f":left_right_arrow: **Movendo** `{music_at['obj'].title}` **para** `{num_to}`")
        else:
            await ctx.send(":exclamation: Há números de posição maiores que a fila ou menores que 2")

    @commands.command(name='leave')
    async def leave_command(self, ctx):
        voice = discord.utils.get(self.bot.voice_clients, guild=ctx.guild)
        if voice:
            voice.stop()
            queue = self.music_queue.pop(voice.token, None)
            if queue:
                queue.clear()
            await voice.disconnect()
        else:
            await ctx.send("O bot não está conectado!")

    @commands.command(name='remove')
    async def remove_command(self, ctx, position: int):
        voice = discord.utils.get(self.bot.voice_clients, guild=ctx.guild)
        if voice is None:
            await ctx.send(":exclamation: O bot não está tocando nenhuma música no momento")
            return
        if 1 < position <= len(self.get_queue(voice)):
            music = self.get_queue(voice).pop(position - 1)
            await ctx.send(f":hash: **Removendo** `{music['obj'].title}` da lista de reprodução!")
        else:
            await ctx.send(":exclamation: O número da posição é maior que a fila ou menor que 2!")

    async def idle_disconnect(self, vc, channel):
        channel_id = vc.channel.id
        if channel_id not in self.idle_counters:
            self.idle_counters.add(channel_id)
            counter = 0
            while counter < 150:
                await asyncio.sleep(1)
                if not vc.is_connected():
                    break
                if not vc.is_playing() and not vc.is_paused():
                    counter += 1
                else:
                    counter = 0
            if vc.is_connected():
                await channel.send(":zzz: Você ainda está aí, agente? Vou me retirar da missão por enquanto. É só me chamar, caso precise!")
                await vc.disconnect()
            self.music_queue.pop(vc.token, None)
            self.idle_counters.discard(channel_id)

def setup(bot):
    bot.add_cog(Music(bot))

