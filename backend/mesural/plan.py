"""Private plan image persistence, validation and one-time legacy import."""
from __future__ import annotations

import hashlib
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import Database
from .models import PlanImage, Placement, Room, Setting

MAX_PLAN_BYTES = 5 * 1024 * 1024
MAX_PLAN_PIXELS = 16_000_000


def decode_plan(raw: bytes) -> tuple[bytes, int, int]:
    """Decode a bounded raster; re-encode without EXIF, GPS, or other original metadata."""
    if not raw or len(raw) > MAX_PLAN_BYTES:
        raise ValueError("Pla d'imatge buit o superior a 5 MiB")
    try:
        with Image.open(BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as img:
            if img.width * img.height > MAX_PLAN_PIXELS or min(img.size) < 16:
                raise ValueError("Dimensions d'imatge no vàlides")
            if getattr(img, "n_frames", 1) != 1:
                raise ValueError("No s'admeten imatges animades")
            img = ImageOps.exif_transpose(img)
            # Convert onto a fresh canvas; do not retain metadata or original transparency.
            rgba = img.convert("RGBA")
            clean = Image.new("RGB", rgba.size, "white")
            clean.paste(rgba, mask=rgba.getchannel("A"))
            buf = BytesIO()
            clean.save(buf, format="WEBP", lossless=True, method=4)
            data = buf.getvalue()
            if len(data) > MAX_PLAN_BYTES:
                raise ValueError("Imatge normalitzada superior a 5 MiB")
            return data, clean.width, clean.height
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Imatge no vàlida: només PNG, JPEG o WebP") from exc


def has_geometry(s: Session) -> bool:
    # SQL JSON null and SQL NULL are different in SQLite; check the actual decoded values.
    return (any(p for p in s.scalars(select(Room.polygon)))
            or s.scalar(select(Placement.id).where(Placement.position_x.is_not(None),
                                                   Placement.position_y.is_not(None)).limit(1)) is not None)


def save_plan(s: Session, raw: bytes, *, preserve_layout: bool = False) -> PlanImage:
    data, width, height = decode_plan(raw)
    old = s.get(PlanImage, 1)
    digest = hashlib.sha256(data).hexdigest()
    if old and old.sha256 == digest:
        return old
    if old and has_geometry(s):
        if not preserve_layout:
            raise ValueError("Confirma que el nou plànol conserva la mateixa distribució i enquadrament")
        if old.width * height != old.height * width:
            raise ValueError("La proporció del plànol ha de coincidir amb l'original")
    if not old and has_geometry(s) and not preserve_layout:
        raise ValueError("Confirma que la imatge correspon a la geometria existent")
    row = old or PlanImage(id=1)
    row.data, row.width, row.height, row.sha256 = data, width, height, digest
    s.add(row)
    if not preserve_layout:
        scale = s.get(Setting, "plan_scale")
        if scale:
            s.delete(scale)
    s.flush()
    return row


def import_staged_plan(db: Database) -> bool:
    """Import from a trusted, explicitly staged file beside the production DB, once only.

    Existing rooms, placements, scale, sensor keys and readings are untouched. The file is not
    removed automatically: the operator verifies a backup and removes it separately.
    """
    if db.label != "production":
        return False
    path = Path(db.path).resolve().parent / "floorplan-import.webp"
    with db.Session() as s:
        if s.get(PlanImage, 1) or not path.is_file():
            return False
        with path.open("rb") as f:
            raw = f.read(MAX_PLAN_BYTES + 1)
        save_plan(s, raw, preserve_layout=True)
        s.commit()
        return True
