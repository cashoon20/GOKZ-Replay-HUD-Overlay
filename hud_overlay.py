"""
GOKZ .replay CSGO (must be a .replay file in order for this to work)
Layers:
  --layers combined : one file with speed + takeoff
  --layers split    : <out_name>_speed.mov (speed)  and  <out_name>_takeoff.mov (takeoff/perf)
replace <out_name> with whatever you want it to be, for example: sewer_wr_speed.mov | sewer_wr_takeoff.mov
Both are full-frame, so they line up when stacked in the editor, but you can move/scale the layers however you want 

Speed and takeoff are: white = normal, green = perfect bhop, yellow = jumpbug.
Colours only show while you are in the air (the same as MovementHUD from zer0k).

Mode-aware takeoff speed (mode is read from the replay, override with --mode):
  vnl : perf / jumpbug takeoff = min(landing speed, 286)
  kzt     : perf / jumpbug takeoff = min(landing speed, 380)
  skz     : perf / jumpbug takeoff = min(landing speed, 0.2 * landing speed + 200)
  (non-perf) jumps use the real takeoff speed from the replay (250C on a vnl lj).
Speeds are rounded DOWN by default like MovementHUD (--rounding nearest/up to change).

Fonts: Segoe UI Regular (speed) / Segoe UI Light (takeoff) on Windows by default;
can be override with --font and --takeoff-font (like Poppins Regular/Poppins Light), or just change them inside the script.
"""
import argparse
import math
import os
import struct
import subprocess

import numpy as np
from PIL import Image, ImageDraw, ImageFont

RP_IN_JUMP = 1 << 6
RP_IN_DUCK = 1 << 7
RP_FL_ONGROUND = 1 << 18
RP_FL_DUCKING = 1 << 19
RP_MOVETYPE_MASK = 0xF
MOVETYPE_LADDER = 9
RP_TELEPORT_TICK = 1 << 22
RP_TAKEOFF_TICK = 1 << 23
RP_HIT_PERF = 1 << 24

F_ORIGIN = 7
F_VELOCITY = 13
F_FLAGS = 16
N_FIELDS = 20

# Can change the colors in RGB to your desire.
COL_WHITE = (255, 255, 255, 255)
COL_PERF = (125, 255, 0, 255)
COL_JB = (255, 255, 0, 255)
COL_SHADOW = (0, 0, 0, 110)


# ----------------------------------------------------------------------------
#                                   Parsing
# ----------------------------------------------------------------------------
def _rstr(buf, off):
    n = buf[off]
    return buf[off + 1: off + 1 + n].decode("utf-8", errors="replace"), off + 1 + n


def _read_ticks(data, off, tick_count):
    st = [0] * N_FIELDS
    ticks = []
    for _ in range(tick_count):
        if off + 4 > len(data):
            return None, off
        df = struct.unpack_from("<I", data, off)[0]
        off += 4
        for b in range(1, N_FIELDS):
            if df >> b & 1:
                if off + 4 > len(data):
                    return None, off
                st[b] = struct.unpack_from("<I", data, off)[0]
                off += 4
        ticks.append(tuple(st))
    return ticks, off


def parse_gokz_replay(path):
    with open(path, "rb") as f:
        data = f.read()

    if struct.unpack_from("<I", data, 0)[0] != 0x676F6B7A:
        raise ValueError("Not a GOKZ replay file")
    fmt_ver, replay_type = data[4], data[5]
    if fmt_ver != 2 or replay_type != 0:
        raise ValueError(f"Unsupported replay (format v{fmt_ver}, type {replay_type}); need v2 run replay") # shouldn't be an issue anymore as all current replays are v2

    off = 6
    gokz_ver, off = _rstr(data, off)
    map_name, off = _rstr(data, off)
    off += 12                                   # map file size, server ip, timestamp
    alias, off = _rstr(data, off)
    off += 4                                    # steam id
    mode, style = data[off], data[off + 1]
    off += 2
    sens, myaw, tickrate = struct.unpack_from("<fff", data, off)
    off += 12
    tick_count = struct.unpack_from("<i", data, off)[0]
    off += 4
    off += 8                                    # equipped weapon, knife
    run_time = struct.unpack_from("<f", data, off)[0]
    off += 4

    for tp_layout in ("A", "B"):
        tp = (struct.unpack_from("<i", data, off + 1)[0] if tp_layout == "A" else data[off + 4])
        ticks, end = _read_ticks(data, off + 5, tick_count)
        if ticks is not None and end == len(data):
            break
    else:
        raise ValueError("Could not align tick stream with end of file")

    return {
        "gokz_ver": gokz_ver, "map": map_name, "alias": alias, "mode": mode, "style": style,
        "time": run_time, "teleports": tp, "tickrate": tickrate, "ticks": ticks,
    }


