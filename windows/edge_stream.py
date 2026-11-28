"""Incremental Edge MP3 decoding; no full-response file or external player."""
from __future__ import annotations

import asyncio
import time


class PlaybackStartedError(RuntimeError):
    """Do not replay already spoken text if the network fails mid-stream."""


async def speak(text, cfg, playing_path, report):
    import av
    import edge_tts
    import pygame
    from windows.audio_level import clear_level, write_pcm_level

    started = time.perf_counter()
    decoder = av.CodecContext.create('mp3', 'r')
    resampler = av.AudioResampler(format='s16', layout='mono', rate=24000)
    pending = bytearray()
    audio_level_path = playing_path.with_name("audio-level")
    # 180 ms gives the mixer time to queue the next buffer without waiting
    # for the whole utterance. Network iteration remains on the asyncio loop.
    block_size = 8640
    played = False
    received = False
    total_bytes = 0
    pygame.mixer.init(frequency=24000, size=-16, channels=1, buffer=512, allowedchanges=0)
    channel = pygame.mixer.Channel(0)
    channel.set_volume(max(0, min(100, int(cfg['MPV_PLAYBACK_VOLUME']))) / 100)

    async def submit(data):
        nonlocal played
        write_pcm_level(audio_level_path, data, max(0, min(100, int(cfg['MPV_PLAYBACK_VOLUME']))) / 100)
        sound = pygame.mixer.Sound(buffer=data)
        while channel.get_queue() is not None:
            await asyncio.sleep(0.005)
        channel.queue(sound)
        if not played:
            played = True
            playing_path.write_text(str(time.time()), encoding='ascii')
            report('EDGE_PLAY_START', elapsed_ms=round((time.perf_counter()-started)*1000))

    async def consume(frames):
        for frame in frames:
            for pcm in resampler.resample(frame):
                pending.extend(bytes(pcm.planes[0])[:pcm.samples * 2])
                while len(pending) >= block_size:
                    block = bytes(pending[:block_size])
                    del pending[:block_size]
                    await submit(block)

    try:
        request = edge_tts.Communicate(text, voice=cfg['EDGE_TTS_VOICE'],
            rate=cfg['EDGE_TTS_RATE'], volume=cfg['EDGE_TTS_VOLUME'], pitch=cfg['EDGE_TTS_PITCH'])
        async for chunk in request.stream():
            if chunk['type'] != 'audio':
                continue
            if not received:
                received = True
                report('EDGE_FIRST_CHUNK', elapsed_ms=round((time.perf_counter()-started)*1000))
            total_bytes += len(chunk['data'])
            for packet in decoder.parse(chunk['data']):
                await consume(decoder.decode(packet))
        report('EDGE_DOWNLOAD_DONE', elapsed_ms=round((time.perf_counter()-started)*1000), bytes=total_bytes)
        if not received:
            raise RuntimeError('Edge TTS не вернул аудио')
        for packet in decoder.parse(b''):
            await consume(decoder.decode(packet))
        await consume(decoder.decode(None))
        for pcm in resampler.resample(None):
            pending.extend(bytes(pcm.planes[0])[:pcm.samples * 2])
        if pending:
            await submit(bytes(pending))
        while channel.get_busy():
            await asyncio.sleep(0.01)
    except Exception as exc:
        if played:
            raise PlaybackStartedError(str(exc)) from exc
        raise
    finally:
        channel.stop()
        pygame.mixer.quit()
        playing_path.unlink(missing_ok=True)
        clear_level(audio_level_path)
