"""Plan a page image from the caller's encoded bytes."""

import io
import warnings
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field

from PIL import Image

from pdfacts.backends.protocols import PageImage
from pdfacts.core.errors import OverlayFailedError
from pdfacts.core.geometry import Rect


@dataclass(frozen=True, slots=True)
class PlaceImage:
    """Stretch an image over a rectangle above page content, below annotations.

    - `page_index`: Page from zero.
    - `rect`: A positive area in user space inside the visible box.
    - `image`: PNG or JPEG bytes, at most 32 MiB and 40,000,000 pixels.
    """

    page_index: int
    rect: Rect
    image: bytes = field(repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.page_index, int) or isinstance(self.page_index, bool):
            raise TypeError("page_index must be an int")
        if not isinstance(self.rect, Rect):
            raise TypeError("rect must be a Rect")
        if not self.rect.width or not self.rect.height:
            raise ValueError("the image needs a positive width and height")
        if not isinstance(self.image, bytes):
            raise TypeError("image must be bytes")


def prepare(data: bytes, name: str, deadline: Callable[[], None]) -> PageImage:
    if len(data) > 32 * 1024 * 1024:
        raise OverlayFailedError(detail="image exceeds 32 MiB")
    deadline()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=("JPEG", "PNG")) as source:
                w, h = source.size
                if w * h > 40_000_000:
                    raise OverlayFailedError(detail="image exceeds 40,000,000 pixels")
                jpeg = source.format == "JPEG"
                if jpeg:
                    if (
                        source.mode not in ("L", "RGB")
                        or getattr(source, "bits", None) != 8
                        or source.info.get("adobe_transform") == 2
                    ):
                        raise OverlayFailedError(detail="expected an 8-bit grey or RGB JPEG")
                # Pillow converts 16-bit RGB to 8 bits on load. Check IHDR first.
                elif data[24] == 16:
                    raise OverlayFailedError(detail="16-bit PNG")
                deadline()
                source.load()
                deadline()
                grey = source.mode in ("1", "L", "LA")
                if jpeg:
                    return PageImage(name, w, h, grey, True, data, None)
                alpha = None
                if "A" in source.getbands() or "transparency" in source.info:
                    mask = source.convert("RGBA").getchannel("A")
                    if not mask.getbbox():
                        raise OverlayFailedError(detail="fully transparent image")
                    alpha = zlib.compress(mask.tobytes())
                pixels = zlib.compress(source.convert("L" if grey else "RGB").tobytes())
                deadline()
                return PageImage(name, w, h, grey, False, pixels, alpha)
    except (
        OSError,
        ValueError,
        SyntaxError,
        IndexError,
        Image.DecompressionBombWarning,
        Image.DecompressionBombError,
    ) as error:
        raise OverlayFailedError(detail="cannot decode PNG or JPEG") from error
