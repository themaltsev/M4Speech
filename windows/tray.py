"""Audio-reactive notification-area speech indicator (Windows scales it for the taskbar)."""
from __future__ import annotations

import ctypes
import colorsys
import math
from functools import lru_cache
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont


@lru_cache(maxsize=1)
def accent_color() -> str:
    try:
        color = ctypes.c_uint()
        # Win32 BOOL is a 32-bit integer (not C's one-byte bool).
        opaque = ctypes.c_int()
        result = ctypes.windll.dwmapi.DwmGetColorizationColor(ctypes.byref(color), ctypes.byref(opaque))
        if result == 0:
            value = color.value
            return f"#{(value >> 16) & 0xff:02x}{(value >> 8) & 0xff:02x}{value & 0xff:02x}"
    except (AttributeError, OSError):
        pass
    return "#0078d7"


def _indicator_color(playing: bool, cancelled: bool, accent: str | None = None,
                     idle_color: str | None = None) -> str:
    if playing:
        candidate, fallback = accent, "#26d979"
    else:
        # Stop/cancel is not a third visual mode: the orb returns to idle.
        candidate, fallback = idle_color, "#32b8c7"
    if (isinstance(candidate, str) and len(candidate) == 7 and candidate.startswith("#")
            and all(char in "0123456789abcdefABCDEF" for char in candidate[1:])):
        return candidate
    return fallback


def indicator_svg(elapsed_seconds: int = 0, playing: bool = False, cancelled: bool = False,
                  amplitude: float = 0.0, accent: str | None = None,
                  idle_color: str | None = None, show_timer: bool = True) -> str:
    color = _indicator_color(playing, cancelled, accent, idle_color)
    label = str(max(0, elapsed_seconds)) if show_timer and not cancelled else ''
    size = 20 if len(label) <= 2 else 16 if len(label) == 3 else 12
    radius = 21.2 + max(0.0, min(1.0, amplitude)) * 4.0
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 48 48">'
            f'<circle cx="24" cy="24" r="{radius:.2f}" fill="{color}"/>'
            f'<text x="24" y="24" text-anchor="middle" dominant-baseline="central" '
            f'font-family="Arial,sans-serif" font-weight="bold" font-size="{size}" fill="#ffffff">{label}</text></svg>')


# M4Proxy main: app/plugins/custom-push.ts and app/assets/css/main.css
# Source revision 0aabf6b99b58c8817ecc1ba628e502b9975c541e.
# The CSS/SVG scene is rasterized for the existing per-pixel-alpha Win32 overlay.
_VARIATIONS = ((4, 10, 12, .76, .4), (-12, -12, -15, .65, .25),
               (12, 15, 5, .72, .35), (-8, 8, -10, .8, .2),
               (8, -5, 15, .64, .3))
_FACTOR = 3
_VIEW = 56
# Extra transparent room for the larger Windows taskbar pulse without increasing
# the cost of the glass/noise renderer itself.
_OUTPUT_VIEW = 68
_SIZE = _VIEW * _FACTOR
_CENTER = _SIZE / 2


def _clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def _mix(a, b, amount):
    return tuple(round(x + (y - x) * amount) for x, y in zip(a, b))


def _membrane_color(color, index):
    hue, lightness, saturation = colorsys.rgb_to_hls(*(c / 255 for c in color))
    dh, ds, dl, _, _ = _VARIATIONS[index]
    rgb = colorsys.hls_to_rgb((hue + dh / 360) % 1,
                             _clamp(lightness + (dl + 4) / 100, .20, .78),
                             _clamp(saturation + ds / 100, .35, 1))
    return tuple(round(c * 255) for c in rgb)


def _point(x, y):
    return _CENTER + x * _FACTOR, _CENTER + y * _FACTOR


def _circle(x, y, radius):
    return (*_point(x - radius, y - radius), *_point(x + radius, y + radius))


def _layer(color, mask):
    image = Image.new("RGBA", (_SIZE, _SIZE), color)
    image.putalpha(mask)
    return image


def _mask():
    return Image.new("L", (_SIZE, _SIZE))


def _opacity(mask, opacity):
    return mask.point([round(i * opacity) for i in range(256)])