# ----------------------------------------------------------------------------
#                               Analysis
# ----------------------------------------------------------------------------
def _f(w):
    return struct.unpack("<f", struct.pack("<I", w))[0]

# GOKZ: Vanilla=0, SKZ=1, KZT=2
MODE_NAMES = {0: "vanilla", 1: "skz", 2: "kzt"}
VANILLA_PERF_CAP = 286.0
KZT_PERF_CAP = 380.0


def perf_takeoff_speed(mode_name, landing_speed):
    """Takeoff speed of a perf / jumpbug in each GOKZ mode (same formulas as the GOKZ mode plugins)."""
    if mode_name == "kzt":
        return min(landing_speed, KZT_PERF_CAP)
    if mode_name == "skz":
        if landing_speed > 250.0:
            return min(landing_speed, 0.2 * landing_speed + 200.0)
        return landing_speed
    return min(landing_speed, VANILLA_PERF_CAP)


def make_rounder(kind):
    """MovementHUD default is 'Round down' (with its anti-flicker rule)."""
    if kind == "nearest":
        return lambda x: int(math.floor(x + 0.5))
    if kind == "up":
        return lambda x: int(math.ceil(x))

    def down(x):
        v = int(math.floor(x))
        return v + 1 if x - v >= 0.999 else v
    return down


def analyze_ticks(ticks, mode_name="vanilla", rounding="down", show_takeoff="jumps"):
    """Per tick: horizontal speed, takeoff speed (mode-aware), crouch, state (normal/perf/jb), airborne."""
    rnd = make_rounder(rounding)
    speeds = [math.hypot(_f(t[F_VELOCITY]), _f(t[F_VELOCITY + 1])) for t in ticks]
    out = []
    ground_ticks = 0
    ladder_ticks_ago = 99
    state, to_speed, to_crouch, to_shown = "normal", 0.0, False, False

    for i, t in enumerate(ticks):
        speed = speeds[i]
        fl = t[F_FLAGS]
        ground = bool(fl & RP_FL_ONGROUND)
        ducking = bool(fl & (RP_FL_DUCKING | RP_IN_DUCK))
        on_ladder = (fl & RP_MOVETYPE_MASK) == MOVETYPE_LADDER
        ladder_ticks_ago = 0 if on_ladder else ladder_ticks_ago + 1

        if fl & RP_TAKEOFF_TICK:
            to_speed = speed
            to_crouch = ducking
            g = 0                                   # ground ticks right before takeoff
            while i - 1 - g >= 0 and ticks[i - 1 - g][F_FLAGS] & RP_FL_ONGROUND:
                g += 1
            landing = speeds[i - g] if g >= 1 else speeds[max(0, i - 1)]
            jumped = bool(fl & RP_IN_JUMP) or (i > 0 and bool(ticks[i - 1][F_FLAGS] & RP_IN_JUMP)) \
                or ladder_ticks_ago <= 3               # ladder jumps count as jumps (MovementHUD)
            # jumpbug
            stood_up = any(
                (ticks[j - 1][F_FLAGS] & RP_FL_DUCKING) and not (ticks[j][F_FLAGS] & RP_FL_DUCKING)
                and not (ticks[j - 1][F_FLAGS] & RP_FL_ONGROUND)
                for j in range(max(1, i - 3), i + 1)
            )
            is_jb = g <= 1 and stood_up and ladder_ticks_ago > 3 and not (fl & RP_TELEPORT_TICK)
            if is_jb:
                state = "jb"
                to_crouch = False
                to_speed = perf_takeoff_speed(mode_name, landing)
            elif fl & RP_HIT_PERF:
                state = "perf"
                to_speed = perf_takeoff_speed(mode_name, landing)
            else:
                state = "normal"
            to_shown = jumped or show_takeoff == "all"
            ground_ticks = 0
        elif ground:
            ground_ticks += 1
            if ground_ticks > 2:
                state = "normal"
        else:
            ground_ticks = 0

        out.append({
            "speed": rnd(speed),
            "takeoff": rnd(to_speed),
            "crouch": to_crouch,
            "state": state,
            "air": not ground,
            "show_takeoff": to_shown,
            "takeoff_tick": bool(fl & RP_TAKEOFF_TICK),
            "raw_takeoff": to_speed,
            "dbg": None if not (fl & RP_TAKEOFF_TICK) else (
                int(bool(fl & RP_HIT_PERF)),
                "".join("D" if ticks[j][F_FLAGS] & RP_FL_DUCKING else "." for j in range(max(0, i - 6), i + 1)),
                "".join("G" if ticks[j][F_FLAGS] & RP_FL_ONGROUND else "a" for j in range(max(0, i - 6), i + 1)),
                round(speed, 1), round(landing, 1), int(jumped)),
        })
    return out


