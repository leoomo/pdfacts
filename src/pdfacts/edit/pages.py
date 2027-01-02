"""Page edits with an independent check of the reopened file."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import Decimal

from pdfacts.backends.protocols import PageSettings
from pdfacts.core.document import BOX_TOLERANCE, Document, _open
from pdfacts.core.errors import LimitError, PageEditFailedError, PasswordRequiredError, PdfactsError
from pdfacts.core.geometry import Rect
from pdfacts.core.limits import Limits
from pdfacts.core.refs import _is_int
from pdfacts.core.values import Unknown


@dataclass(frozen=True, slots=True)
class RotatePage:
    """Turn a page clockwise on display, relative to its effective rotation.

    - `page_index`: Zero-based input page.
    - `quarter_turns`: One, two or three turns of 90 degrees, negative for
      counterclockwise turns. Repeated turns add up.
    """

    page_index: int
    quarter_turns: int

    def __post_init__(self) -> None:
        if not _is_int(self.page_index) or not _is_int(self.quarter_turns):
            raise TypeError("page_index and quarter_turns must be integers")
        if self.quarter_turns not in (-3, -2, -1, 1, 2, 3):
            raise ValueError("expected one to three quarter turns in either direction")


@dataclass(frozen=True, slots=True)
class CropPage:
    """Set the crop box without deleting content.

    - `page_index`: Zero-based input page.
    - `box`: Positive-area rectangle inside the media box in default user
      space, before rotation.
    """

    page_index: int
    box: Rect

    def __post_init__(self) -> None:
        if not _is_int(self.page_index) or not isinstance(self.box, Rect):
            raise TypeError("expected an integer page_index and a Rect")
        if not self.box.width or not self.box.height:
            raise ValueError("the crop needs positive width and height")


def _settings(doc: Document) -> list[PageSettings]:
    with doc._access() as access:
        access.check_page_tree()
    result = []
    for i, page in enumerate(doc.pages):
        if isinstance(page.ref.object_number, Unknown):
            raise PageEditFailedError(
                detail=f"cannot establish page {i}: {page.ref.object_number.detail}"
            )
        with doc._access() as access:
            state = access.page_settings(i)
            if state.local_crop:
                crop = access.pdfium_crop(i)
                if (
                    crop is None
                    or state.crop is None
                    or any(
                        abs(a - float(b)) > BOX_TOLERANCE
                        for a, b in zip(crop, state.crop, strict=True)
                    )
                ):
                    raise PageEditFailedError(detail=f"cannot confirm /CropBox on page {i}")
        result.append(state)
    return result


def _geometry(
    data: bytes,
    password: str | None,
    limits: Limits,
    deadline: Callable[[], None],
    operations: tuple[RotatePage | CropPage, ...],
) -> tuple[bytes, int]:
    with _open(data, password, limits, deadline) as source:
        count = source.page_count
        with source._access() as access:
            if access.security_handler_revision() is not None:
                raise PageEditFailedError(detail="the input is encrypted")
        expected = _settings(source)
        turns = set()
        crops = {}
        for op in operations:
            deadline()
            i = op.page_index
            if not 0 <= i < count:
                raise PageEditFailedError(detail="page index out of range")
            page = expected[i]
            if isinstance(op, RotatePage):
                turns.add(i)
                expected[i] = replace(
                    page,
                    rotation=(page.rotation + 90 * op.quarter_turns) % 360,
                    local_rotation=True,
                )
            else:
                if i in crops:
                    raise PageEditFailedError(detail=f"conflicting crops on page {i}")
                box = op.box
                # Compare the exact decimals sent to the writer. PDFium's
                # coordinate tolerance applies only between engines.
                crop = tuple(Decimal(str(v)) for v in (box.x0, box.y0, box.x1, box.y1))
                x0, y0, x1, y1 = page.media
                if not (
                    min(x0, x1) <= crop[0] < crop[2] <= max(x0, x1)
                    and min(y0, y1) <= crop[1] < crop[3] <= max(y0, y1)
                ):
                    raise PageEditFailedError(detail=f"crop outside /MediaBox on page {i}")
                crops[i] = crop
                expected[i] = replace(page, crop=crops[i], local_crop=True)
        with source._access() as access:
            proof = access.page_digest()
            written = access.write_geometry({i: expected[i].rotation for i in turns}, crops.copy())
    deadline()
    with _open(written, None, limits, deadline) as result:
        # Equality includes the exact media and crop numbers for every page,
        # so the containment proved above must still hold after serialization.
        if result.page_count != count or _settings(result) != expected:
            raise PageEditFailedError(detail="written pages differ from expected geometry")
        with result._access() as access:
            if access.page_digest() != proof:
                raise PageEditFailedError(detail="page content, resources or annotations changed")
    return written, count


def geometry_edit(
    data: bytes,
    password: str | None,
    limits: Limits,
    deadline: Callable[[], None],
    operations: tuple[RotatePage | CropPage, ...],
) -> tuple[bytes, int]:
    try:
        return _geometry(data, password, limits, deadline, operations)
    except (PageEditFailedError, LimitError):
        raise
    except PasswordRequiredError as error:
        raise PageEditFailedError(detail="the input is encrypted") from error
    except PdfactsError as error:
        raise PageEditFailedError(detail=str(error)) from error
