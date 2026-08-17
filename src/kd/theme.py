from textual.theme import Theme

KUBE_BLUE = "#326CE5"
KUBE_BLUE_LIGHT = "#5B8DEF"

ALIVE = "#3FB950"
WARNING = "#D29922"
DEAD = "#F85149"
PENDING = "#58A6FF"
TERMINATING = "#A371F7"
TEXT = "#E6EDF7"
MUTED = "#7D8CA3"

KUBERNETES_THEME = Theme(
    name="kubernetes",
    primary=KUBE_BLUE,
    secondary=KUBE_BLUE_LIGHT,
    accent=KUBE_BLUE_LIGHT,
    foreground=TEXT,
    background="#0B1220",
    surface="#0F1A2E",
    panel="#16243F",
    success=ALIVE,
    warning=WARNING,
    error=DEAD,
    dark=True,
)
