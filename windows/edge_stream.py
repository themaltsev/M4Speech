"""Incremental Edge MP3 decoding; no full-response file or external player."""
from __future__ import annotations

import asyncio
import time


class FirstAudioTimeout(TimeoutError):
    """The service did not deliver audio within the startup budget."""


async def audio_chunks(stream, first_timeout, report):
    """Bound time to first audio, including connection and metadata-only frames."""
    deadline = asyncio.get_running_loop().time() + first_timeout
    received = False
    try:
        while True:
            try:
                if received:
                    chunk = await anext(stream)
                else:
                    remaining = deadline - asyncio.get_running_loop().time()
                    if remaining <= 0:
                        raise asyncio.TimeoutError
                    chunk = await asyncio.wait_for(anext(stream), remaining)
            except StopAsyncIteration:
                return
            except asyncio.TimeoutError as exc:
                if received:
                    raise
                report("EDGE_FIRST_AUDIO_TIMEOUT", timeout_seconds=first_timeout)
                raise FirstAudioTimeout(f"Edge TTS: нет аудио за {first_timeout:g} с") from exc
            if chunk["type"] == "audio" and chunk.get("data"):
                received = True
                yield chunk
    finally:
        await stream.aclose()


class PlaybackStartedError(RuntimeError):
    """Do not replay already spoken text if the network fails mid-stream."""


async def speak(text, cfg, playing_path, report):
    import av
    import edge_tts
    import pygame
    from windows.audio_level import clear_level

    started = time.perf_counter()
    decoder = av.CodecContext.create('mp3', 'r')
    pending = bytearray()
    audio_level_path = playing_path.with_name("audio-level")
    # 180 ms gives the mixer time to queue the next buffer without waiting
    # for the whole utterance. Network iteration remains on the asyncio loop.
    block_size = 8640
    played = False
    received = False
    total_bytes = 0
    try:
        pygame.mixer.init(frequency=24000, size=-16, channels=1, buffer=512, allowedchanges=0)
    except pygame.error:
        # Some Windows endpoints reject mono/24 kHz. Use their negotiated format.
        pygame.mixer.quit()
        report("EDGE_MIXER_FALLBACK")
        pygame.mixer.init(frequency=48000, size=-16, channels=2, buffer=1024,
                          allowedchanges=pygame.AUDIO_ALLOW_FREQUENCY_CHANGE | pygame.AUDIO_ALLOW_CHANNELS_CHANGE)
    rate, sample_format, channels = pygame.mixer.get_init()
    if sample_format != -16 or channels not in (1, 2):
        pygame.mixer.quit()
        raise RuntimeError("Неподдерживаемый формат аудиоустройства Edge TTS")
    resampler = av.AudioResampler(format="s16", layout="mono" if channels == 1 else "stereo", rate=rate)
    block_size = int(rate * .18) * channels * 2
    report("EDGE_MIXER_READY", rate=rate, channels=channels)
    channel = pygame.mixer.Channel(0)
    channel.set_volume(max(0, min(100, int(cfg['MPV_PLAYBACK_VOLUME']))) / 100)

    async def submit(data):
        nonlocal played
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
                pending.extend(bytes(pcm.planes[0])[:pcm.samples * channels * 2])
                while len(pending) >= block_size:
                    block = bytes(pending[:block_size])
                    del pending[:block_size]
                    await submit(block)

    try:
        voice = cfg.get('EDGE_TTS_VOICE', '').strip() or 'ru-RU-SvetlanaNeural'
        report('EDGE_REQUEST', voice=voice)
        first_timeout = max(1.0, min(30.0, float(cfg.get('EDGE_FIRST_AUDIO_TIMEOUT', '8'))))
        request = edge_tts.Communicate(text, voice=voice,
            rate=cfg['EDGE_TTS_RATE'], volume=cfg['EDGE_TTS_VOLUME'], pitch=cfg['EDGE_TTS_PITCH'],
            connect_timeout=min(5, first_timeout), receive_timeout=20)
        from contextlib import aclosing
        async with aclosing(audio_chunks(request.stream(), first_timeout, report)) as chunks:
            async for chunk in chunks:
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
            pending.extend(bytes(pcm.planes[0])[:pcm.samples * channels * 2])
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
