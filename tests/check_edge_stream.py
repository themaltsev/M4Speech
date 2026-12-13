import asyncio, tempfile
from pathlib import Path
import edge_tts
from windows.edge_stream import speak, PlaybackStartedError, FirstAudioTimeout, audio_chunks
import av

def settings():
    return dict(EDGE_TTS_VOICE="ru-RU-SvetlanaNeural", EDGE_TTS_RATE="+0%", EDGE_TTS_VOLUME="+0%", EDGE_TTS_PITCH="+0Hz", MPV_PLAYBACK_VOLUME="100")
encoder = av.CodecContext.create('libmp3lame', 'w')
encoder.sample_rate = 24000
encoder.layout = 'mono'
encoder.format = 's16p'
encoder.bit_rate = 48000
raw = bytearray()
for _ in range(3):
    frame = av.AudioFrame(format='s16p', layout='mono', samples=24000)
    frame.sample_rate = 24000
    frame.planes[0].update(bytes(frame.planes[0].buffer_size))
    for packet in encoder.encode(frame):
        raw.extend(bytes(packet))
for packet in encoder.encode(None):
    raw.extend(bytes(packet))
events=[]
class Fake:
    def __init__(self,*a,**kw): pass
    async def stream(self):
        for i in range(0,len(raw),701):
            await asyncio.sleep(.02)
            yield {'type':'audio','data':raw[i:i+701]}
edge_tts.Communicate=Fake
async def test():
    with tempfile.TemporaryDirectory() as d:
        marker=Path(d)/'playing'
        await speak('test',settings(),marker,lambda e,**m:events.append((e,m)))
        assert [e for e,m in events].index('EDGE_PLAY_START') < [e for e,m in events].index('EDGE_DOWNLOAD_DONE')
        assert not marker.exists()
        task=asyncio.create_task(speak('test',settings(),marker,lambda *a,**k:None))
        await asyncio.sleep(.2)
        task.cancel()
        try: await task
        except asyncio.CancelledError: pass
        class Broken(Fake):
            async def stream(self):
                async for chunk in super().stream():
                    yield chunk
                    if marker.exists():
                        raise ConnectionError('simulated network interruption')
        edge_tts.Communicate = Broken
        try:
            await speak('test', settings(), marker, lambda *a, **k: None)
            raise AssertionError('network error was swallowed')
        except PlaybackStartedError:
            pass
        import pygame
        assert not pygame.mixer.get_init()
        assert not marker.exists()
asyncio.run(test())
print(events)
print('Incremental decode, playback before EOF, cancellation cleanup: OK')


async def test_first_audio_deadline():
    closed = []
    events = []
    async def stalled():
        try:
            yield {"type": "metadata"}
            await asyncio.sleep(10)
            yield {"type": "audio", "data": b"x"}
        finally:
            closed.append(True)
    try:
        async for _ in audio_chunks(stalled(), .05, lambda e, **m: events.append(e)):
            raise AssertionError("Unexpected audio")
    except FirstAudioTimeout:
        pass
    assert closed and events == ["EDGE_FIRST_AUDIO_TIMEOUT"]
    async def slow_after_first():
        yield {"type": "audio", "data": b"a"}
        await asyncio.sleep(.1)
        yield {"type": "audio", "data": b"b"}
    chunks = [c["data"] async for c in audio_chunks(slow_after_first(), .05, lambda *a, **k: None)]
    assert chunks == [b"a", b"b"]

asyncio.run(test_first_audio_deadline())
print("First audio deadline closes stalled stream; does not limit subsequent playback: OK")
