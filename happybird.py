"""Happy Bird: flap through the pipes, right in your terminal."""

from __future__ import annotations

import asyncio
import json
import math
import multiprocessing
import os
import random
import subprocess
import sys
import threading
import time
from array import array
from dataclasses import dataclass
from multiprocessing.connection import Connection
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
GAMEOVER_SONG_DELAY = 0.5
SPIN_RATE = 12.0
FLASH_TIME = 0.07
MAX_FALL_WAIT = 1.0
FEATHER_GRAVITY = 60.0
FEATHER_MAX_FALL = 25.0
FEATHER_DRAG = 2.0
MIN_COLS, MIN_ROWS = 40, 16
APPLE_TERMINAL = "Apple_Terminal"
MIN_TERMINAL_FONT = 4
OSASCRIPT_TIMEOUT = 3.0
SAMPLE_RATE = 44100
AUDIO_BLOCK = 512
AUDIO_LATENCY = 0.06
AUDIO_START_TIMEOUT = 5.0
RETRIGGER_SOUNDS = {"flap"}
RETRIGGER_MIN_GAP = 0.08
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
FLASH_COLOR = "#ffffff"
EYE_STYLE = f"fg:#202020 bg:{BIRD_PALETTE['Y']} bold"
FEATHER_COLORS = [BIRD_PALETTE["Y"], BIRD_PALETTE["W"], BIRD_PALETTE["w"]]


def rotate_cw(frame: list[str]) -> list[str]:
    """Rotate a sprite frame (list of equal-length strings) 90 degrees clockwise."""
    h = len(frame)
    return ["".join(frame[h - 1 - r][c] for r in range(h)) for c in range(len(frame[0]))]


BIRD_SPIN = [BIRD_FRAMES[0]]
for _ in range(3):
    BIRD_SPIN.append(rotate_cw(BIRD_SPIN[-1]))
BIRD_CRASHED = BIRD_FRAMES[0][::-1]


@dataclass
class Feather:
    """A feather particle from the crash: position in pixels, velocity in pixels per second."""

    x: float
    y: float
    vx: float
    vy: float
    color: str
    life: float
    age: float = 0.0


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


def poly_blep(t: float, dt: float) -> float:
    """PolyBLEP correction for a waveform step at phase 0, used to band-limit square waves.

    t is the phase in [0, 1) measured from the step and dt the phase increment per sample;
    the result smooths the two samples around the step so its harmonics do not alias.
    """
    if t < dt:
        t /= dt
        return t + t - t * t - 1.0
    if t > 1.0 - dt:
        t = (t - 1.0) / dt
        return t * t + t + t + 1.0
    return 0.0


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
        dt = (freq_start + (freq_end - freq_start) * t) / SAMPLE_RATE
        phase = (phase + dt) % 1.0
        if wave == "triangle":
            s = 4.0 * abs(phase - 0.5) - 1.0
        elif wave == "noise":
            s = random.uniform(-1.0, 1.0)
        else:
            s = 1.0 if phase < duty else -1.0
            if dt > 0:
                s += poly_blep(phase, dt) - poly_blep((phase - duty) % 1.0, dt)
            s -= 2.0 * duty - 1.0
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
        "gameover": mix(
            melody([79, 75, 72, None, 74, 71, 67, None], 0.15, "square", 0.1, 0.6)
            + synth(midi_freq(60), midi_freq(60), 0.8, "square", 0.1, 1.5),
            melody([48, 43], 0.6, "triangle", 0.2, 0.5)
            + synth(midi_freq(36), midi_freq(36), 0.8, "triangle", 0.22, 1.2),
        ),
        "music": mix(
            melody(lead, MUSIC_EIGHTH, "square", 0.07, 0.6, 0.25),
            melody([n for n in bass for _ in range(2)], MUSIC_EIGHTH * 2, "triangle", 0.18, 0.4),
        ),
    }


