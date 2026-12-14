"""
Text colour for record-coloured badges (status columns). NetBox's ``fgcolor`` picks black or white by a brightness
threshold, which leaves some mid-tone colours (e.g. #10b981) with white text at about 2.5:1. ``nbp_fgcolor`` picks
whichever of black and white has the higher WCAG 2 contrast ratio against the background.
"""

import re

from django import template

register = template.Library()


def _luminance(hex_colour):
    channels = []
    for i in (0, 2, 4):
        c = int(hex_colour[i : i + 2], 16) / 255
        channels.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    r, g, b = channels
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_text(value):
    """'#000000' or '#ffffff', whichever contrasts more with the RRGGBB background; '' for an invalid colour."""
    value = (value or "").lower().strip("#")
    if not re.fullmatch(r"[0-9a-f]{6}", value):
        return ""
    lum = _luminance(value)
    on_black = (lum + 0.05) / 0.05
    on_white = 1.05 / (lum + 0.05)
    return "#000000" if on_black >= on_white else "#ffffff"


register.filter("nbp_fgcolor", contrast_text)
