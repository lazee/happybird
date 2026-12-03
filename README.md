# Happy Bird

Flap through the pipes, right in your terminal. Colored half-block pixel graphics, a difficulty that ramps up as you score, parallax clouds, chiptune sound effects and music, and a saved high score.

## Requirements

- [uv](https://docs.astral.sh/uv/getting-started/installation/). It also fetches a suitable Python (3.12+) if you don't have one:
  ```sh
  curl -LsSf https://astral.sh/uv/install.sh | sh                                   # macOS / Linux
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"  # Windows
  ```
- A terminal with truecolor support, at least 40×16 characters: iTerm2, Ghostty, WezTerm, kitty, Windows Terminal, GNOME Terminal and most modern Linux terminals. macOS Terminal.app shows wrong colors.
- For sound on Linux, the PortAudio library: `sudo apt install libportaudio2` (Debian/Ubuntu) or `sudo dnf install portaudio` (Fedora). Without it the game still runs, just silently. macOS and Windows need nothing extra.

## Install and play

The repository is private, so you need read access to it and Git credentials for GitHub (for example via `gh auth login`).

**Play without installing:**

```sh
uvx --from git+https://github.com/lazee/happybird happybird
```

**Install as a command:**

```sh
uv tool install git+https://github.com/lazee/happybird
happybird
```

Update with `uv tool upgrade happybird`, remove with `uv tool uninstall happybird`.

**From a clone:**

```sh
git clone https://github.com/lazee/happybird
cd happybird
uv sync
uv run happybird
```

## Controls

| Key           | Action                         |
| ------------- | ------------------------------ |
| space / ↑ / w | flap, start, play again        |
| p             | pause / resume                 |
| m             | sound on / off                 |
| q / Ctrl-C    | quit                           |

The high score is saved in `~/.local/share/happybird/highscore.json` (or under `$XDG_DATA_HOME` if set).

## Tweaking

The whole game is in `happybird.py`. Physics, difficulty and colors are constants at the top of the file: `GRAVITY`, `FLAP_VELOCITY`, `BASE_GAP`, `MIN_GAP`, `PIPE_SPACING`, `BASE_SPEED`, `MASTER_VOLUME` and so on. All sounds are synthesized in `make_sounds()`, so there are no audio files.