class Mixer:
    """Plays effects and looping music through sounddevice; runs inside the audio process."""

    def __init__(self) -> None:
        """Synthesize the sounds and open the output stream, falling back to silence on any error."""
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
                latency=AUDIO_LATENCY,
                callback=self._callback,
            )
            self.stream.start()
            self.available = True
        except Exception:
            self.stream = None

    def play(self, name: str) -> None:
        """Start a sound effect, overlapping other sounds.

        A retrigger sound never overlaps itself: it cuts off its previous instance, or is skipped
        if that instance started less than RETRIGGER_MIN_GAP ago, so rapid presses cannot buzz.
        """
        if self.available and not self.muted:
            samples = self.sounds[name]
            with self.lock:
                if name in RETRIGGER_SOUNDS:
                    if any(v[0] is samples and v[1] < RETRIGGER_MIN_GAP * SAMPLE_RATE for v in self.voices):
                        return
                    self.voices = [v for v in self.voices if v[0] is not samples]
                self.voices.append([samples, 0])

    def stop(self, name: str) -> None:
        """Cut off every playing instance of the named sound effect."""
        if self.available:
            with self.lock:
                self.voices = [v for v in self.voices if v[0] is not self.sounds[name]]

    def set_music(self, on: bool, restart: bool = False) -> None:
        """Turn the music loop on or off, optionally rewinding it to the start."""
        with self.lock:
            self.music_on = on
            if restart:
                self.music_pos = 0

    def set_muted(self, muted: bool) -> None:
        """Mute or unmute everything, dropping effects that are mid-play."""
        with self.lock:
            self.muted = muted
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


def audio_process(conn: Connection) -> None:
    """Entry point of the audio process: open a Mixer, report whether it works, then obey commands.

    Runs in its own interpreter so the game's rendering can never starve the audio callback.
    Its stdout and stderr are silenced so audio library warnings cannot draw over the game.
    """
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, 1)
    os.dup2(devnull, 2)
    mixer = Mixer()
    conn.send(mixer.available)
    if not mixer.available:
        return
    actions = {
        "play": mixer.play,
        "stop": mixer.stop,
        "music": mixer.set_music,
        "mute": mixer.set_muted,
    }
    try:
        while True:
            command, *args = conn.recv()
            if command == "quit":
                break
            actions[command](*args)
    except (EOFError, OSError):
        pass
    finally:
        mixer.close()


class Audio:
    """Game-side handle to the audio process; every call is a small message, so it never blocks the game."""

    def __init__(self) -> None:
        """Start the audio process and wait briefly for it to report whether sound works."""
        self.available = False
        self.muted = False
        self.proc = None
        self.conn = None
        try:
            ctx = multiprocessing.get_context("spawn")
            self.conn, child = ctx.Pipe()
            self.proc = ctx.Process(target=audio_process, args=(child,), daemon=True)
            self.proc.start()
            child.close()
            if self.conn.poll(AUDIO_START_TIMEOUT):
                self.available = bool(self.conn.recv())
        except Exception:
            self.available = False

    @property
    def label(self) -> str:
        """Short sound state for the status bar: on, off, or n/a without an audio device."""
        if not self.available:
            return "n/a"
        return "off" if self.muted else "on"

    def _send(self, *command: object) -> None:
        """Send a command to the audio process, going silent if the process has gone away."""
        if not self.available:
            return
        try:
            self.conn.send(command)
        except OSError:
            self.available = False

    def play(self, name: str) -> None:
        """Ask the audio process to play a sound effect."""
        if not self.muted:
            self._send("play", name)

    def stop(self, name: str) -> None:
        """Ask the audio process to cut off a sound effect."""
        self._send("stop", name)

    def set_music(self, on: bool, restart: bool = False) -> None:
        """Ask the audio process to turn the music loop on or off, optionally from the start."""
        self._send("music", on, restart)

    def toggle_mute(self) -> None:
        """Mute or unmute all sound."""
        self.muted = not self.muted
        self._send("mute", self.muted)

    def close(self) -> None:
        """Tell the audio process to stop, and make sure it is gone."""
        self._send("quit")
        if self.proc is not None:
            self.proc.join(timeout=1.0)
            if self.proc.is_alive():
                self.proc.terminate()