def _screen(base, source):
    # CSS screen blending with correct source-over alpha, including transparent pixels.
    rgb = source.convert("RGB")
    blended = ImageChops.screen(base.convert("RGB"), rgb)
    blended = Image.composite(blended, rgb, base.getchannel("A"))
    blended.putalpha(source.getchannel("A"))
    base.alpha_composite(blended)


def _stops_at(stops, t):
    for (a, first, alpha1), (b, second, alpha2) in zip(stops, stops[1:]):
        if t <= b:
            fraction = _clamp((t - a) / (b - a))
            alpha = alpha1 + (alpha2 - alpha1) * fraction
            # CSS interpolates in premultiplied color space.
            if alpha > 0:
                color = tuple(round((x * alpha1 * (1 - fraction) + y * alpha2 * fraction) / alpha)
                              for x, y in zip(first, second))
            else:
                color = first
            return color + (round(alpha * 255),)
    _, color, alpha = stops[-1]
    return color + (round(alpha * 255),)


def _radial(cx, cy, rx, ry, stops):
    # Cached per accent, not regenerated every frame.
    lookup = [_stops_at(stops, i / 1024) for i in range(1025)]
    pixels = []
    for y in range(_SIZE):
        dy = ((y + .5 - _CENTER) / _FACTOR - cy) / ry
        for x in range(_SIZE):
            dx = ((x + .5 - _CENTER) / _FACTOR - cx) / rx
            pixels.append(lookup[min(1024, round(math.hypot(dx, dy) * 1024))])
    image = Image.new("RGBA", (_SIZE, _SIZE))
    image.putdata(pixels)
    return image


@lru_cache(maxsize=12)
def _glass_assets(color):
    circle = _mask()
    ImageDraw.Draw(circle).ellipse(_circle(0, 0, 18), fill=255)
    shadow = _layer(color, _opacity(circle.filter(ImageFilter.GaussianBlur(2.5 * _FACTOR)), .12))
    # Original 36px body: surface-strong 70% / accent 30%, fading to 4% accent.
    center_color = _mix((15, 23, 33), color, .30 / .972)
    body = _radial(-1.8, -3.6, 27, 30, ((0, center_color, .972), (.74, color, .04), (1, color, .04)))
    body.putalpha(ImageChops.multiply(body.getchannel("A"), circle))
    shadow.alpha_composite(body)
    highlight = _radial(-8.1, -8.42, 23, 24, ((0, color, .12), (.40, color, 0), (1, color, 0)))
    highlight.putalpha(ImageChops.multiply(highlight.getchannel("A"), circle))
    shadow.alpha_composite(highlight)
    gradients = []
    for index in range(5):
        shade = _membrane_color(color, index)
        gradients.append(_radial(-5, -6, 25, 25, (
            (0, _mix(shade, (255, 255, 255), .18), .65),
            (.34, shade, .90), (.75, shade, .45), (1, shade, .08))))
    return shadow, tuple(gradients)


@lru_cache(maxsize=16)
def _permutation(seed):
    import random
    values = list(range(256))
    random.Random(seed).shuffle(values)
    return values * 2


def _simplex3d(x, y, z, seed):
    # Same 3D simplex gradient lattice as simplex-noise, with reproducible seeds.
    p = _permutation(seed)
    gradients = ((1, 1, 0), (-1, 1, 0), (1, -1, 0), (-1, -1, 0),
                 (1, 0, 1), (-1, 0, 1), (1, 0, -1), (-1, 0, -1),
                 (0, 1, 1), (0, -1, 1), (0, 1, -1), (0, -1, -1))
    skew = (x + y + z) / 3
    i, j, k = math.floor(x + skew), math.floor(y + skew), math.floor(z + skew)
    unskew = (i + j + k) / 6
    x, y, z = x - i + unskew, y - j + unskew, z - k + unskew
    rank = sorted(range(3), key=lambda axis: (x, y, z)[axis], reverse=True)
    total = 0.0
    for step in range(4):
        di, dj, dk = (int(axis in rank[:step]) for axis in range(3))
        a, b, c = x - di + step / 6, y - dj + step / 6, z - dk + step / 6
        weight = .6 - a * a - b * b - c * c
        if weight > 0:
            gx, gy, gz = gradients[p[((i + di) & 255) + p[((j + dj) & 255) + p[(k + dk) & 255]]] % 12]
            total += weight ** 4 * (gx * a + gy * b + gz * c)
    return 32 * total


