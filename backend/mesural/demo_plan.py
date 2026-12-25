"""A wholly fictional, schematic demonstration layout. Never used to seed production."""
from io import BytesIO

from PIL import Image, ImageDraw

from .models import Room
from .plan import save_plan

DEMO_WIDTH, DEMO_HEIGHT = 1200, 800
DEMO_ASPECT = DEMO_HEIGHT / DEMO_WIDTH

# Artificial rectangular example, deliberately unrelated to any real residence.
ROOMS = [
    ("sala", "Sala d'estar", (0.05, 0.06, 0.31, 0.47)),
    ("menjador", "Menjador", (0.05, 0.52, 0.31, 0.94)),
    ("cuina", "Cuina", (0.35, 0.52, 0.59, 0.94)),
    ("dormitori-central", "Dormitori central", (0.35, 0.06, 0.59, 0.36)),
    ("dormitori-principal", "Dormitori principal", (0.63, 0.06, 0.95, 0.36)),
    ("passadis", "Passadís", (0.35, 0.40, 0.95, 0.48)),
    ("bany-1", "Bany 1", (0.63, 0.52, 0.77, 0.72)),
    ("bany-2", "Bany 2", (0.81, 0.52, 0.95, 0.72)),
    ("annex", "Annex", (0.63, 0.76, 0.77, 0.94)),
    ("acces", "Accés", (0.81, 0.76, 0.95, 0.94)),
]


def polygon(rect):
    x1, y1, x2, y2 = rect
    return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]


def demo_image() -> bytes:
    img = Image.new("RGB", (DEMO_WIDTH, DEMO_HEIGHT), "#ebeef0")
    draw = ImageDraw.Draw(img)
    for _, _, (x1, y1, x2, y2) in ROOMS:
        rect = tuple(round(v * d) for v, d in zip((x1, y1, x2, y2), (DEMO_WIDTH, DEMO_HEIGHT) * 2))
        draw.rectangle(rect, fill="#ffffff", outline="#334155", width=5)
    buf = BytesIO()
    img.save(buf, format="WEBP", lossless=True)
    return buf.getvalue()


def seed_demo_plan(s):
    save_plan(s, demo_image(), preserve_layout=True)
    for rid, name, rect in ROOMS:
        s.add(Room(id=rid, name=name, polygon=polygon(rect)))
