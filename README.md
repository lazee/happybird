# Happy Bird

Flap through the pipes, right in your terminal.

<img width="1015" height="922" alt="image" src="https://github.com/user-attachments/assets/3e3e1ec6-beeb-4d69-8148-383927330cf4" />

## Install

```sh
curl -LsSf https://raw.githubusercontent.com/lazee/happybird/main/install.sh | sh
```

Asks before installing [uv](https://github.com/astral-sh/uv) if it's missing. Run again to upgrade.

With uv already installed:

```sh
uv tool install git+https://github.com/lazee/happybird
```

## Requirements

- A truecolor terminal, at least 40×16
- Linux sound: `libportaudio2` (apt) or `portaudio` (dnf/pacman)
