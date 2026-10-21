"""Where everything sits on the Prefect Booking Slip.

Coordinates are pixels on the straightened templates in ./templates
(front.png is 1600x780, back.png is 1600x820). If the slip is ever reprinted
with a different layout, photograph a blank one flat, run
`python -m backend.ocr.calibrate`, and adjust these boxes.
"""
from pathlib import Path

TEMPLATE_DIR = Path(__file__).parent / "templates"
FRONT_SIZE = (1600, 780)   # (width, height)
BACK_SIZE = (1600, 820)

# (x0, y0, x1, y1). Boxes cover only the space people write in, never the printed labels.
FRONT_FIELDS = {
    "offender_name":  (190, 105, 1105, 185),
    "offender_reg":   (1125, 105, 1250, 185),
    "offender_class": (1385, 95, 1535, 180),
    "prefect_name":   (160, 195, 1105, 275),
    "prefect_reg":    (1125, 195, 1250, 275),
    "prefect_class":  (1385, 185, 1535, 265),
    "location":       (190, 285, 1500, 360),
    "date":           (120, 370, 710, 445),
    "time":           (810, 355, 1490, 445),
    "witness_name":   (305, 455, 1105, 540),
    "witness_reg":    (1125, 455, 1250, 540),
    "witness_class":  (1380, 450, 1535, 530),
}
# Space where the offender signs: below the printed label, down to the signing line.
SIGNATURE_BOX = (40, 622, 720, 712)

BACK_FIELDS = {
    "offence": (285, 0, 1590, 85),
    "details": (80, 300, 1590, 735),
}
# The printed options under "Type (circle):". Boxes are padded so a pen circle around the word lands inside.
TYPE_OPTIONS = {
    "Attire":            (395, 70, 600, 225),
    "Hair":              (600, 70, 765, 225),
    "Electronics Usage": (770, 60, 1285, 225),
    "Others":            (1285, 70, 1500, 230),
}

# Which recogniser each field uses.
SHORT_FIELDS = {  # read character by character with the trained character model
    "offender_reg": "digits", "prefect_reg": "digits", "witness_reg": "digits",
    "offender_class": "class", "prefect_class": "class", "witness_class": "class",
    "date": "date", "time": "time",
}
TEXT_FIELDS = ["offender_name", "prefect_name", "witness_name", "location", "offence", "details"]
