import pytest
from textual.color import Color

from kd.app import KdApp
from kd.kube import ContextReport, Inventory, NamespaceEntry
from kd.theme import SKINS, THEME_NAMES, palette_of


class QuietClient:
    def contexts(self):
        return ["ctx"]

    def inventory(self, contexts):
        return Inventory(namespaces=(NamespaceEntry("api", ("ctx",)),), errors={})

    def report(self, context, namespace):
        return ContextReport(context=context)


MIN_CONTRAST = 3.0
MIN_MUTED_CONTRAST = 2.2
STATE_TONES = ("text", "alive", "warning", "dead", "pending", "terminating")


def luminance(color):
    def channel(value):
        value /= 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(part) for part in (color.r, color.g, color.b))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(first, second):
    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def test_every_theme_defines_a_full_palette():
    for name, skin in SKINS.items():
        palette = skin.palette
        assert palette is palette_of(name)
        assert all(
            getattr(palette, field).startswith("#") for field in palette.__dataclass_fields__
        ), name


@pytest.mark.asyncio
@pytest.mark.parametrize("theme", THEME_NAMES)
async def test_header_and_status_text_stay_readable_in_every_theme(theme):
    app = KdApp(client=QuietClient())
    async with app.run_test(size=(120, 30)) as pilot:
        app.use_theme(theme)
        await pilot.pause()

        for widget_id in ("#brand", "#status", "#theme-label"):
            widget = app.screen.query_one(widget_id)
            ratio = contrast(widget.styles.background, widget.styles.color)
            assert ratio >= MIN_CONTRAST, f"{theme} {widget_id} contrast is only {ratio:.1f}:1"


@pytest.mark.parametrize("theme", THEME_NAMES)
def test_pod_state_colours_stand_out_from_every_block_background(theme):
    """Blocks sit on $surface at rest and on $panel while focused; both must stay readable."""
    skin = SKINS[theme]
    palette = palette_of(theme)
    for layer in ("surface", "panel"):
        background = Color.parse(getattr(skin.theme, layer))
        for tone in STATE_TONES:
            ratio = contrast(background, Color.parse(getattr(palette, tone)))
            assert ratio >= MIN_CONTRAST, f"{theme} {tone} on {layer} is only {ratio:.1f}:1"

        muted = contrast(background, Color.parse(palette.muted))
        assert muted >= MIN_MUTED_CONTRAST, f"{theme} muted on {layer} is only {muted:.1f}:1"


FOCUS_TINT = 0.22
MIN_ACCENT_CONTRAST = 2.5


@pytest.mark.parametrize("theme", THEME_NAMES)
def test_the_selected_block_is_visibly_filled_not_just_outlined(theme):
    """Arrow keys move a selection, so the selected block must read as filled at a glance."""
    skin = SKINS[theme]
    resting = Color.parse(skin.theme.surface)
    selected = resting.blend(Color.parse(skin.theme.primary), FOCUS_TINT)

    assert contrast(resting, selected) >= 1.25, (
        f"{theme} selection is only {contrast(resting, selected):.2f}:1 against a resting block"
    )

    palette = palette_of(theme)
    body = contrast(selected, Color.parse(palette.text))
    assert body >= MIN_CONTRAST, f"{theme} body text on a selected block is only {body:.1f}:1"

    for tone in STATE_TONES:
        ratio = contrast(selected, Color.parse(getattr(palette, tone)))
        assert ratio >= MIN_ACCENT_CONTRAST, (
            f"{theme} {tone} on a selected block is only {ratio:.1f}:1"
        )
