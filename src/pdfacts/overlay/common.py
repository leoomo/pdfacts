"""Validation and PDF numbers for page placements."""

from pdfacts.core.geometry import DeviceColour, Rect


def check_placement(page_index: int, colour: DeviceColour) -> None:
    if not isinstance(page_index, int) or isinstance(page_index, bool):
        raise TypeError("page_index must be an int")
    if not isinstance(colour, DeviceColour):
        raise TypeError("colour must be a DeviceColour")
    if not colour.components:
        raise ValueError("an overlay cannot be transparent")


def inside(box: Rect, area: Rect) -> bool:
    return area.x0 <= box.x0 and area.y0 <= box.y0 and area.x1 >= box.x1 and area.y1 >= box.y1


def numbers(*values: float) -> bytes:
    return b" ".join(f"{n:.9f}".rstrip("0").rstrip(".").encode() for n in values)