def _fibers(color, time, drive):
    back, front = Image.new("RGBA", (_SIZE, _SIZE)), Image.new("RGBA", (_SIZE, _SIZE))
    for index in range(2):
        phase = (1.3, 3.7)[index]
        clock = time * (.19 + index * .025) + phase
        radius = 18.1 - index * 1.55
        spatial = .65 + index * .38
        intensity = (.12 + drive * 2.1) * (1 + index * .08)
        seed = 101 + index * 61
        vertices = []
        for step in range(64):
            angle = step * math.tau / 64
            co, si = math.cos(angle), math.sin(angle)
            def displacement(channel):
                return (_simplex3d(co * spatial + channel, si * spatial, clock, seed) * .88
                        + _simplex3d(co * 1.8 + channel, si * 1.8, clock * .8 + 13.7, seed) * .12)
            x = co * radius + displacement(0) * intensity
            y = si * radius * (.84 + index * .05) + displacement(17.3) * intensity
            z = math.sin(angle + clock * .4 + phase) * 4 + displacement(39.1) * intensity * 1.5
            width = (.105 - index * .015) * (1 + .65 * _simplex3d(co + 61, si, clock * .6, seed))
            perspective = 1 / (1 - z / 65)
            vertices.append((x, y, z, co, si, width, perspective))
        def point(step, side):
            x, y, _, co, si, width, perspective = vertices[step % 64]
            return ((x + side * co * width) * perspective, (y + side * si * width) * perspective)
        def curve(step, side):
            p0, p1, p2, p3 = (point(step + offset, side) for offset in (-1, 0, 1, 2))
            c1 = tuple(b + (c - a) / 6 for a, b, c in zip(p0, p1, p2))
            c2 = tuple(c - (d - b) / 6 for b, c, d in zip(p1, p2, p3))
            return [tuple((1-t)**3*a + 3*(1-t)**2*t*b + 3*(1-t)*t*t*c + t**3*d
                          for a, b, c, d in zip(p1, c1, c2, p2))
                    for t in (0, 1/3, 2/3, 1)]
        rotation = math.radians(clock * 13 + index * 110)
        cr, sr = math.cos(rotation), math.sin(rotation)
        stops = ((0, color, .12), (.38, color, .32),
                 (.55, _mix(color, (255, 255, 255), .35), .85),
                 (.70, color, .32), (1, color, .08))
        # Two continuous filled fibers; the original never uses thick strokes.
        for step in range(64):
            x, y, z, *_ = vertices[step]
            is_front = z + vertices[(step + 1) % 64][2] >= 0
            target = front if is_front else back
            gradient_x, gradient_y = x * cr + y * sr, -x * sr + y * cr
            rgba = _stops_at(stops, _clamp(((gradient_x + 18) * 36 + (gradient_y + 10) * 20) / 1696))
            opacity = .65 * (1 if is_front else .3)
            polygon = curve(step, 1) + list(reversed(curve(step, -1)))
            ImageDraw.Draw(target).polygon([_point(*p) for p in polygon],
                                           fill=rgba[:3] + (round(rgba[3] * opacity),))
    return back, front


