"""Happy Bird: flap through the pipes, right in your terminal."""

from __future__ import annotations

import asyncio
import json
import math
import os
import random
import threading
import time
from array import array
from dataclasses import dataclass
from pathlib import Path

from prompt_toolkit.application import Application
from prompt_toolkit.key_binding import KeyBindings, KeyPressEvent
from prompt_toolkit.layout import Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.output.color_depth import ColorDepth

FPS = 30
DT = 1.0 / FPS
GRAVITY = 170.0
FLAP_VELOCITY = -50.0
MAX_FALL_SPEED = 75.0
BASE_SPEED = 18.0
MAX_SPEED = 32.0
SPEED_PER_POINT = 0.4
BASE_GAP = 24.0
MIN_GAP = 14.0
GAP_SHRINK_PER_POINT = 0.3
PIPE_WIDTH = 6
PIPE_SPACING = 32
GROUND_PX = 5
CLOUD_PARALLAX = 0.3
RESTART_DELAY = 0.6
MIN_COLS, MIN_ROWS = 40, 16
SAMPLE_RATE = 22050
AUDIO_BLOCK = 512
MASTER_VOLUME = 0.8
MUSIC_EIGHTH = 0.2

SKY_TOP = (78, 192, 233)
SKY_BOTTOM = (196, 238, 250)
PIPE_LIGHT = "#9be24f"
PIPE_BODY = "#5fae24"
PIPE_DARK = "#3b7314"
PIPE_CAP = "#73c62e"
GRASS_LIGHT = "#6fd14a"
GRASS_DARK = "#4c9c2e"
DIRT_LIGHT = "#e2d797"
DIRT_DARK = "#cdb56d"
CLOUD = "#ffffff"
CLOUD_SHADE = "#e3f4fa"
OVERLAY_STYLE = "bg:#2b2b2b fg:#ffffff bold"
STATUS_STYLE = "bg:#1b1b1b fg:#e8e8e8"

BIRD_PALETTE = {
    "Y": "#f7d51d",
    "w": "#e09b00",
    "W": "#ffffff",
    "K": "#202020",
    "O": "#f5741f",
}
BIRD_FRAMES = [
    [
        ".wYYW.",
        "wwYYKO",
        "YYYYOO",
        ".YYY..",
    ],
    [
        "..YYW.",
        "YYYYKO",
        "wwYYOO",
        ".wYY..",
    ],
]
BIRD_W = len(BIRD_FRAMES[0][0])
BIRD_H = len(BIRD_FRAMES[0])


@dataclass
class Pipe:
    """A pipe pair: x is its left column, the gap is centred on gap_center (in pixels)."""

    x: float
    gap_center: float
    gap: float
    scored: bool = False


@dataclass
class Cloud:
    """A background cloud drawn as an ellipse of width w pixels, scrolling with parallax."""

    x: float
    y: float
    w: int


def highscore_path() -> Path:
    """Return where the high score is stored, following XDG_DATA_HOME when it is set."""
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "happybird" / "highscore.json"


def load_highscore() -> int:
    """Read the saved high score, or 0 if there is none or the file is unreadable."""
    try:
        return int(json.loads(highscore_path().read_text())["best"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0


def save_highscore(best: int) -> None:
    """Write the high score to disk, silently giving up if the location is not writable."""
    path = highscore_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"best": best}))
    except OSError:
        pass


def synth(
    freq_start: float,
    freq_end: float,
    duration: float,
    wave: str = "square",
    volume: float = 0.3,
    decay: float = 1.0,
    duty: float = 0.5,
) -> list[float]:
    """Generate a mono tone sweeping from freq_start to freq_end, shaped by a fade-out envelope.

    wave is "square", "triangle" or "noise"; decay is the exponent of the (1 - t) fade,
    so small values sustain and large values die away quickly.
    """
    n = max(1, int(duration * SAMPLE_RATE))
    attack = max(1, int(0.004 * SAMPLE_RATE))
    phase = 0.0
    out = []
    for i in range(n):
        t = i / n
        phase = (phase + (freq_start + (freq_end - freq_start) * t) / SAMPLE_RATE) % 1.0
        if wave == "triangle":
            s = 4.0 * abs(phase - 0.5) - 1.0
        elif wave == "noise":
            s = random.uniform(-1.0, 1.0)
        else:
            s = 1.0 if phase < duty else -1.0
        out.append(s * volume * min(1.0, i / attack) * (1.0 - t) ** decay)
    return out


