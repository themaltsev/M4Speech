"""AppIndicator compatibility backend using the actual Windows glass rasterizer.

GNOME owns the final icon dimensions and refresh policy; this backend does not
pretend to be a display-synchronized compositor.
"""
from __future__ import annotations

import math
from dataclasses import replace
from windows.orb_settings import OrbSettings, active_color, system_audio_enabled
from windows.orb_transition import Transition
from windows.tray import indicator_icon
from PIL import Image


class FallbackMotion:
    def __init__(self):
        self.active = Transition()
        self.timer = Transition()
        self.last = None
        self.phase = self.surface = self.level = 0.
        self.angles = [31., 123., 236., 308., 98.]
        self.label = 0
        self.last_system_audio_at = -10.

    def frame(self, config, mode, elapsed, amplitude, now):
        cfg = OrbSettings.from_config(config)
        dt = 0. if self.last is None else min(.25, max(0., now-self.last))
        self.last = now
        playing = mode == "playing"
        preparing = mode == "preparing"
        if system_audio_enabled(config) and amplitude > .025:
            self.last_system_audio_at = now
        reactive = playing or (system_audio_enabled(config) and now - self.last_system_audio_at < .3)
        mix = self.active.update(float(reactive), now, cfg.transition_ms)
        opacity = self.timer.update(float(preparing), now, cfg.timer_transition_ms)
        if preparing:
            self.label = elapsed
        target = max(0., min(1., amplitude)) if reactive else 0.
        self.level += (target-self.level)*(1-math.exp(-dt/(.065 if target>self.level else .19)))
        speed = (cfg.idle_speed+(cfg.speech_speed-cfg.idle_speed)*mix)/100
        self.phase += dt*(.24+(.76+.65*self.level)*mix)*speed
        self.surface += dt*speed
        for i, factor in enumerate((.97,1.03,1.01,.99,1.02)):
            self.angles[i] += dt*speed*factor*(16+190*self.level*cfg.intensity/140)
        # Standard status icon allocation is usually about 24 logical px.
        # Fit the whole orb while preserving a visible pulse up to that limit.
        idle = min(float(cfg.idle_size), 19.)
        peak = min(idle*cfg.peak_scale/100, 21.)
        desired = idle+(peak-idle)*(self.level*mix)**.8
        render_cfg = replace(cfg, peak_scale=100, idle_size=24)
        return indicator_icon(self.label, playing=reactive, amplitude=self.level*mix,
                              animation_time=self.phase, surface_time=self.surface,
                              ribbon_angles=tuple(self.angles), accent=active_color(config),
                              idle_color=config.get("UI_IDLE_COLOR","#32B8C7"),
                              show_timer=False, active_mix=mix, timer_opacity=opacity,
                              orb_settings=render_cfg), desired


def render_frame(motion, config, mode, elapsed, amplitude, now):
    image, desired = motion.frame(config,mode,elapsed,amplitude,now)
    # 48px source texture for a nominal 24px icon. The renderer's core is
    # 36 scene units; use a fixed centered viewport instead of alpha cropping.
    factor = 2*desired/36
    size = max(1, round(image.width*factor))
    image = image.resize((size,size),Image.Resampling.LANCZOS)
    output = Image.new("RGBA",(48,48))
    output.alpha_composite(image,((48-size)//2,(48-size)//2))
    return output
