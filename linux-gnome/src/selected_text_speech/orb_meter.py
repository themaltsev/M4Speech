"""Monitor only the mpv sink input, not the microphone or whole system output."""
from __future__ import annotations
import json
import math
import os
import select
import struct
import subprocess
import threading
import time

def rms_level(data):
    count = len(data) // 2
    if not count:
        return 0.0
    samples = struct.unpack(f"<{count}h", data[:count*2])
    rms = math.sqrt(sum(x*x for x in samples)/count)/32768
    return max(0., min(1., (rms-.018)*7))

def _pactl(kind):
    return json.loads(subprocess.check_output(["pactl","-f","json","list",kind],timeout=1,stderr=subprocess.DEVNULL))

def _stream(player_pid):
    for stream in _pactl("sink-inputs"):
        if str(stream.get("properties",{}).get("application.process.id")) == str(player_pid):
            for sink in _pactl("sinks"):
                if sink.get("index")==stream.get("sink") and sink.get("monitor_source"):
                    return stream["index"],sink["monitor_source"]
    return None

def start_meter(player,worker_pid):
    from .runtime import state_dir

    def run():
        recorder=None
        temp=state_dir()/f".orb-level-{worker_pid}-{player.pid}.tmp"
        target=state_dir()/"orb-level.json"
        try:
            while player.poll() is None:
                try:
                    match=_stream(player.pid)
                except subprocess.TimeoutExpired:
                    match=None
                if match is not None: break
                time.sleep(.15)
            else: return
            index,monitor=match
            recorder=subprocess.Popen(["parec",f"--device={monitor}",f"--monitor-stream={index}","--raw","--format=s16le","--rate=16000","--channels=1","--latency-msec=25"],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0)
            pending=b""
            while player.poll() is None and recorder.poll() is None:
                if not select.select([recorder.stdout],[],[],.1)[0]: continue
                chunk=os.read(recorder.stdout.fileno(),4096)
                if not chunk: break
                pending+=chunk
                if len(pending)>=800:
                    usable=len(pending)//2*2
                    level=rms_level(pending[:usable]);pending=pending[usable:]
                    temp.write_text(json.dumps({"worker":worker_pid,"at":time.monotonic(),"level":level}))
                    os.replace(temp,target)
        except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError):
            pass
        finally:
            temp.unlink(missing_ok=True)
            if recorder is not None:
                if recorder.poll() is None:
                    recorder.terminate()
                try: recorder.wait(timeout=.5)
                except subprocess.TimeoutExpired:
                    recorder.kill()
                    recorder.wait()
    threading.Thread(target=run,name="m4speech-orb-meter",daemon=True).start()