def mix(*tracks: list[float]) -> list[float]:
    """Sum tracks sample by sample, padding shorter ones with silence."""
    out = [0.0] * max(len(t) for t in tracks)
    for track in tracks:
        for i, s in enumerate(track):
            out[i] += s
    return out


def midi_freq(note: int) -> float:
    """Convert a MIDI note number to its frequency in Hz."""
    return 440.0 * 2 ** ((note - 69) / 12)


def melody(notes: list[int | None], length: float, wave: str, volume: float, decay: float, duty: float = 0.5) -> list[float]:
    """Render a sequence of MIDI notes (None is a rest), each lasting length seconds."""
    out: list[float] = []
    for note in notes:
        if note is None:
            out += [0.0] * int(length * SAMPLE_RATE)
        else:
            f = midi_freq(note)
            out += synth(f, f, length, wave, volume, decay, duty)
    return out


def make_sounds() -> dict[str, list[float]]:
    """Synthesize every sound effect and the background music loop."""
    lead = [
        72, 76, 79, 76, 77, 76, 74, None,
        72, 74, 76, 72, 69, None, 67, None,
        72, 76, 79, 84, 83, 79, 77, 76,
        74, 76, 74, 71, 72, None, None, None,
    ]
    bass = [48, 55, 45, 43, 48, 53, 43, 48]
    return {
        "flap": synth(380, 820, 0.09, "square", 0.22, 1.5, 0.25),
        "point": synth(988, 988, 0.07, "square", 0.2, 0.3) + synth(1319, 1319, 0.16, "square", 0.2, 1.2),
        "crash": mix(synth(0, 0, 0.18, "noise", 0.25, 2.0), synth(420, 90, 0.45, "triangle", 0.25, 1.0)),
        "music": mix(
            melody(lead, MUSIC_EIGHTH, "square", 0.07, 0.6, 0.25),
            melody([n for n in bass for _ in range(2)], MUSIC_EIGHTH * 2, "triangle", 0.18, 0.4),
        ),
    }


class Audio:
    """Plays effects and looping music through sounddevice; stays silent if no audio device works."""

    def __init__(self) -> None:
        """Synthesize the sounds and open a low-latency output stream, falling back to silence."""
        self.available = False
        self.muted = False
        self.music_on = False
        self.music_pos = 0
        self.voices: list[list] = []
        self.lock = threading.Lock()
        self.stream = None
        try:
            import sounddevice

            self.sounds = make_sounds()
            self.stream = sounddevice.RawOutputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=AUDIO_BLOCK,
                latency="low",
                callback=self._callback,
            )
            self.stream.start()
            self.available = True
        except Exception:
            self.stream = None

    @property
    def label(self) -> str:
        """Short sound state for the status bar: on, off, or n/a without an audio device."""
        if not self.available:
            return "n/a"
        return "off" if self.muted else "on"

    def play(self, name: str) -> None:
        """Start a sound effect; it overlaps with anything already playing."""
        if self.available and not self.muted:
            with self.lock:
                self.voices.append([self.sounds[name], 0])

    def set_music(self, on: bool, restart: bool = False) -> None:
        """Turn the music loop on or off, optionally rewinding it to the start."""
        with self.lock:
            self.music_on = on
            if restart:
                self.music_pos = 0

    def toggle_mute(self) -> None:
        """Mute or unmute everything, dropping effects that are mid-play when muting."""
        with self.lock:
            self.muted = not self.muted
            self.voices.clear()

    def close(self) -> None:
        """Stop and close the output stream."""
        if self.stream is not None:
            self.stream.stop()
            self.stream.close()

    def _callback(self, outdata, frames: int, time_info, status) -> None:
        """Mix the active effects and the music into one block of 16-bit samples for PortAudio."""
        buf = [0.0] * frames
        with self.lock:
            if not self.muted:
                for voice in self.voices:
                    samples, pos = voice
                    for i, s in enumerate(samples[pos : pos + frames]):
                        buf[i] += s
                    voice[1] = pos + frames
                self.voices = [v for v in self.voices if v[1] < len(v[0])]
                if self.music_on:
                    music = self.sounds["music"]
                    pos = self.music_pos
                    for i in range(frames):
                        buf[i] += music[pos]
                        pos += 1
                        if pos >= len(music):
                            pos = 0
                    self.music_pos = pos
        peak = 32767 * MASTER_VOLUME
        outdata[:] = array("h", (int(max(-1.0, min(1.0, s)) * peak) for s in buf)).tobytes()