def _membrane(base, color, index, angle, time, gradient):
    phase = index * 1.37
    turn = math.radians(angle)
    tilt = (.25, .9, 1.9, 2.6, .55)[index] + math.sin(time * .43 + phase) * .22
    sway = (-.5, .65, -.85, .3, .9)[index] + math.sin(time * .31 + phase) * .2
    roll = (-.65, .8, -.3, 1.2, -1.05)[index] + math.sin(time * .23 + phase) * .12
    curvature = (.35, .8, 1.1, .55, .95)[index] + math.sin(time * (.38 + index * .06) + phase) * .22
    radius = 12.5 + index * .35
    ct, st, ci, si = math.cos(turn), math.sin(turn), math.cos(tilt), math.sin(tilt)
    cs, ss, cr, sr = math.cos(sway), math.sin(sway), math.cos(roll), math.sin(roll)
    def project(x, y):
        bent = math.sin(curvature * x) / curvature
        z = (1 - math.cos(curvature * x)) / curvature - curvature / 6
        rx, ry = bent * ct - y * st, bent * st + y * ct
        ty, tz = ry * ci - z * si, ry * si + z * ci
        tx, depth = rx * cs + tz * ss, -rx * ss + tz * cs
        perspective = 1 / (1 - depth * .18)
        return _point((tx * cr - ty * sr) * radius * perspective,
                      (tx * sr + ty * cr) * radius * perspective)
    mask = _mask()
    draw = ImageDraw.Draw(mask)
    # At tray resolution a 16 x 12 mesh resolves the same curved silhouette
    # without projecting thousands of subpixel vertices every frame.
    rows = []
    for row in range(17):
        y = -1 + row / 8
        half = math.sqrt(max(0, 1 - y*y))
        rows.append([project(half * (-1 + step / 6), y) for step in range(13)])
    for a, b in zip(rows, rows[1:]):
        draw.polygon(a + b[::-1], fill=255)
    shade = _membrane_color(color, index)
    _, _, _, opacity, glow = _VARIATIONS[index]
    surface = gradient.copy()
    surface.putalpha(_opacity(ImageChops.multiply(gradient.getchannel("A"), mask), .25))
    edge = _mask()
    points = [project(math.cos(step * math.tau / 128), math.sin(step * math.tau / 128))
              for step in range(128)]
    ImageDraw.Draw(edge).line(points + points[:1], fill=46, width=max(1, round(.3 * _FACTOR)))
    surface.alpha_composite(_layer(shade, edge))
    surface.putalpha(_opacity(surface.getchannel("A"), opacity))
    shadow = _layer(shade, surface.getchannel("A").filter(ImageFilter.GaussianBlur(glow * _FACTOR)))
    _screen(base, shadow)
    _screen(base, surface)