# ----------------------------------------------------------------------------
#                               Rendering
# ----------------------------------------------------------------------------

# can change to your own desire
SPEED_DEFAULTS = [
    r"C:\Windows\Fonts\segoeui.ttf",      # Segoe UI Regular
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]
TAKEOFF_DEFAULTS = [
    r"C:\Windows\Fonts\segoeuil.ttf",     # Segoe UI Light
    r"C:\Windows\Fonts\segoeuisl.ttf",    # Segoe UI Semilight
    r"C:\Windows\Fonts\segoeui.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def load_font(font_path, size, defaults, variation=None):
    for p in ([font_path] if font_path else []) + defaults:
        if p and os.path.exists(p):
            font = ImageFont.truetype(p, size)
            if variation:
                try:
                    font.set_variation_by_name(variation)
                except Exception:
                    pass
            return font
    return ImageFont.load_default()


def _patch(text, font, color, w, h, cx, cy):
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.text((cx + 2, cy + 2), text, font=font, fill=COL_SHADOW, anchor="mm")
    d.text((cx, cy), text, font=font, fill=color, anchor="mm")
    return np.asarray(img)


def start_ffmpeg(out_path, width, height, fps):
    return subprocess.Popen([
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{width}x{height}", "-r", str(fps), "-i", "-",
        "-c:v", "qtrle", "-pix_fmt", "argb", out_path,
    ], stdin=subprocess.PIPE)


def render_overlay(replay, ana, out_path, layers="combined", fps=60, width=1920, height=1080,
                   font_path=None, takeoff_font_path=None, exact_time=None, pre_seconds=2.0, frame_range=None, scale=0.65):
    tr = replay["tickrate"]
    run_time = exact_time if exact_time is not None else replay["time"]
    pre_ticks = int(round(pre_seconds * tr))            # GOKZ records 2 s before the timer starts
    total_frames = int(math.ceil(run_time * fps)) + fps  # + 1 s frozen after finish
    a, b = (0, total_frames) if frame_range is None else (frame_range[0], min(frame_range[1], total_frames))

    f_speed = load_font(font_path, max(8, int(66 * scale)), SPEED_DEFAULTS)
    f_to = load_font(takeoff_font_path, max(8, int(40 * scale)), TAKEOFF_DEFAULTS)

    cx = width // 2
    cy = int(height * 0.84)
    # non-overlapping HUD boxes (x0, y0, w, h)
    sp_box = (cx - 200, cy - int(36 * scale), 400, int(66 * scale))       # speed number centred at (cx, cy)
    to_box = (cx - 200, cy + int(30 * scale), 400, int(46 * scale))       # takeoff centred at (cx, cy + 48)

    want_speed = layers in ("combined", "split")
    if layers == "split":
        base, ext = os.path.splitext(out_path)
        targets = {"speed": base + "_speed" + ext, "takeoff": base + "_takeoff" + ext}
        procs = {k: start_ffmpeg(v, width, height, fps) for k, v in targets.items()}
        bufs = {k: np.zeros((height, width, 4), np.uint8) for k in targets}
    else:
        targets = {"all": out_path}
        procs = {"all": start_ffmpeg(out_path, width, height, fps)}
        bufs = {"all": np.zeros((height, width, 4), np.uint8)}
    layer_of = {"speed": "speed", "takeoff": "takeoff"} if layers == "split" else {"speed": "all", "takeoff": "all"}

    cache = {}

    def cached(key, fn):
        if key not in cache:
            if len(cache) > 4000:
                cache.clear()
            cache[key] = fn()
        return cache[key]

    def put(layer, box, arr):
        x0, y0, w, h = box
        bufs[layer][y0:y0 + h, x0:x0 + w] = arr

    for frame in range(a, b):
        t_sec = frame / fps
        tick = min(pre_ticks + int(t_sec * tr), len(ana) - 1)
        info = ana[tick]
        col = COL_WHITE if not info["air"] else COL_JB if info["state"] == "jb" else COL_PERF if info["state"] == "perf" else COL_WHITE

        put(layer_of["speed"], sp_box, cached(("s", info["speed"], col), lambda: _patch(
            str(info["speed"]), f_speed, col, sp_box[2], sp_box[3], sp_box[2] // 2, int(36 * scale))))

        to_col = (235, 230, 225, 220) if col == COL_WHITE else col
        if info["air"] and info["show_takeoff"] and info["takeoff"] > 0:
            txt = f"{info['takeoff']} C" if info["crouch"] else str(info["takeoff"])
            arr = cached(("t", txt, to_col), lambda: _patch(txt, f_to, to_col, to_box[2], to_box[3], to_box[2] // 2, int(23 * scale)))
        else:
            arr = cached(("t", "", to_col), lambda: np.zeros((to_box[3], to_box[2], 4), np.uint8))
        put(layer_of["takeoff"], to_box, arr)

        for k, p in procs.items():
            p.stdin.write(bufs[k].data)

    for p in procs.values():
        p.stdin.close()
        p.wait()
    for v in targets.values():
        print(f"Saved: {v}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="GOKZ .replay -> transparent KZ HUD overlay")
    ap.add_argument("replay")
    ap.add_argument("-o", "--output", default="kz_hud_overlay.mov")
    ap.add_argument("--layers", choices=["combined", "split"], default="combined")
    ap.add_argument("--fps", type=int, default=60)
    ap.add_argument("--exact-time", type=float, default=None, help="override finish time, e.g. 125.859")
    ap.add_argument("--pre-seconds", type=float, default=2.0, help="seconds recorded before timer start")
    ap.add_argument("--font", default=None, help="speed number .ttf (default: Segoe UI Regular)")
    ap.add_argument("--takeoff-font", default=None, help="takeoff line .ttf (default: Segoe UI Light)")
    ap.add_argument("--mode", choices=["auto", "vanilla", "skz", "kzt"], default="auto", help="GOKZ mode (auto = read from replay)")
    ap.add_argument("--rounding", choices=["down", "nearest", "up"], default="down", help="speed rounding (MovementHUD default: down)")
    ap.add_argument("--show-takeoff", choices=["jumps", "all"], default="jumps", help="show takeoff for jumps only (default) or also for walk-offs")
    ap.add_argument("--scale", type=float, default=0.65, help="HUD size multiplier (1.0 = old big size, default 0.65, lower = smaller)")
    ap.add_argument("--frame-range", type=int, nargs=2, metavar=("START", "END"), default=None)
    ap.add_argument("--debug", action="store_true", help="print every takeoff with how it was classified")
    ap.add_argument("--inspect", action="store_true", help="print stats only, no render")
    args = ap.parse_args()

    rep = parse_gokz_replay(args.replay)
    mode_name = MODE_NAMES.get(rep["mode"], "vanilla") if args.mode == "auto" else args.mode
    ana = analyze_ticks(rep["ticks"], mode_name, args.rounding, args.show_takeoff)
    takeoffs = [x for x in ana if x["takeoff_tick"] and x["show_takeoff"]]
    perfs = sum(1 for x in takeoffs if x["state"] == "perf")
    jbs = sum(1 for x in takeoffs if x["state"] == "jb")
    print(f"Map: {rep['map']} | Runner: {rep['alias']} | GOKZ replay v2 | Mode: {mode_name} | Ticks: {len(rep['ticks'])} @ {rep['tickrate']:.0f}")
    print(f"Time: {rep['time']:.3f}s | TPs: {rep['teleports']} | Max speed: {max(x['speed'] for x in ana)}")
    print(f"Takeoffs shown: {len(takeoffs)} | Perfs (green): {perfs} | Jumpbugs (yellow): {jbs}")
    print("script version: modes-v4")
    if args.debug:
        pre = int(round(args.pre_seconds * rep["tickrate"]))
        print("time   shown  state  perf  duck(-6..0)  ground(-6..0)  recorded  landing  jump")
        for i, x in enumerate(ana):
            if x["takeoff_tick"] and i >= pre:
                d = x["dbg"]
                print(f"{(i - pre) / rep['tickrate']:6.2f} {x['takeoff']:5d}  {x['state']:6s} {d[0]}     {d[1]}      {d[2]}      {d[3]:7.1f}   {d[4]:7.1f}  {d[5]}")

    if not args.inspect:
        render_overlay(rep, ana, args.output, layers=args.layers, fps=args.fps, font_path=args.font, takeoff_font_path=args.takeoff_font,
                       exact_time=args.exact_time, pre_seconds=args.pre_seconds, frame_range=args.frame_range, scale=args.scale)