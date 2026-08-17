from __future__ import annotations

from dataclasses import dataclass

from textual.theme import Theme


@dataclass(frozen=True)
class Palette:
    """Content colours that Rich markup needs, kept in step with the Textual theme."""

    text: str
    muted: str
    alive: str
    warning: str
    dead: str
    pending: str
    terminating: str
    accent: str


@dataclass(frozen=True)
class Skin:
    theme: Theme
    palette: Palette


def _skin(
    name: str,
    *,
    primary: str,
    accent: str,
    background: str,
    surface: str,
    panel: str,
    text: str,
    muted: str,
    alive: str,
    warning: str,
    dead: str,
    pending: str,
    terminating: str,
    dark: bool = True,
) -> Skin:
    return Skin(
        theme=Theme(
            name=name,
            primary=primary,
            secondary=accent,
            accent=accent,
            foreground=text,
            background=background,
            surface=surface,
            panel=panel,
            success=alive,
            warning=warning,
            error=dead,
            dark=dark,
        ),
        palette=Palette(
            text=text,
            muted=muted,
            alive=alive,
            warning=warning,
            dead=dead,
            pending=pending,
            terminating=terminating,
            accent=accent,
        ),
    )


SKINS: dict[str, Skin] = {
    "plain": _skin(
        "plain",
        primary="#C0C0C0",
        accent="#FFFFFF",
        background="#000000",
        surface="#000000",
        panel="#1C1C1C",
        text="#E4E4E4",
        muted="#8A8A8A",
        alive="#E4E4E4",
        warning="#FFFFFF",
        dead="#D75F5F",
        pending="#C0C0C0",
        terminating="#8A8A8A",
    ),
    "kubernetes": _skin(
        "kubernetes",
        primary="#326CE5",
        accent="#5B8DEF",
        background="#0B1220",
        surface="#0F1A2E",
        panel="#16243F",
        text="#E6EDF7",
        muted="#7D8CA3",
        alive="#3FB950",
        warning="#D29922",
        dead="#F85149",
        pending="#58A6FF",
        terminating="#A371F7",
    ),
    "cyberpunk": _skin(
        "cyberpunk",
        primary="#FF2E97",
        accent="#00F0FF",
        background="#0A0714",
        surface="#130A28",
        panel="#1F1042",
        text="#EAE2FF",
        muted="#8A7BB8",
        alive="#00FFA3",
        warning="#FFD400",
        dead="#FF3355",
        pending="#00F0FF",
        terminating="#C77DFF",
    ),
    "matrix": _skin(
        "matrix",
        primary="#00FF41",
        accent="#7CFFB2",
        background="#000000",
        surface="#04170A",
        panel="#072B10",
        text="#B9FFC6",
        muted="#4E8E5C",
        alive="#00FF41",
        warning="#C8FF00",
        dead="#FF5F56",
        pending="#7CFFB2",
        terminating="#00C853",
    ),
    "dracula": _skin(
        "dracula",
        primary="#BD93F9",
        accent="#8BE9FD",
        background="#282A36",
        surface="#2E3140",
        panel="#383A59",
        text="#F8F8F2",
        muted="#8A8FA8",
        alive="#50FA7B",
        warning="#F1FA8C",
        dead="#FF5555",
        pending="#8BE9FD",
        terminating="#FFB86C",
    ),
    "nord": _skin(
        "nord",
        primary="#88C0D0",
        accent="#8FBCBB",
        background="#2E3440",
        surface="#343B49",
        panel="#3B4252",
        text="#ECEFF4",
        muted="#8894A6",
        alive="#A3BE8C",
        warning="#EBCB8B",
        dead="#D97A85",
        pending="#81A1C1",
        terminating="#B48EAD",
    ),
    "gruvbox": _skin(
        "gruvbox",
        primary="#FE8019",
        accent="#8EC07C",
        background="#1D2021",
        surface="#282828",
        panel="#3C3836",
        text="#EBDBB2",
        muted="#A89984",
        alive="#B8BB26",
        warning="#FABD2F",
        dead="#FB4934",
        pending="#83A598",
        terminating="#D3869B",
    ),
    "tokyo-night": _skin(
        "tokyo-night",
        primary="#7AA2F7",
        accent="#7DCFFF",
        background="#1A1B26",
        surface="#1F2335",
        panel="#292E42",
        text="#C0CAF5",
        muted="#7C85A8",
        alive="#9ECE6A",
        warning="#E0AF68",
        dead="#F7768E",
        pending="#7DCFFF",
        terminating="#BB9AF7",
    ),
    "monokai": _skin(
        "monokai",
        primary="#66D9EF",
        accent="#A6E22E",
        background="#1E1F1C",
        surface="#272822",
        panel="#3E3D32",
        text="#F8F8F2",
        muted="#A6A28C",
        alive="#A6E22E",
        warning="#E6DB74",
        dead="#FF6188",
        pending="#66D9EF",
        terminating="#AE81FF",
    ),
    "ember": _skin(
        "ember",
        primary="#FF7043",
        accent="#FFAB91",
        background="#17100E",
        surface="#211714",
        panel="#33211C",
        text="#FFE9E0",
        muted="#B08C80",
        alive="#7FC98F",
        warning="#FFB300",
        dead="#FF5252",
        pending="#FFAB91",
        terminating="#CE93D8",
    ),
    "deep-sea": _skin(
        "deep-sea",
        primary="#26C6DA",
        accent="#4FC3F7",
        background="#04141A",
        surface="#072229",
        panel="#0C3542",
        text="#DDF6FA",
        muted="#6E97A0",
        alive="#3FD69A",
        warning="#FFC947",
        dead="#FF6B6B",
        pending="#4FC3F7",
        terminating="#9575CD",
    ),
    "paper": _skin(
        "paper",
        primary="#2563EB",
        accent="#1D4ED8",
        background="#F5F7FA",
        surface="#FFFFFF",
        panel="#E6EAF1",
        text="#16202E",
        muted="#5B6B80",
        alive="#15803D",
        warning="#B45309",
        dead="#B91C1C",
        pending="#1D4ED8",
        terminating="#7E22CE",
        dark=False,
    ),
}

DEFAULT_SKIN = "plain"
THEME_NAMES: tuple[str, ...] = tuple(SKINS)


def palette_of(name: str) -> Palette:
    return SKINS.get(name, SKINS[DEFAULT_SKIN]).palette