def lerp_color(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> str:
    """Blend two RGB colors by t in [0, 1] and return the result as a #rrggbb string."""
    r, g, bl = (round(a[i] + (b[i] - a[i]) * t) for i in range(3))
    return f"#{r:02x}{g:02x}{bl:02x}"


class Game:
    """All game state plus the step (physics) and render (half-block pixels) logic."""

    def __init__(self) -> None:
        """Create a game sized for a default terminal and load the saved high score."""
        self.cols = 80
        self.rows = 24
        self.best = load_highscore()
        self.sky_cache: dict[int, list[str]] = {}
        self.events: list[str] = []
        self.sound_label = "n/a"
        self.reset()

    @property
    def height_px(self) -> int:
        """Height of the play field in pixels: two per terminal row, minus the status line."""
        return (self.rows - 1) * 2

    @property
    def ground_top(self) -> int:
        """Pixel row where the ground starts."""
        return self.height_px - GROUND_PX

    @property
    def bird_x(self) -> int:
        """Fixed column of the bird's left edge."""
        return self.cols // 4

    @property
    def speed(self) -> float:
        """Current horizontal scroll speed in columns per second, rising with the score."""
        return min(MAX_SPEED, BASE_SPEED + self.score * SPEED_PER_POINT)

    @property
    def gap(self) -> float:
        """Gap size in pixels for newly spawned pipes, shrinking with the score."""
        return max(MIN_GAP, BASE_GAP - self.score * GAP_SHRINK_PER_POINT)

    def reset(self) -> None:
        """Put the game back in the ready state with no pipes and a hovering bird."""
        self.state = "ready"
        self.score = 0
        self.new_best = False
        self.t = 0.0
        self.died_at = 0.0
        self.y = self.ground_top / 2 - BIRD_H / 2
        self.vy = 0.0
        self.pipes: list[Pipe] = []
        self.ground_offset = 0.0
        self.clouds = [self.make_cloud(random.uniform(0, self.cols)) for _ in range(max(3, self.cols // 25))]

    def resize(self, cols: int, rows: int) -> None:
        """Adopt the current terminal size; physics and drawing read it from here."""
        self.cols, self.rows = cols, rows

    def too_small(self) -> bool:
        """Whether the terminal is too small to play in."""
        return self.cols < MIN_COLS or self.rows < MIN_ROWS

    def make_cloud(self, x: float) -> Cloud:
        """Create a cloud at column x with a random size and height in the upper sky."""
        return Cloud(x=x, y=random.uniform(2, max(3, self.height_px * 0.35)), w=random.randint(8, 18))

    def flap(self) -> None:
        """Handle the flap key: start the game, flap, or restart after a crash."""
        if self.state == "ready":
            self.state = "playing"
            self.vy = FLAP_VELOCITY
            self.events.append("flap")
        elif self.state == "playing":
            self.vy = FLAP_VELOCITY
            self.events.append("flap")
        elif self.state == "dead" and self.t - self.died_at >= RESTART_DELAY:
            self.reset()

    def toggle_pause(self) -> None:
        """Pause a running game, or resume a paused one."""
        if self.state == "playing":
            self.state = "paused"
        elif self.state == "paused":
            self.state = "playing"

    def spawn_pipe(self) -> None:
        """Add a pipe just off the right edge, its gap not too far from the previous one."""
        gap = self.gap
        lo = 3 + gap / 2
        hi = self.ground_top - 3 - gap / 2
        if hi <= lo:
            center = self.ground_top / 2
        else:
            center = random.uniform(lo, hi)
            if self.pipes:
                max_jump = self.height_px * 0.35
                prev = self.pipes[-1].gap_center
                center = min(max(center, prev - max_jump), prev + max_jump)
        x = self.pipes[-1].x + PIPE_SPACING if self.pipes else float(self.cols + 2)
        self.pipes.append(Pipe(x=x, gap_center=center, gap=gap))

    def step(self, dt: float) -> None:
        """Advance the world by dt seconds: scrolling, gravity, pipes, scoring and crashes."""
        if self.too_small() or self.state == "paused":
            return
        self.t += dt
        if self.state in ("ready", "playing"):
            self.ground_offset += self.speed * dt
            for cloud in self.clouds:
                cloud.x -= self.speed * CLOUD_PARALLAX * dt
                if cloud.x + cloud.w < 0:
                    new = self.make_cloud(self.cols + random.uniform(0, 20))
                    cloud.x, cloud.y, cloud.w = new.x, new.y, new.w
        if self.state == "ready":
            self.y = self.ground_top / 2 - BIRD_H / 2 + math.sin(self.t * 4) * 2
            return
        self.vy = min(MAX_FALL_SPEED, self.vy + GRAVITY * dt)
        self.y += self.vy * dt
        if self.state == "dead":
            self.y = min(self.y, self.ground_top - BIRD_H)
            return
        if self.y < 0:
            self.y, self.vy = 0.0, 0.0
        for pipe in self.pipes:
            pipe.x -= self.speed * dt
        self.pipes = [p for p in self.pipes if p.x + PIPE_WIDTH + 1 >= 0]
        while not self.pipes or self.pipes[-1].x <= self.cols + 2 - PIPE_SPACING:
            self.spawn_pipe()
        for pipe in self.pipes:
            if not pipe.scored and round(pipe.x) + PIPE_WIDTH < self.bird_x:
                pipe.scored = True
                self.score += 1
                self.events.append("point")
        if self.collides():
            self.die()

    def bird_pixels(self) -> list[tuple[int, int, str]]:
        """Return (x, y, color) for every opaque pixel of the bird's current animation frame."""
        frame = BIRD_FRAMES[int(self.t * 8) % 2] if self.state != "dead" else BIRD_FRAMES[0]
        top = round(self.y)
        return [
            (self.bird_x + dx, top + dy, BIRD_PALETTE[ch])
            for dy, line in enumerate(frame)
            for dx, ch in enumerate(line)
            if ch != "."
        ]

    def collides(self) -> bool:
        """Whether any bird pixel touches the ground or a pipe."""
        for x, y, _ in self.bird_pixels():
            if y >= self.ground_top:
                return True
            for pipe in self.pipes:
                if pipe_pixel(pipe, x, y) is not None:
                    return True
        return False

    def die(self) -> None:
        """End the run, recording and saving a new high score if one was set."""
        self.state = "dead"
        self.events.append("crash")
        self.died_at = self.t
        self.vy = max(self.vy, 0.0)
        if self.score > self.best:
            self.best = self.score
            self.new_best = True
            save_highscore(self.best)

    def sky(self) -> list[str]:
        """Return the sky gradient color for every pixel row, cached per field height."""
        h = self.height_px
        if h not in self.sky_cache:
            self.sky_cache[h] = [lerp_color(SKY_TOP, SKY_BOTTOM, y / max(1, h - 1)) for y in range(h)]
        return self.sky_cache[h]

    def paint(self) -> list[list[str]]:
        """Draw the world into a pixel grid of #rrggbb colors, back to front."""
        cols, h, gt = self.cols, self.height_px, self.ground_top
        grid = [[c] * cols for c in self.sky()]
        for cloud in self.clouds:
            ch = max(3, cloud.w // 3)
            for dy in range(ch):
                py = int(cloud.y) + dy
                if not 0 <= py < gt:
                    continue
                ny = (dy + 0.5 - ch / 2) / (ch / 2)
                for dx in range(cloud.w):
                    px = int(cloud.x) + dx
                    nx = (dx + 0.5 - cloud.w / 2) / (cloud.w / 2)
                    if 0 <= px < cols and nx * nx + ny * ny <= 1:
                        grid[py][px] = CLOUD_SHADE if ny > 0.4 else CLOUD
        for pipe in self.pipes:
            left = round(pipe.x)
            for px in range(max(0, left - 1), min(cols, left + PIPE_WIDTH + 1)):
                for py in range(gt):
                    color = pipe_pixel(pipe, px, py)
                    if color:
                        grid[py][px] = color
        offset = int(self.ground_offset)
        for py in range(gt, h):
            row = grid[py]
            depth = py - gt
            for px in range(cols):
                if depth == 0:
                    row[px] = GRASS_LIGHT if ((px + offset) // 3) % 2 else GRASS_DARK
                elif depth == 1:
                    row[px] = GRASS_DARK
                else:
                    row[px] = DIRT_DARK if ((px + offset + depth) // 2) % 2 else DIRT_LIGHT
        for x, y, color in self.bird_pixels():
            if 0 <= x < cols and 0 <= y < h:
                grid[y][x] = color
        return grid

    def overlay_lines(self) -> list[str]:
        """Return the centred message box text for the current state, if any."""
        if self.state == "ready":
            return ["H A P P Y   B I R D", "", "space / ↑ / w  to flap", "p pause   m sound   q quit"]
        if self.state == "paused":
            return ["PAUSED", "", "press p to resume"]
        if self.state == "dead":
            lines = ["GAME OVER", "", f"score {self.score}   best {self.best}"]
            if self.new_best:
                lines.append("★ NEW BEST! ★")
            if self.t - self.died_at >= RESTART_DELAY:
                lines += ["", "press space to play again"]
            return lines
        return []

    def render(self, cols: int, rows: int) -> list[tuple[str, str]]:
        """Render the whole screen as prompt_toolkit formatted text fragments."""
        self.resize(cols, rows)
        if self.too_small():
            return [("", f"Happy Bird needs at least {MIN_COLS}x{MIN_ROWS}, this terminal is {cols}x{rows}.")]
        grid = self.paint()
        cells: list[list[tuple[str, str]]] = []
        for r in range(rows - 1):
            top_row, bot_row = grid[2 * r], grid[2 * r + 1]
            cells.append(
                [
                    (f"bg:{top}", " ") if top == bot else (f"fg:{top} bg:{bot}", "▀")
                    for top, bot in zip(top_row, bot_row)
                ]
            )
        if self.state == "playing":
            put_text(cells, 1, f" {self.score} ", OVERLAY_STYLE)
        lines = self.overlay_lines()
        if lines:
            width = max(len(line) for line in lines) + 6
            start = (rows - 1) // 2 - (len(lines) + 2) // 2
            for i, line in enumerate(["", *lines, ""]):
                put_text(cells, start + i, line.center(width), OVERLAY_STYLE)
        fragments: list[tuple[str, str]] = []
        for r, row in enumerate(cells):
            style, text = row[0][0], []
            for s, ch in row:
                if s != style:
                    fragments.append((style, "".join(text)))
                    style, text = s, []
                text.append(ch)
            fragments.append((style, "".join(text)))
            fragments.append(("", "\n"))
        left = f" Score {self.score}   Best {self.best}"
        right = f"space/↑ flap   p pause   m sound {self.sound_label}   q quit "
        fragments.append((STATUS_STYLE, (left + right.rjust(cols - len(left)))[:cols]))
        return fragments


def pipe_pixel(pipe: Pipe, px: int, py: int) -> str | None:
    """Return the pipe's color at pixel (px, py), or None if that pixel is not part of the pipe."""
    left = round(pipe.x)
    right = left + PIPE_WIDTH - 1
    gap_top = int(pipe.gap_center - pipe.gap / 2)
    gap_bottom = int(pipe.gap_center + pipe.gap / 2)
    if gap_top <= py < gap_bottom:
        return None
    if gap_top - 2 <= py < gap_top or gap_bottom <= py < gap_bottom + 2:
        if px == left - 1 or px == right + 1:
            return PIPE_DARK
        if left <= px <= right:
            return PIPE_LIGHT if px == left else PIPE_CAP
        return None
    if left <= px <= right:
        if px == left:
            return PIPE_LIGHT
        if px == right:
            return PIPE_DARK
        return PIPE_BODY
    return None


def put_text(cells: list[list[tuple[str, str]]], row: int, text: str, style: str) -> None:
    """Write text centred horizontally on a cell row, replacing the pixels underneath."""
    if not 0 <= row < len(cells):
        return
    width = len(cells[row])
    start = max(0, (width - len(text)) // 2)
    for i, ch in enumerate(text[: width - start]):
        cells[row][start + i] = (style, ch)


def sync_audio(game: Game, audio: Audio, prev_state: str) -> None:
    """Play the game's queued sound events and keep the music in step with the game state."""
    for event in game.events:
        audio.play(event)
    game.events.clear()
    if game.state != prev_state:
        audio.set_music(game.state == "playing", restart=prev_state == "ready")
    game.sound_label = audio.label


async def tick(app: Application, game: Game, audio: Audio) -> None:
    """Run the fixed-timestep game loop, drive the audio and redraw the screen every frame."""
    last = time.perf_counter()
    acc = 0.0
    prev_state = game.state
    while True:
        await asyncio.sleep(DT)
        now = time.perf_counter()
        acc += min(now - last, 0.25)
        last = now
        size = app.output.get_size()
        game.resize(size.columns, size.rows)
        while acc >= DT:
            game.step(DT)
            acc -= DT
        sync_audio(game, audio, prev_state)
        prev_state = game.state
        app.invalidate()


def build_app(game: Game, audio: Audio) -> Application:
    """Wire the game to a full-screen truecolor prompt_toolkit application with key bindings."""
    kb = KeyBindings()

    @kb.add(" ")
    @kb.add("up")
    @kb.add("w")
    def _flap(event: KeyPressEvent) -> None:
        """Flap, start, or restart."""
        game.flap()

    @kb.add("p")
    def _pause(event: KeyPressEvent) -> None:
        """Toggle pause."""
        game.toggle_pause()

    @kb.add("m")
    def _mute(event: KeyPressEvent) -> None:
        """Toggle all sound on or off."""
        audio.toggle_mute()
        game.sound_label = audio.label

    @kb.add("q")
    @kb.add("c-c")
    def _quit(event: KeyPressEvent) -> None:
        """Quit the game."""
        event.app.exit()

    def get_text() -> list[tuple[str, str]]:
        """Render the game at the terminal's current size."""
        size = app.output.get_size()
        return game.render(size.columns, size.rows)

    app: Application = Application(
        layout=Layout(Window(FormattedTextControl(get_text, show_cursor=False))),
        key_bindings=kb,
        full_screen=True,
        color_depth=ColorDepth.TRUE_COLOR,
    )
    return app


async def main_async() -> None:
    """Start the game loop alongside the application and stop it when the app exits."""
    game = Game()
    audio = Audio()
    game.sound_label = audio.label
    app = build_app(game, audio)
    loop_task = asyncio.create_task(tick(app, game, audio))
    try:
        await app.run_async()
    finally:
        loop_task.cancel()
        audio.close()


def main() -> None:
    """Entry point: run Happy Bird until the player quits."""
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