def lerp_color(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> str:
    """Blend two RGB colors by t in [0, 1] and return the result as a #rrggbb string."""
    r, g, bl = (round(a[i] + (b[i] - a[i]) * t) for i in range(3))
    return f"#{r:02x}{g:02x}{bl:02x}"


def hex_rgb(color: str) -> tuple[int, int, int]:
    """Parse a #rrggbb string into an RGB tuple."""
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


class Game:
    """All game state plus the step (physics) and render (half-block pixels) logic."""

    def __init__(self, wide: bool = False) -> None:
        """Create a game sized for a default terminal and load the saved high score.

        wide draws each pixel as two coloured spaces instead of half a block character,
        for terminals such as Apple Terminal whose block glyphs leave gaps between rows.
        """
        self.wide = wide
        self.cols = 80
        self.rows = 24
        self.best = load_highscore()
        self.sky_cache: dict[int, list[str]] = {}
        self.events: list[str] = []
        self.sound_label = "n/a"
        self.reset()

    @property
    def height_px(self) -> int:
        """Height of the play field in pixels, minus the status line: two per row, or one in wide mode."""
        return (self.rows - 1) * (1 if self.wide else 2)

    @property
    def px_w(self) -> int:
        """Width of the play field in pixels: one per column, or one per two columns in wide mode."""
        return self.cols // 2 if self.wide else self.cols

    def min_size(self) -> tuple[int, int]:
        """Smallest terminal (columns, rows) that gives the play field its minimum pixel size."""
        if self.wide:
            return MIN_COLS * 2, (MIN_ROWS - 1) * 2 + 1
        return MIN_COLS, MIN_ROWS

    @property
    def ground_top(self) -> int:
        """Pixel row where the ground starts."""
        return self.height_px - GROUND_PX

    @property
    def bird_x(self) -> int:
        """Fixed column of the bird's left edge."""
        return self.px_w // 4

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
        self.gameover_played = False
        self.t = 0.0
        self.died_at = 0.0
        self.landed_at: float | None = None
        self.settled_at: float | None = None
        self.feathers: list[Feather] = []
        self.y = self.ground_top / 2 - BIRD_H / 2
        self.vy = 0.0
        self.pipes: list[Pipe] = []
        self.ground_offset = 0.0
        self.clouds = [self.make_cloud(random.uniform(0, self.px_w)) for _ in range(max(3, self.px_w // 25))]

    def resize(self, cols: int, rows: int) -> None:
        """Adopt the current terminal size; physics and drawing read it from here."""
        self.cols, self.rows = cols, rows

    def too_small(self) -> bool:
        """Whether the terminal is too small to play in."""
        min_cols, min_rows = self.min_size()
        return self.cols < min_cols or self.rows < min_rows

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
        elif self.state == "dead" and self.settled_at is not None and self.t - self.settled_at >= RESTART_DELAY:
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
        x = self.pipes[-1].x + PIPE_SPACING if self.pipes else float(self.px_w + 2)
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
                    new = self.make_cloud(self.px_w + random.uniform(0, 20))
                    cloud.x, cloud.y, cloud.w = new.x, new.y, new.w
        if self.state == "ready":
            self.y = self.ground_top / 2 - BIRD_H / 2 + math.sin(self.t * 4) * 2
            return
        self.vy = min(MAX_FALL_SPEED, self.vy + GRAVITY * dt)
        self.y += self.vy * dt
        if self.state == "dead":
            self.step_crash(dt)
            if not self.gameover_played and self.t - self.died_at >= GAMEOVER_SONG_DELAY:
                self.gameover_played = True
                self.events.append("gameover")
            return
        if self.y < 0:
            self.y, self.vy = 0.0, 0.0
        for pipe in self.pipes:
            pipe.x -= self.speed * dt
        self.pipes = [p for p in self.pipes if p.x + PIPE_WIDTH + 1 >= 0]
        while not self.pipes or self.pipes[-1].x <= self.px_w + 2 - PIPE_SPACING:
            self.spawn_pipe()
        for pipe in self.pipes:
            if not pipe.scored and round(pipe.x) + PIPE_WIDTH < self.bird_x:
                pipe.scored = True
                self.score += 1
                self.events.append("point")
        if self.collides():
            self.die()

    def step_crash(self, dt: float) -> None:
        """Animate the crash: the bird tumbles until it lands, feathers drift, and the crash settles.

        The crash counts as settled once the bird lands, or after MAX_FALL_WAIT at the latest;
        the game over box and the restart delay start from that moment.
        """
        if self.landed_at is None:
            if max(y for _, y, _ in self.bird_pixels()) >= self.ground_top - 1:
                self.landed_at = self.t
        if self.landed_at is not None:
            self.y, self.vy = float(self.ground_top - BIRD_H), 0.0
        if self.settled_at is None and (self.landed_at is not None or self.t - self.died_at >= MAX_FALL_WAIT):
            self.settled_at = self.t
        for f in self.feathers:
            f.age += dt
            f.vx -= f.vx * FEATHER_DRAG * dt
            f.vy = min(FEATHER_MAX_FALL, f.vy + FEATHER_GRAVITY * dt)
            f.x += f.vx * dt
            f.y += f.vy * dt
        self.feathers = [f for f in self.feathers if f.age < f.life and f.y < self.ground_top]

    def bird_frame(self) -> list[str]:
        """Pick the sprite: wing flaps while alive, a spin while crashing, upside down once landed."""
        if self.state != "dead":
            return BIRD_FRAMES[int(self.t * 8) % 2]
        if self.landed_at is not None:
            return BIRD_CRASHED
        return BIRD_SPIN[int((self.t - self.died_at) * SPIN_RATE) % 4]

    def bird_pixels(self) -> list[tuple[int, int, str]]:
        """Return (x, y, color) for every opaque pixel of the bird, rotated frames centred on the bird."""
        frame = self.bird_frame()
        left = self.bird_x + (BIRD_W - len(frame[0])) // 2
        top = round(self.y) + (BIRD_H - len(frame)) // 2
        return [
            (left + dx, top + dy, BIRD_PALETTE[ch])
            for dy, line in enumerate(frame)
            for dx, ch in enumerate(line)
            if ch != "."
        ]

    def spawn_feathers(self) -> None:
        """Burst 8 to 12 feathers out of the bird's centre."""
        cx = self.bird_x + BIRD_W / 2
        cy = self.y + BIRD_H / 2
        self.feathers = [
            Feather(
                x=cx,
                y=cy,
                vx=random.uniform(-30.0, 30.0),
                vy=random.uniform(-45.0, -5.0),
                color=random.choice(FEATHER_COLORS),
                life=random.uniform(0.7, 1.2),
            )
            for _ in range(random.randint(8, 12))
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
        self.landed_at = None
        self.settled_at = None
        self.vy = max(self.vy, 0.0)
        self.spawn_feathers()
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
        cols, h, gt = self.px_w, self.height_px, self.ground_top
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
        if self.state == "dead" and self.t - self.died_at < FLASH_TIME:
            return [[FLASH_COLOR] * cols for _ in range(h)]
        for x, y, color in self.bird_pixels():
            if 0 <= x < cols and 0 <= y < h:
                grid[y][x] = color
        for f in self.feathers:
            px, py = int(f.x), int(f.y)
            if 0 <= px < cols and 0 <= py < h:
                fade = max(0.0, (f.age / f.life - 0.6) / 0.4)
                grid[py][px] = lerp_color(hex_rgb(f.color), hex_rgb(grid[py][px]), fade)
        return grid

    def overlay_lines(self) -> list[str]:
        """Return the centred message box text for the current state, if any."""
        if self.state == "ready":
            return ["H A P P Y   B I R D", "", "space / ↑ / w  to flap", "p pause   m sound   q quit"]
        if self.state == "paused":
            return ["PAUSED", "", "press p to resume"]
        if self.state == "dead":
            if self.settled_at is None:
                return []
            lines = ["GAME OVER", "", f"score {self.score}   best {self.best}"]
            if self.new_best:
                lines.append("★ NEW BEST! ★")
            if self.t - self.settled_at >= RESTART_DELAY:
                lines += ["", "press space to play again"]
            return lines
        return []

    def half_block_cells(self, grid: list[list[str]]) -> list[list[tuple[str, str]]]:
        """Turn the pixel grid into cells holding two pixels each, stacked with the ▀ half block."""
        return [
            [
                (f"bg:{top}", " ") if top == bot else (f"fg:{top} bg:{bot}", "▀")
                for top, bot in zip(grid[2 * r], grid[2 * r + 1])
            ]
            for r in range(len(grid) // 2)
        ]

    def wide_cells(self, grid: list[list[str]], cols: int) -> list[list[tuple[str, str]]]:
        """Turn the pixel grid into cells where each pixel is two coloured spaces, padding odd widths."""
        cells = []
        for pixel_row in grid:
            row = [(f"bg:{c}", " ") for c in pixel_row for _ in range(2)]
            row += [row[-1]] * (cols - len(row))
            cells.append(row)
        return cells

    def render(self, cols: int, rows: int) -> list[tuple[str, str]]:
        """Render the whole screen as prompt_toolkit formatted text fragments."""
        self.resize(cols, rows)
        if self.too_small():
            min_cols, min_rows = self.min_size()
            return [("", f"Happy Bird needs at least {min_cols}x{min_rows}, this terminal is {cols}x{rows}.")]
        grid = self.paint()
        cells = self.wide_cells(grid, cols) if self.wide else self.half_block_cells(grid)
        if self.state == "playing":
            put_text(cells, 1, f" {self.score} ", OVERLAY_STYLE)
        if self.state == "dead" and self.t - self.died_at >= FLASH_TIME:
            for x, y, color in self.bird_pixels():
                row, col = (y, 2 * x) if self.wide else (y // 2, x)
                if color == BIRD_PALETTE["K"] and 0 <= row < len(cells) and 0 <= col < cols:
                    cells[row][col] = (EYE_STYLE, "×")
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
    if prev_state == "dead" and game.state == "ready":
        audio.stop("gameover")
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


def terminal_tab_script(tty: str, body: str) -> str:
    """Wrap AppleScript so body runs with w and t bound to the Terminal.app window and tab on tty."""
    return f"""
tell application "Terminal"
    repeat with w in windows
        repeat with t in tabs of w
            if tty of t is "{tty}" then
{body}
            end if
        end repeat
    end repeat
end tell
"""


def run_osascript(script: str) -> str | None:
    """Run AppleScript and return its output, or None if it fails, times out or is not allowed."""
    try:
        result = subprocess.run(
            ["osascript", "-e", script], capture_output=True, text=True, timeout=OSASCRIPT_TIMEOUT
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def own_tty() -> str | None:
    """Return the tty device the game draws on, or None when stdout is not a terminal."""
    try:
        return os.ttyname(sys.stdout.fileno())
    except OSError:
        return None


def shrink_terminal_font(tty: str) -> tuple[int, int, int] | None:
    """Halve the font of the game's own Terminal.app tab while keeping its window size, for more pixels.

    Terminal.app keeps the column and row count when the font changes and resizes the window,
    sometimes after a delay, so the window's bounds are put back once that resize has happened and
    checked until they hold. Only this tab changes; saved profiles are untouched. Returns the
    original (font size, columns, rows) to restore later, or None if nothing changed.
    """
    body = f"""
                set b to bounds of w
                set s to font size of t
                set c to number of columns of t
                set r to number of rows of t
                set n to s div 2
                if n < {MIN_TERMINAL_FONT} then set n to {MIN_TERMINAL_FONT}
                if n is not less than s then return ""
                set font size of t to n
                repeat 20 times
                    delay 0.05
                    set bounds of w to b
                    delay 0.05
                    if (bounds of w) is b then exit repeat
                end repeat
                return (s as text) & "," & (c as text) & "," & (r as text)
"""
    out = run_osascript(terminal_tab_script(tty, body))
    try:
        size, cols, rows = (int(v) for v in (out or "").split(","))
    except ValueError:
        return None
    return size, cols, rows


def restore_terminal_font(tty: str, original: tuple[int, int, int]) -> None:
    """Put the tab back to its original font size and column and row count, so the window is as before.

    Restoring the cell count rather than the window bounds is immune to Terminal.app resizing the
    window late after a font change; the result is checked and retried until it holds.
    """
    size, cols, rows = original
    body = f"""
                set font size of t to {size}
                repeat 20 times
                    delay 0.05
                    set number of columns of t to {cols}
                    set number of rows of t to {rows}
                    delay 0.05
                    if (number of columns of t) is {cols} and (number of rows of t) is {rows} then exit repeat
                end repeat
                return "ok"
"""
    run_osascript(terminal_tab_script(tty, body))


async def main_async() -> None:
    """Start the game loop alongside the application and stop it when the app exits."""
    game = Game(wide=os.environ.get("TERM_PROGRAM") == APPLE_TERMINAL)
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
    """Entry point: run Happy Bird until the player quits, with smaller font in Apple Terminal while playing."""
    tty = own_tty() if os.environ.get("TERM_PROGRAM") == APPLE_TERMINAL else None
    original = shrink_terminal_font(tty) if tty else None
    try:
        asyncio.run(main_async())
    finally:
        if tty and original:
            restore_terminal_font(tty, original)


if __name__ == "__main__":
    main()