@lru_cache(maxsize=32)
def _timer_font(size):
    for name in ("arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default()


def indicator_icon(elapsed_seconds: int = 0, playing: bool = False, cancelled: bool = False,
                   amplitude: float = 0.0, animation_time: float = 0.0,
                   scale_level: float | None = None, accent: str | None = None,
                   idle_color: str | None = None, show_timer: bool = True,
                   ribbon_angles: tuple[float, ...] | list[float] | None = None,
                   surface_time: float | None = None, orb_settings=None,
                   active_mix: float | None = None, timer_opacity: float | None = None,
                   timer_previous: int | None = None, timer_tick_progress: float = 1.0) -> Image.Image:
    """Raster port of the M4Proxy cPush orb; no extra decorative wireframe."""
    from windows.orb_settings import OrbSettings
    orb_settings = orb_settings or OrbSettings()
    level = _clamp(amplitude)
    drive = level ** .8 * orb_settings.intensity / 100
    scale_drive = level if scale_level is None else _clamp(scale_level)
    def rgb(value):
        return tuple(int(value[index:index + 2], 16) for index in (1, 3, 5))
    idle_rgb = rgb(_indicator_color(False, False, accent, idle_color))
    active_rgb = rgb(_indicator_color(True, False, accent, idle_color))
    mix = _clamp(active_mix) if active_mix is not None else float(playing and not cancelled)
    color = _mix(idle_rgb, active_rgb, mix)
    # Cache only the endpoint gradients. Rebuilding the radial textures for
    # every intermediate RGB would stall the CPU renderer during transitions.
    if mix <= 0 or idle_rgb == active_rgb:
        glass, gradients = _glass_assets(idle_rgb)
        canvas = glass.copy()
    elif mix >= 1:
        glass, gradients = _glass_assets(active_rgb)
        canvas = glass.copy()
    else:
        idle_glass, idle_gradients = _glass_assets(idle_rgb)
        active_glass, active_gradients = _glass_assets(active_rgb)
        canvas = Image.blend(idle_glass, active_glass, mix)
        gradients = tuple(Image.blend(a, b, mix) for a, b in zip(idle_gradients, active_gradients))
    back, front = _fibers(color, animation_time, drive)
    canvas.alpha_composite(back)
    time = animation_time if surface_time is None else surface_time
    for index in range(5):
        angle = (ribbon_angles[index] if ribbon_angles and index < len(ribbon_angles)
                 else (31, 123, 236, 308, 98)[index] + time * 16)
        _membrane(canvas, color, index, angle, time, gradients[index])
    # Original CSS breathing core: subtle, accent-tinted, no opaque center.
    core = _mask()
    breath = math.sin(time * math.pi / 1.8)
    ImageDraw.Draw(core).ellipse(_circle(-2 + breath, -1.5, 2.1), fill=82)
    core = core.filter(ImageFilter.GaussianBlur(1.2 * _FACTOR))
    canvas.alpha_composite(_layer(_mix(color, (255, 255, 255), .30), core))
    canvas.alpha_composite(front)
    # Scale the entire scene, keeping the five membranes and fibers intact.
    # A gentle exponent makes quiet speech visible; loud peaks reach 150%.
    scale = orb_settings.scale(scale_drive * mix)
    scaled_size = round(_SIZE * scale)
    if scaled_size != _SIZE:
        canvas = canvas.resize((scaled_size, scaled_size), Image.Resampling.LANCZOS)
    output_view = orb_settings.frame_view
    output_size = output_view * _FACTOR
    # RGBA crop outside the source bounds pads with transparency at idle.
    offset = (scaled_size - output_size) // 2
    canvas = canvas.crop((offset, offset, offset + output_size, offset + output_size))
    result = canvas.resize((output_view, output_view), Image.Resampling.LANCZOS)
    result.putalpha(result.getchannel("A").point(lambda value: 0 if value < 2 else value))
    opacity = _clamp(timer_opacity) if timer_opacity is not None else float(show_timer and not cancelled and not playing)
    if opacity > 0:
        # Timer appearance/disappearance and per-second digit changes have
        # separate transitions. Only the digits are composited; the orb never resets.
        def text_layer(number):
            label = str(max(0, int(number)))
            physical_size = orb_settings.timer_size * min(1.0, 2 / len(label))
            font_size = max(1, round(physical_size * output_view / orb_settings.window_size))
            layer = Image.new("RGBA", result.size)
            ImageDraw.Draw(layer).text((output_view // 2, output_view // 2), label,
                                       font=_timer_font(font_size), anchor="mm",
                                       fill=orb_settings.timer_color)
            return layer

        def transform(layer, mode, progress, strength, outgoing=False):
            progress = _clamp(progress)
            if mode in ("zoom", "pulse"):
                factor = ((1 - .5 * strength * (1-progress)) if mode == "zoom"
                          else (1 + .23 * strength * (1-progress)))
                if outgoing:
                    factor = 1 + (1-factor)
                side = max(1, round(output_view * factor))
                scaled = layer.resize((side, side), Image.Resampling.BICUBIC)
                target = Image.new("RGBA", result.size)
                target.alpha_composite(scaled, ((output_view-side)//2, (output_view-side)//2))
                layer = target
            elif mode == "slide":
                distance = round(output_view * .23 * strength * (1-progress))
                if outgoing:
                    distance = -distance
                target = Image.new("RGBA", result.size)
                target.alpha_composite(layer, (0, distance))
                layer = target
            if mode != "none" and progress < 1:
                layer.putalpha(_opacity(layer.getchannel("A"), progress))
            return layer

        strength = orb_settings.timer_animation_strength / 100
        tick = _clamp(timer_tick_progress)
        previous = timer_previous
        tick_mode = orb_settings.timer_tick_animation
        if previous is not None and previous != elapsed_seconds and tick < 1 and tick_mode != "none":
            outgoing = transform(text_layer(previous), tick_mode, 1-tick, strength, True)
            incoming = transform(text_layer(elapsed_seconds), tick_mode, tick, strength)
            timer_layer = Image.new("RGBA", result.size)
            timer_layer.alpha_composite(outgoing)
            timer_layer.alpha_composite(incoming)
        else:
            timer_layer = text_layer(elapsed_seconds)
        # Apply the independent entrance/exit animation to the composed digits.
        timer_layer = transform(timer_layer, orb_settings.timer_animation, opacity, strength)
        result.alpha_composite(timer_layer)
    return result


def status_icon(base: Image.Image, elapsed_seconds: int, playing: bool) -> Image.Image:
    """Compatibility for existing diagnostic render commands."""
    return indicator_icon(elapsed_seconds, playing)
