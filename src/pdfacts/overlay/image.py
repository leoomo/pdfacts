"""Plan a page image from the caller's encoded bytes."""

import io
import warnings
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field

from pdfacts.backends.protocols import PageImage
from pdfacts.core.errors import OverlayFailedError
from pdfacts.core.geometry import Rect
from pdfacts.overlay.png import check_png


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
    from PIL import Image, ImageFile

    if ImageFile.LOAD_TRUNCATED_IMAGES:
        raise OverlayFailedError(detail="Pillow LOAD_TRUNCATED_IMAGES must be disabled")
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
                else:
                    if (
                        source.get_format_mimetype() == "image/apng"
                        or getattr(source, "n_frames", 1) > 1
                    ):
                        raise OverlayFailedError(detail="APNG is not supported")
                    grey_key = check_png(data, source.size, deadline)
                deadline()
                source.load()
                deadline()
                grey = source.mode in ("1", "L", "LA")
                if jpeg:
                    return PageImage(name, w, h, grey, True, data, None)
                alpha = None
                mask = None
                if grey_key is not None:
                    # For packed greys the tRNS key still has the original
                    # precision but the L samples already span 0 through 255.
                    samples = source.convert("L")
                    mask = samples.point([0 if v == grey_key else 255 for v in range(256)])
                elif "A" in source.getbands() or "transparency" in source.info:
                    rgba = source.convert("RGBA")
                    mask = rgba.getchannel("A")
                    samples = rgba.convert("L" if grey else "RGB")
                else:
                    samples = source.convert("L" if grey else "RGB")
                if mask is not None:
                    if not mask.getbbox():
                        raise OverlayFailedError(detail="fully transparent image")
                    alpha = zlib.compress(mask.tobytes())
                pixels = zlib.compress(samples.tobytes())
                deadline()
                return PageImage(name, w, h, grey, False, pixels, alpha)
    except (
        OSError,
        zlib.error,
        ValueError,
        SyntaxError,
        IndexError,
        Image.DecompressionBombWarning,
        Image.DecompressionBombError,
    ) as error:
        raise OverlayFailedError(detail="cannot decode PNG or JPEG") from error
