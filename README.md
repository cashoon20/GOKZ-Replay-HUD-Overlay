# GOKZ Replay HUD Overlay

Turn a **CS:GO GOKZ `.replay`** file into mhud-style speed overlays (`.mov` with alpha) that you can drop on top of your gameplay footage in your editor (vegas, davinci resolve etc.)


- Live speed number (updates every frame)
- Takeoff speed under it, with `C` for crouch jumps
- Green for perfect bhops, yellow for jumpbugs (colors only show while airborne, like MovementHUD)
- Takeoff speeds follow the rules of the replay's **GOKZ mode** (Vanilla / SimpleKZ / KZTimer)
- Optional split output: speed and takeoff as two separate layers you can move and scale independently

> Only GOKZ **format v2 run replays** are supported (the normal `.replay` files from GOKZ servers and local runs).

## Requirements

- Python 3.10+
- [Pillow](https://pypi.org/project/pillow/) and [NumPy](https://pypi.org/project/numpy/)
- [ffmpeg](https://ffmpeg.org/) available on your `PATH`

```
pip install pillow numpy
winget install Gyan.FFmpeg
```

## Usage

Combined overlay (speed + takeoff in one file):

```
python hud_overlay.py myrun.replay -o hud.mov
```

Split layers (`hud_speed.mov` and `hud_takeoff.mov`, both full-frame so they line up when stacked):

```
python hud_overlay.py myrun.replay --layers split -o hud.mov
```

Check what the script sees without rendering anything:

```
python hud_overlay.py myrun.replay --inspect
python hud_overlay.py myrun.replay --inspect --debug
```

`--debug` lists every takeoff with its time, how it was classified, the recorded speed and the landing speed. Include this output if you open an issue about a wrong color or number.

### Options

| Option | Default | Description |
|---|---|---|
| `-o`, `--output` | `kz_hud_overlay.mov` | Output file |
| `--layers` | `combined` | `combined` or `split` |
| `--mode` | `auto` | `auto` (read from replay), `vanilla`, `skz`, `kzt` |
| `--rounding` | `down` | `down`, `nearest`, `up` (MovementHUD default is down) |
| `--show-takeoff` | `jumps` | `jumps` (incl. ladder jumps) or `all` (also walk-offs) |
| `--scale` | `0.65` | HUD size multiplier |
| `--font` | Segoe UI Regular | `.ttf` for the speed number |
| `--takeoff-font` | Segoe UI Light | `.ttf` for the takeoff line |
| `--fps` | `60` | Output frame rate |
| `--pre-seconds` | `2.0` | Seconds recorded before the timer starts (skipped) |
| `--exact-time` | from replay | Override the run length in seconds |
| `--frame-range START END` | all | Render only part of the video |
| `--inspect` | off | Print stats and exit |
| `--debug` | off | Print the takeoff table |

Default fonts are Segoe UI on Windows, can update it to your own desired font.

## Using the overlay in an editor

The output is QuickTime Animation (`qtrle`) with an alpha channel, 1920x1080. Put the `.mov` on a track above your gameplay and line it up with the moment the timer starts.

The video starts at the **timer start** of the run, not at the beginning of the replay file. GOKZ records about 2 seconds before the timer starts, and the script skips those.

## How takeoff speed is calculated

For normal jumps, the takeoff speed is the real speed on the takeoff tick (for example 250 C on a vanilla longjump).

For **perfs and jumpbugs**, the displayed takeoff speed is capped per mode, using the same formulas as the GOKZ mode plugins and replay playback:

| Mode | Perf / jumpbug takeoff speed |
|---|---|
| Vanilla | `min(landing, 286)` |
| KZTimer | `min(landing, 380)` |
| SimpleKZ | `min(landing, 0.2 * landing + 200)` |

The mode is read from the replay header (0 = VNL, 1 = SKZ, 2 = KZT).

## How perfs and jumpbugs are detected

- **Perf:** the replay stores a perf flag on the takeoff tick, and the script uses it directly.
- **Jumpbug:** the replay has no jumpbug flag, so the script detects the pattern: crouched in the air, stood up within the last 3 ticks (or on the takeoff tick), at most 1 tick on the ground, then a jump. Ladder exits and teleports never count(not an issue in this version, but it was in my older versions of this script). This check runs before the perf check, because the game also marks many jumpbugs as perfs.

## Known limitations

- Jumpbug detection is a heuristic based on replay data. It can miss a jumpbug or flag the wrong takeoff. If you encounter this issue, please contact me and provide an example of it.
- SKZ also applies a prestrafe modifier to perf takeoff speed that is not stored in the replay, so SKZ takeoffs can read slightly low.
- Tested on all modes.
- Only run replays in format v2 are supported. (although, this shouldn't really be an issue since all replays are in format v2 now)

## Credits

The replay format, takeoff rules and HUD behavior were worked out from the open-source [GOKZ](https://github.com/KZGlobalTeam/gokz) and [MovementHUD](https://github.com/zer0k-z/movementhud) projects. This tool is not affiliated with either.
