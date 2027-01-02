"""open(), Document and Page: the first thing a caller uses.

open() classifies the input before an engine sees it, starts the runtime and
opens the file with PDFium, then with QPDF. It repairs nothing: a file the
engine cannot load as it is written is damaged (docs/conventions.md, "Damaged
files"). Every call into an engine happens while the engine lock is held.

Page geometry always comes from PDFium. Object numbers and UserUnit come from
QPDF, and only where the two engines agree on the page (docs/conventions.md,
"Object identity"); elsewhere they are unknown, with the reason.
"""

from __future__ import annotations

import math
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from types import TracebackType

from pdfacts.backends.pdfium import PdfiumDocument
from pdfacts.backends.protocols import (
    ActionScript,
    ActiveContent,
    AnnotationAppearance,
    AnnotationIdentity,
    AnnotationView,
    AppearanceDrawing,
    AppearanceStreamRow,
    Box,
    ButtonChange,
    CatalogTargets,
    ColoursUsed,
    ContentText,
    DecryptedOtherwise,
    Drawing,
    EmbeddedFont,
    EncryptionEntries,
    EngineFailure,
    ExactBox,
    FailureKind,
    FieldTree,
    FileStructure,
    FlatPage,
    Flattened,
    FormSelection,
    FormWriter,
    OtherAnnotation,
    PageAdditions,
    PageAnnotations,
    PageEditor,
    PageObject,
    PageProof,
    PageSettings,
    PageText,
    PageWriter,
    Painted,
    PathOperandFinding,
    QuietAnnotation,
    RawBitmap,
    Selection,
    StaticNavigation,
    TextChange,
    TextPaint,
    TextStyle,
    WalkedPath,
)
from pdfacts.backends.qpdf import (
    QpdfDocument,
    StringScan,
    contradictory_font,
    revision_part_follows,
)
from pdfacts.backends.truetype import read_font
from pdfacts.core import runtime
from pdfacts.core.bitmap import Bitmap, PixelFormat, checked_scale
from pdfacts.core.errors import (
    HEADER_SEARCH_BYTES,
    ClosedError,
    DamagedFileError,
    EmptyInputError,
    EngineError,
    FillFailedError,
    FlattenFailedError,
    LimitExceededError,
    LimitUncheckedError,
    NotPdfError,
    OverlayFailedError,
    PageEditFailedError,
    PasswordRequiredError,
)
from pdfacts.core.geometry import Matrix, PageGeometry, Rect
from pdfacts.core.limits import Limits
from pdfacts.core.refs import PageRef
from pdfacts.core.strings import strict_text_string
from pdfacts.core.values import Unknown, UnknownReason

HEADER = b"%PDF-"
END = b"%%EOF"
# White space as ISO 32000 defines it, 7.2.2: NUL, tab, LF, FF, CR, space.
WHITE_SPACE = b"\x00\t\n\x0c\r "
# Two boxes are equal when every coordinate differs by at most this much:
# PDFium holds coordinates as 32-bit numbers, QPDF as decimal text.
BOX_TOLERANCE = 0.001
# The media box PDFium takes for a page without one it can use: US letter.
LETTER: Box = (0.0, 0.0, 612.0, 792.0)
OBJECT_STREAMS = (
    "an object stream cannot be read, names object 0 or an object twice, or holds an object "
    "at another index than the cross-reference gives, so QPDF and PDFium may read different "
    "objects"
)


class _InThisProcess:
    """What holds open engine handles: neither copied nor pickled."""

    def __reduce_ex__(self, protocol):
        # copy.copy(), copy.deepcopy() and pickle all come here.
        raise TypeError(
            f"a {type(self).__name__} can be neither copied nor pickled; "
            "open the bytes where they are needed"
        )


class Page(_InThisProcess):
    """One page of a Document: its geometry and its reference.

    Both were read when the page was first asked for. They are plain data and
    stay usable after the document is closed; the Page is not: afterwards
    every member raises ClosedError.
    """

    def __init__(self, document: Document, geometry: PageGeometry, ref: PageRef) -> None:
        # Document makes pages; a caller asks it for them.
        self._document = document
        self._geometry = geometry
        self._ref = ref

    @property
    def index(self) -> int:
        """The page's place in the document, from 0."""
        self._document._check_open()
        return self._geometry.index

    @property
    def geometry(self) -> PageGeometry:
        """The visible box, the rotation and the transforms to display space."""
        self._document._check_open()
        return self._geometry

    @property
    def ref(self) -> PageRef:
        """The page's index and its object in the file."""
        self._document._check_open()
        return self._ref

    def render(
        self,
        scale: float = 1.0,
        *,
        region: Rect | None = None,
        pixel_format: PixelFormat | str = PixelFormat.GREY,
        widgets: bool = False,
    ) -> Bitmap:
        """The page, or a region of it, as raw bytes.

        `scale` is pixels per user space unit, finite and greater than 0.
        `region` is in user space, like glyph boxes, path coordinates and
        widget rectangles;
        None is the whole visible page. The region is cut to the page; one
        without area on the page raises ValueError, and nothing is rendered for
        it. So does one of which no pixel is left once the engine has rounded
        the page and the cut to whole pixels, so that a region narrower than a
        pixel may give one or raise; and a scale at which the page is more
        pixels than the engine addresses.

        Raises EngineError when page text is confirmed to use an embedded
        TrueType program under a contradictory font subtype, even for a
        region (docs/conventions.md, "Glyphs, words and lines").

        With widgets=True, draw the form fields for display on top of the page.
        A non-boolean widgets argument raises TypeError.

        Each call checks deadline_seconds after acquiring the engine lock,
        even if the page was rendered before. The deadline does not interrupt
        a render in progress. If the deadline has passed or the region at
        this scale exceeds max_render_pixels, the call raises
        LimitExceededError before rendering. The document withholds pages
        refused by max_forms_per_page or max_content_bytes_per_page
        (docs/conventions.md, "Limits"). The caller is responsible for
        other memory limits.
        """
        self._document._check_open()
        if not isinstance(widgets, bool):
            raise TypeError("widgets must be a bool")
        scale = checked_scale(scale)
        pixel_format = PixelFormat(pixel_format)
        width, height = self._geometry.width, self._geometry.height
        shown = self._shown(region)
        # The engine scales the whole page before it cuts the region out.
        if not (math.isfinite(width * scale) and math.isfinite(height * scale)):
            raise ValueError(f"at scale {scale} the page has no finite size in pixels")
        pixels = math.ceil(shown.width * scale) * math.ceil(shown.height * scale)
        allowed = self._document._max_render_pixels
        if allowed is not None and pixels > allowed:
            raise LimitExceededError(limit="max_render_pixels", allowed=allowed, found=pixels)
        crop = (shown.x0, shown.y0, width - shown.x1, height - shown.y1)
        raw = self._document._render(
            self._geometry.index,
            scale=scale,
            crop=crop,
            rgb=pixel_format is PixelFormat.RGB,
            widgets=widgets,
        )
        return Bitmap(
            width=raw.width,
            height=raw.height,
            row_length=raw.row_length,
            channels=raw.channels,
            pixel_format=pixel_format,
            data=raw.data,
            scale=scale,
            display_region=shown,
            display_to_pixel=Matrix(scale, 0, 0, -scale, -shown.x0 * scale, shown.y1 * scale),
        )

    def _shown(self, region: Rect | None) -> Rect:
        """The region in display space, cut to the displayed page."""
        width, height = self._geometry.width, self._geometry.height
        if region is None:
            return Rect(0, 0, width, height)
        if not isinstance(region, Rect):
            raise TypeError(f"region must be a Rect or None, not {type(region).__name__}")
        shown = self._geometry.to_display.apply_rect(region)
        x0, y0 = max(shown.x0, 0.0), max(shown.y0, 0.0)
        x1, y1 = min(shown.x1, width), min(shown.y1, height)
        if x1 <= x0 or y1 <= y0:
            raise ValueError(f"the region {region} has no area on the page")
        return Rect(x0, y0, x1, y1)


class Pages(_InThisProcess):
    """The pages of a Document: len(), an index from 0, iteration.

    No slices and no negative index. A page is read when it is first asked
    for, and the deadline is checked before. Iteration raises where reading a
    page raises, at a damaged page too (DamagedFileError), and stops there;
    the pages after it are read by their index.
    """

    def __init__(self, document: Document) -> None:
        self._document = document

    def __len__(self) -> int:
        return self._document.page_count

    def __getitem__(self, index: int) -> Page:
        return self._document._page(index)

    def __iter__(self) -> Iterator[Page]:
        for index in range(len(self)):
            yield self._document._page(index)


class FeatureAccess:
    """What a feature package reads through, valid only inside Document._access().

    Each method calls the engine through the core's guards, so an engine
    failure becomes EngineError; no backend object is handed out. A QPDF
    method called while every value from QPDF is unknown raises
    AssertionError: the reader must return the Unknown instead. After the
    block, every method raises ClosedError.
    """

    def __init__(
        self,
        qpdf: QpdfDocument,
        pdfium: PdfiumDocument,
        qpdf_unknown: Callable[[], Unknown | None],
        max_items_per_page: int | None,
        check_forms: Callable[[int], None],
        font_conflict: Callable[[int], str | None],
        string_scan: Callable[[PageRef], StringScan],
    ) -> None:
        self._qpdf = qpdf
        self._pdfium = pdfium
        self._qpdf_unknown_fn = qpdf_unknown
        self.max_items_per_page = max_items_per_page
        # Document._check_forms: what PDFium would parse, before it loads a page.
        self._check_forms = check_forms
        self._font_conflict = font_conflict
        self._string_scan = string_scan
        self._closed = False

    @property
    def qpdf_unknown(self) -> Unknown | None:
        """Why every value from QPDF is unknown, computed lazily on first need."""
        return self._qpdf_unknown_fn()

    def _qpdf_ready(self) -> QpdfDocument:
        if self._closed:
            raise ClosedError()
        if self._qpdf is None or self.qpdf_unknown is not None:
            # Raised, not asserted: python -O removes an assert, and the next
            # call would then go to QPDF although every value is unknown.
            raise AssertionError(
                "a QPDF value was asked for while every value from QPDF is unknown"
            )
        return self._qpdf

    def _pdfium_ready(self) -> PdfiumDocument:
        if self._closed:
            raise ClosedError()
        return self._pdfium

    def security_handler_revision(self) -> int | None:
        """/R as PDFium reads it, None where it reads the file as not encrypted."""
        return _pdfium_call(self._pdfium_ready().security_handler_revision)

    def lost_encryption(self) -> bool:
        """Whether QPDF finds an encryption dictionary where it reads no encryption."""
        return _qpdf_call(self._qpdf_ready().lost_encryption)

    def _page_editor(self) -> PageEditor:
        if (why := self.qpdf_unknown) is not None:
            raise PageEditFailedError(detail=why.detail)
        return self._qpdf_ready()

    def pdfium_crop(self, index: int) -> Box | None:
        return _pdfium_call(lambda: self._pdfium_ready().crop_box(index))

    def check_page_tree(self) -> None:
        _qpdf_call(self._page_editor().check_page_tree)

    def page_settings(self, index: int) -> PageSettings:
        return _qpdf_call(lambda: self._page_editor().page_settings(index))

    def page_digest(self, plan: Selection | None = None) -> bytes:
        return _qpdf_call(lambda: self._page_editor().page_digest(plan))

    def catalog_targets(self) -> CatalogTargets:
        return _qpdf_call(self._page_editor().catalog_targets)

    def check_selection_source(
        self, plan: Selection
    ) -> tuple[frozenset[AnnotationIdentity], FormSelection]:
        return _qpdf_call(
            lambda: self._page_editor().check_selection_source(plan, strict_text_string)
        )

    def write_selection(self, plan: Selection) -> bytes:
        return _qpdf_call(lambda: self._page_editor().write_selection(plan))

    def check_selection(
        self,
        removed: tuple[bytes, ...],
        annotations: frozenset[AnnotationIdentity],
        forms: FormSelection,
    ) -> None:
        _qpdf_call(
            lambda: self._page_editor().check_selection(
                removed, annotations, forms, strict_text_string
            )
        )

    def write_geometry(self, rotations: dict[int, int], crops: dict[int, ExactBox]) -> bytes:
        return _qpdf_call(lambda: self._page_editor().write_geometry(rotations, crops))

    def _page_writer(self) -> PageWriter:
        if (why := self.qpdf_unknown) is not None:
            raise OverlayFailedError(detail=why.detail)
        return self._qpdf_ready()

    def image_names(self, pages: set[int]) -> dict[int, set[str]]:
        writer = self._page_writer()
        return _translated(
            lambda: writer.image_names(pages),
            lambda failure: OverlayFailedError(detail=failure.detail),
        )

    def write_pages(self, additions: PageAdditions) -> tuple[bytes, PageProof]:
        writer = self._page_writer()
        return _translated(
            lambda: writer.write_pages(additions),
            lambda failure: OverlayFailedError(detail=failure.detail),
        )

    def verify_pages(self, additions: PageAdditions, proof: PageProof) -> None:
        writer = self._page_writer()
        return _translated(
            lambda: writer.verify_pages(additions, proof),
            lambda failure: OverlayFailedError(detail=failure.detail),
        )

    def write_flattened(self, pages: tuple[FlatPage, ...], mode: str) -> Flattened:
        writer: FormWriter = self._qpdf_ready()
        return _translated(
            lambda: writer.write_flattened(pages, mode),
            lambda failure: FlattenFailedError(detail=failure.detail),
        )

    def verify_flattened(
        self, pages: tuple[tuple[int, int], ...], written: Flattened
    ) -> StaticNavigation | None:
        writer: FormWriter = self._qpdf_ready()
        return _translated(
            lambda: writer.verify_flattened(pages, written),
            lambda failure: FlattenFailedError(detail=failure.detail),
        )

    def subset_tags(self, *, overlay: bool = False) -> frozenset[str]:
        """Subset prefixes already in use in the input."""
        writer: FormWriter = self._qpdf_ready()
        return _translated(
            lambda: writer.subset_tags(overlay=overlay),
            lambda failure: FillFailedError(detail=failure.detail),
        )

    def embedded_font(self, program: bytes, characters: str, tag: str | None) -> EmbeddedFont:
        """One checked program and the glyphs required across the batch."""
        return _translated(
            lambda: read_font(program, characters, tag),
            lambda failure: FillFailedError(detail=failure.detail),
        )

    def text_styles(
        self, fields: tuple[tuple[int, int], ...], overrides: tuple[str | None, ...]
    ) -> tuple[TextStyle, ...]:
        """Resolve field defaults and font resources in a private view."""
        writer: FormWriter = self._qpdf_ready()
        return _translated(
            lambda: writer.text_styles(fields, overrides),
            lambda failure: FillFailedError(detail=failure.detail),
        )

    def radio_signature(self, changes: tuple[ButtonChange, ...]) -> bytes:
        """Check radio group declarations and fingerprint their appearance resources."""
        writer: FormWriter = self._qpdf_ready()
        return _translated(
            lambda: writer.radio_signature(changes),
            lambda failure: FillFailedError(detail=failure.detail),
        )

    def choice_signature(self, changes: tuple[TextChange, ...], *, written: bool) -> bytes:
        """Check choice entries and fingerprint the original option and default bytes."""
        writer: FormWriter = self._qpdf_ready()
        return _translated(
            lambda: writer.choice_signature(changes, written=written),
            lambda failure: FillFailedError(detail=failure.detail),
        )

    def write_fields(self, changes: tuple[ButtonChange | TextChange, ...]) -> bytes:
        """A new file made from the input, without modifying this document."""
        writer: FormWriter = self._qpdf_ready()
        return _translated(
            lambda: writer.write_fields(changes),
            lambda failure: FillFailedError(detail=failure.detail),
        )

    def verify_fields(self, changes: tuple[ButtonChange | TextChange, ...]) -> None:
        """Check the written objects, using the written file's own references."""
        writer: FormWriter = self._qpdf_ready()
        _translated(
            lambda: writer.verify_fields(changes),
            lambda failure: FillFailedError(detail=failure.detail),
        )

    def misread(self) -> bool:
        """Whether QPDF has warned that it mis-read an object."""
        return _qpdf_call(self._qpdf_ready().misread)

    def lost_a_value(self) -> bool:
        """Whether QPDF has warned of an object it mis-read, a name with a stray
        # apart, which it keeps."""
        return _qpdf_call(self._qpdf_ready().lost_a_value)

    def encryption_entries(self) -> EncryptionEntries:
        """The encryption dictionary as QPDF reads it, where it reads one."""
        return _qpdf_call(self._qpdf_ready().encryption_entries)

    def decrypted_otherwise(self) -> tuple[DecryptedOtherwise, ...]:
        """The objects QPDF and PDFium decrypt otherwise, where QPDF reads encryption."""
        return _qpdf_call(self._qpdf_ready().decrypted_otherwise)

    def bookmark_data(self):
        return _qpdf_call(self._qpdf_ready().bookmark_data)

    def bookmark_checks(self, requested):
        return _pdfium_call(lambda: self._pdfium_ready().bookmark_checks(requested))

    def link_data(self, index, positions):
        return _qpdf_call(lambda: self._qpdf_ready().link_data(index, positions))

    def link_checks(self, index, requests):
        pdfium = self._pdfium_ready()
        self._check_forms(index)
        return _pdfium_call(lambda: pdfium.link_checks(index, requests))

    def xmp_packet(self, bound):
        return _qpdf_call(lambda: self._qpdf_ready().xmp_packet(bound))

    def info_entries(self):
        return _qpdf_call(self._qpdf_ready().info_entries)

    def meta_text(self, key):
        return _pdfium_call(lambda: self._pdfium_ready().meta_text(key))

    def label_ranges(self, count):
        return _qpdf_call(lambda: self._qpdf_ready().label_ranges(count))

    def page_label(self, index):
        return _pdfium_call(lambda: self._pdfium_ready().page_label(index))

    def annotation_count(self, index: int) -> int | None:
        """QPDF's number of entries of the page's /Annots; None if no array."""
        return _qpdf_call(lambda: self._qpdf_ready().annotation_count(index))

    def annotations(self, index: int) -> PageAnnotations:
        """QPDF's entries of the page's /Annots and its widgets, as written."""
        return _qpdf_call(lambda: self._qpdf_ready().annotations(index))

    def annotations_other(self, index: int) -> tuple[OtherAnnotation, ...]:
        """QPDF's /Annots entries other than widgets, with their own values."""
        return _qpdf_call(lambda: self._qpdf_ready().annotations_other(index))

    def annotation_quiet(
        self, index: int, position: int, objgen: tuple[int, int] | None, *, page_only: bool
    ) -> QuietAnnotation | str:
        """The values of QuietAnnotation for one entry of /Annots, or why they
        are unreadable."""
        return _qpdf_call(
            lambda: self._qpdf_ready().annotation_quiet(
                index, position, objgen, page_only=page_only
            )
        )

    def field_tree(self) -> FieldTree | None:
        """QPDF's field tree from /AcroForm /Fields; None without /AcroForm."""
        return _qpdf_call(self._qpdf_ready().field_tree)

    def pdfium_annotation_count(self, index: int) -> int:
        """PDFium's number of annotations on the page."""
        pdfium = self._pdfium_ready()
        self._check_forms(index)
        return _pdfium_call(lambda: pdfium.annotation_count(index))

    def annotation_views(self, index: int) -> tuple[AnnotationView | None, ...]:
        """What PDFium reads in each annotation dictionary of the page."""
        pdfium = self._pdfium_ready()
        self._check_forms(index)
        return _pdfium_call(lambda: pdfium.annotation_views(index))

    def page_drawing(self, index: int, cap: int | None, *, images_only: bool = False) -> Drawing:
        """PDFium's paths and images of the page's content, `cap` at most."""
        pdfium = self._pdfium_ready()
        self._check_forms(index)
        return _pdfium_call(lambda: pdfium.page_drawing(index, cap, images_only=images_only))

    def appearance_drawings(
        self, index: int, cap: int | None, *, images_only: bool = False
    ) -> tuple[AppearanceDrawing | None, ...]:
        """PDFium's paths and images of each annotation's normal appearance, `cap` at most."""
        pdfium = self._pdfium_ready()
        self._check_forms(index)
        return _pdfium_call(lambda: pdfium.appearance_drawings(index, cap, images_only=images_only))

    def page_text(self, index: int, cap: int | None) -> PageText:
        """PDFium's characters of the page's content in content order, `cap` at most."""
        pdfium = self._pdfium_ready()
        self._check_forms(index)
        return _pdfium_call(lambda: pdfium.page_text(index, cap))

    def long_text_string(self, ref: PageRef) -> StringScan:
        self._pdfium_ready()
        return self._string_scan(ref)

    def font_conflict(self, index: int) -> str | None:
        """A confirmed conflict on the page just read for V1, if any."""
        self._pdfium_ready()
        self._check_forms(index)
        return self._font_conflict(index)

    def page_content_text(self, index: int, cap: int | None) -> ContentText:
        """The codes the page's content shows, read on QPDF's tokens, `cap` at most."""
        qpdf = self._qpdf_ready()
        self._check_forms(index)
        return _qpdf_call(lambda: qpdf.page_content_text(index, cap))

    def text_uses_pattern(self, index: int, used: ColoursUsed) -> bool | None:
        """Whether the text's content sets a pattern colour, by what QPDF read there."""
        return _qpdf_call(lambda: self._qpdf_ready().text_uses_pattern(index, used))

    def page_text_paints(self, index: int) -> tuple[TextPaint, ...] | None:
        """What PDFium makes of each operator of the page's content that shows text."""
        pdfium = self._pdfium_ready()
        self._check_forms(index)
        return _pdfium_call(lambda: pdfium.page_text_paints(index))

    def appearances(self, index: int) -> tuple[AnnotationAppearance, ...]:
        """QPDF's /Annots entries with the normal appearance each would draw."""
        return _qpdf_call(lambda: self._qpdf_ready().appearances(index))

    def appearance_streams(
        self, index: int, max_bytes: int
    ) -> tuple[AppearanceStreamRow, ...] | str:
        """QPDF's /AP appearance streams under one bound as plain rows, or a str
        saying why the whole call is unreadable."""
        limit = self.max_items_per_page

        def check_items(found: int) -> None:
            if limit is not None and found > limit:
                raise LimitExceededError(limit="max_items_per_page", allowed=limit, found=found)

        return _qpdf_call(
            lambda: self._qpdf_ready().appearance_streams(index, max_bytes, check_items)
        )

    def path_operand_fault(self, index: int) -> tuple[PathOperandFinding, ...]:
        """Findings of the path-operand scan over the page and its selected
        appearances (for paths()), read in its own prepared QPDF view; adds
        no warnings to Document.warnings."""
        return _qpdf_call(lambda: self._qpdf_ready().path_operand_fault(index))

    @contextmanager
    def colour_pairing(self) -> Iterator[None]:
        """One fresh prepared view scope for paths()/images() pattern and
        appearance checks; colour-by-colour reads open their own views."""
        with self._qpdf_ready().colour_pairing():
            yield

    def page_uses_pattern(self, index: int) -> bool | None:
        """Whether QPDF finds a pattern colour set in the page's content."""
        return _qpdf_call(lambda: self._qpdf_ready().page_uses_pattern(index))

    def page_painted(self, index: int, cap: int) -> tuple[Painted, ...] | None:
        """The colours QPDF reads for each path of the page's content."""
        return _qpdf_call(lambda: self._qpdf_ready().page_painted(index, cap))

    def appearance_painted(self, index: int, position: int, cap: int) -> tuple[Painted, ...] | None:
        """The colours QPDF reads for each path of an annotation's appearance."""
        return _qpdf_call(lambda: self._qpdf_ready().appearance_painted(index, position, cap))

    def page_path_walk(self, index: int, cap: int) -> tuple[WalkedPath, ...] | None:
        """QPDF's paths and subpath origins for written_as, None where refused."""
        return _qpdf_call(lambda: self._qpdf_ready().page_path_walk(index, cap))

    @contextmanager
    def written_walk_session(self) -> Iterator[None]:
        """One fresh QPDF view for the `written_as` walks of one reader pass.

        Engine failures of the session itself become EngineError like every
        other QPDF call; ordinary close failures of old walk views stay inside
        the optional walk and are retained there for retry.
        """
        cm = _qpdf_call(lambda: self._qpdf_ready().written_walk_session())
        _qpdf_call(cm.__enter__)
        try:
            yield
        except BaseException:
            tp, val, tb = sys.exc_info()
            _qpdf_call(lambda: cm.__exit__(tp, val, tb))
            raise
        else:
            _qpdf_call(lambda: cm.__exit__(None, None, None))

    def appearance_path_walk(
        self, index: int, position: int, cap: int
    ) -> tuple[WalkedPath, ...] | None:
        """As page_path_walk(), for the normal appearance at `position`."""
        return _qpdf_call(lambda: self._qpdf_ready().appearance_path_walk(index, position, cap))

    def structure(self) -> FileStructure:
        """QPDF's objects by kind, encryption and each page's /Contents."""
        return _qpdf_call(self._qpdf_ready().structure)

    def active_content(self) -> ActiveContent:
        """QPDF's actions and the entries that name them, XFA, embedded files."""
        return _qpdf_call(self._qpdf_ready().active_content)

    def action_scripts(self, max_bytes: int) -> tuple[ActionScript, ...]:
        """QPDF's JavaScript scripts read under max_bytes, as plain rows."""
        return _qpdf_call(lambda: self._qpdf_ready().action_scripts(max_bytes))

    def _close(self) -> None:
        self._closed = True


class Document(_InThisProcess):
    """An open PDF document; open() makes one.

    Closing it releases the engines' handles. Afterwards every member except
    close() and closed raises ClosedError.
    """

    def __init__(self, opened: _Opened) -> None:
        # Use open(); this takes documents the engines have already opened.
        self._pdfium = opened.pdfium
        self._qpdf = opened.qpdf
        self._open_qpdf_unknown = opened.qpdf_unknown
        # Rule A's span check is lazy (#220 round 4): run on first need, cached
        # here so every read order gives the same verdict. When open() already
        # made QPDF's values unknown (or QPDF failed to open), rule A never runs.
        self._rule_a_checked = opened.qpdf_unknown is not None or opened.qpdf is None
        self._rule_a_unknown: Unknown | None = None
        self._page_count = opened.page_count
        self._trailer_size = opened.trailer_size
        self._notes = list(opened.notes)
        # The same notes as a set: one note per page can come to thousands.
        self._noted = set(self._notes)
        self._deadline = opened.deadline
        self._max_render_pixels = opened.max_render_pixels
        self._max_items_per_page = opened.max_items_per_page
        self._max_forms_per_page = opened.max_forms_per_page
        self._max_content_bytes_per_page = opened.max_content_bytes_per_page
        # Pages that passed the pre-load check; each page is checked once.
        self._forms_passed: set[int] = set()
        self._font_conflicts: dict[int, str | None] = {}
        self._read: dict[int, Page] = {}
        # The text reader's last page: the page and the rule set, its glyphs,
        # words and lines, and what the colours of the glyphs are still to be
        # read by, None where they are.
        self._last_text: tuple[object, object, ContentText | None] | None = None
        self._pages = Pages(self)
        self._closed = False
        # Whether a close() ran to its end; one that was interrupted did not.
        self._close_done = False
        # A document dropped without close() is closed under the engine lock
        # by a later call that asks an engine (runtime.close_when_gone). Otherwise
        # pypdfium2 would close it whenever the garbage collector runs, in
        # whichever thread, while another thread may be in PDFium.
        self._registered = runtime.close_when_gone(self, _quiet_close(opened.pdfium, opened.qpdf))

    @property
    def page_count(self) -> int:
        """The number of pages, as PDFium counts them."""
        self._check_open()
        return self._page_count

    @property
    def pages(self) -> Pages:
        """The pages, each read when it is first asked for."""
        self._check_open()
        return self._pages

    @property
    def _qpdf_unknown(self) -> Unknown | None:
        """Why every value from QPDF is unknown, including lazy rule A."""
        return self._qpdf_unknown_lazy()

    def _qpdf_unknown_lazy(self) -> Unknown | None:
        if self._open_qpdf_unknown is not None:
            return self._open_qpdf_unknown
        if not self._rule_a_checked:
            with runtime.engine():
                self._check_open()
                if not self._rule_a_checked:
                    assert self._qpdf is not None
                    detail = _qpdf_call(self._qpdf.tokens_read_otherwise)
                    unknown = (
                        None if detail is None else Unknown(UnknownReason.ENGINES_DISAGREE, detail)
                    )
                    # Publish the cached verdict first and `checked` last; the
                    # warning note is derived from the cached verdict in
                    # warnings() every time, so an interrupt at any line cannot
                    # lose or duplicate it on retry.
                    self._rule_a_unknown = unknown
                    self._rule_a_checked = True
        return self._rule_a_unknown

    @property
    def trailer_size(self) -> int | Unknown:
        """The /Size of the trailer, as QPDF reads it."""
        self._check_open()
        unknown = self._qpdf_unknown
        return self._trailer_size if unknown is None else unknown

    @property
    def warnings(self) -> tuple[str, ...]:
        """Why values from QPDF are unknown, where they are, and what QPDF reported."""
        self._check_open()
        reported: tuple[str, ...] = ()
        with runtime.engine():
            self._check_open()
            unknown = self._qpdf_unknown_lazy()
            if self._qpdf is not None:
                reported = _qpdf_call(self._qpdf.warnings)
        if unknown is not None and self._open_qpdf_unknown is None:
            return (
                (unknown.detail,) + tuple(n for n in self._notes if n != unknown.detail) + reported
            )
        return tuple(self._notes) + reported

    @property
    def closed(self) -> bool:
        """Whether close() was called; it can be asked of a closed document."""
        return self._closed

    def close(self) -> None:
        """Release the document. A further call does nothing but finish this one."""
        if self._close_done:
            return
        with runtime.engine():
            # Closed for every use from here on, whatever happens below.
            self._closed = True
            self._last_text = None
            if self._close_done:
                return
            failures: list[EngineError] = []
            with _collect(failures):
                _pdfium_call(self._pdfium.close)
            if self._qpdf is not None:
                with _collect(failures):
                    _qpdf_call(self._qpdf.close)
            self._close_done = True
            if failures:
                # Still registered: what an engine did not close is tried again
                # once the document is gone.
                for other in failures[1:]:
                    failures[0].add_note(f"also: {other}")
                raise failures[0]
            runtime.closed(self._registered)

    def __enter__(self) -> Document:
        self._check_open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def _check_open(self) -> None:
        if self.closed:
            raise ClosedError()

    @contextmanager
    def _access(self) -> Iterator[FeatureAccess]:
        """What a feature package reads through, while this holds the engine."""
        self._check_open()
        with runtime.engine():
            self._check_open()
            access = FeatureAccess(
                self._qpdf,
                self._pdfium,
                self._qpdf_unknown_lazy,
                self._max_items_per_page,
                self._check_forms,
                self._font_conflict,
                self._string_scan,
            )
            # The wait for the lock may have taken this thread past the deadline.
            self._deadline()
            try:
                yield access
            finally:
                access._close()

    def _page(self, index: int) -> Page:
        self._check_open()
        if isinstance(index, slice):
            raise TypeError("pages do not take slices")
        if not isinstance(index, int) or isinstance(index, bool):
            raise TypeError(f"a page index is an int, not {type(index).__name__}")
        if not 0 <= index < self._page_count:
            # A very long int cannot be written out (sys.set_int_max_str_digits).
            shown = str(index) if index.bit_length() <= 64 else f"of {index.bit_length()} bits"
            raise IndexError(f"page index {shown} is outside the {self._page_count} pages")
        page = self._read.get(index)
        if page is not None:
            return page
        with runtime.engine():
            self._check_open()
            # Another thread may have read it while this one waited.
            page = self._read.get(index)
            if page is None:
                # Here, right before the page is read: the wait for the lock
                # may have taken this thread past the deadline.
                self._deadline()
                self._check_forms(index)
                page = self._read_page(index)
                self._read[index] = page
        return page

    def _read_page(self, index: int) -> Page:
        box = _pdfium_call(lambda: self._pdfium.visible_box(index))
        rotation = _pdfium_call(lambda: self._pdfium.rotation(index))
        visible = _visible_box(index, box)
        unknown = self._qpdf_unknown
        page_object = None
        if unknown is None:
            assert self._qpdf is not None
            try:
                page_object = self._qpdf.page_object(index)
            except EngineFailure as failure:
                unknown = Unknown(UnknownReason.UNREADABLE, failure.detail)
                self._note(f"QPDF cannot give the values of pages: {failure.detail}")
        if page_object is not None:
            theirs = _qpdf_visible_box(index, page_object)
            disagreement = _disagreement(box, rotation, theirs, page_object.rotate)
            if disagreement is not None:
                unknown = Unknown(UnknownReason.ENGINES_DISAGREE, disagreement)
                self._note(f"page {index}: {disagreement}")
        if unknown is not None:
            ref = PageRef(page_index=index, object_number=unknown, generation=unknown)
            user_unit: float | Unknown = unknown
        else:
            assert page_object is not None
            ref = PageRef(
                page_index=index,
                object_number=page_object.object_number,
                generation=page_object.generation,
            )
            user_unit = _user_unit(page_object)
        geometry = PageGeometry(
            index=index, visible_box=visible, rotation=rotation, user_unit=user_unit
        )
        return Page(self, geometry, ref)

    def _note(self, note: str) -> None:
        if note not in self._noted:
            self._noted.add(note)
            self._notes.append(note)

    def _render(
        self,
        index: int,
        *,
        scale: float,
        crop: tuple[float, float, float, float],
        rgb: bool,
        widgets: bool = False,
    ) -> RawBitmap:
        with runtime.engine():
            self._check_open()
            # The wait for the engine lock may have taken this thread past the
            # deadline; checked here, on every rendering, before the engine is
            # called (#254). A rendering that runs is not ended.
            self._deadline()
            self._check_forms(index)
            if detail := self._font_conflict(index):
                raise EngineError(engine="pdfium", detail=detail)
            return _pdfium_call(
                lambda: self._pdfium.render(index, scale=scale, crop=crop, rgb=rgb, widgets=widgets)
            )

    def _string_scan(self, ref: PageRef) -> StringScan:
        """Use the verified page or check a bounded copy of PDFium's selection."""
        index = ref.page_index
        self._deadline()
        original = self._qpdf
        if original is not None and isinstance(ref.object_number, int):
            result = _qpdf_call(lambda: original.long_text_string(index))
            self._deadline()
            if result.complete or result.overlong is not None:
                return result
        try:
            data = self._pdfium.selected_page(index)
        except EngineFailure as failure:
            if failure.kind is FailureKind.FORMAT:
                return StringScan(False)
            error = EngineError(engine="pdfium", detail=failure.detail)
        else:
            error = None
        if error is not None:
            raise error
        self._deadline()
        if data is None:
            return StringScan(False)
        try:
            copy = QpdfDocument.open(data, None)
            try:
                bound = self._max_content_bytes_per_page
                self._deadline()
                result = copy.long_text_string(
                    0,
                    max_forms=self._max_forms_per_page,
                    max_bytes=min(8 * 1024 * 1024, bound) if bound is not None else 8 * 1024 * 1024,
                )
                self._deadline()
                return result
            finally:
                copy.close()
        except EngineFailure as failure:
            if failure.kind is FailureKind.FORMAT:
                return StringScan(False)
            error = EngineError(engine="qpdf", detail=failure.detail)
        raise error

    def _font_conflict(self, index: int) -> str | None:
        """With the engine held and the page's pre-load limits checked.

        The original QPDF view is only a hint, including under rule A. Only
        PDFium's own page and the programs its text objects use can establish
        the conflict. Failure to obtain that evidence changes no answer.
        """
        if index not in self._font_conflicts:
            detail = None
            with suppress(EngineFailure):
                if self._qpdf is not None and self._qpdf.suspect_font(index):
                    evidence = self._pdfium.font_evidence(index)
                    if evidence and contradictory_font(*evidence):
                        detail = (
                            "page text uses an embedded TrueType program "
                            "under a contradictory font subtype"
                        )
            self._font_conflicts[index] = detail
        return self._font_conflicts[index]

    def _check_forms(self, index: int) -> None:
        """Before PDFium loads page `index`: the pre-load limits.

        Checks max_forms_per_page against the count of what PDFium would parse,
        and max_content_bytes_per_page against the decoded content bytes walked
        by QPDF (docs/conventions.md, "Limits"). Called with the engine held.
        open() has refused a document whose QPDF values are all unknown when
        either limit is set.
        """
        forms_limit = self._max_forms_per_page
        bytes_limit = self._max_content_bytes_per_page
        if (forms_limit is None and bytes_limit is None) or index in self._forms_passed:
            return
        if self._qpdf is None or self._qpdf_unknown is not None:
            # Raised, not asserted: python -O removes an assert.
            raise AssertionError("open() lets no document without QPDF's values take this limit")
        # The backend translates exceptions inside a walk. Signal a stop
        # there and raise the public error here, outside the engine call.
        stopped = None

        def check(size: int) -> bool:
            nonlocal stopped
            limit = self._max_items_per_page
            if limit is not None and size > limit:
                stopped = LimitExceededError(limit="max_items_per_page", allowed=limit, found=size)
                return False
            try:
                self._deadline()
            except LimitExceededError as error:
                stopped = error.with_traceback(None)
                return False
            return True

        if bytes_limit is None:
            assert forms_limit is not None
            walk = self._form_count(index, check)
            if stopped is not None:
                raise stopped
            if isinstance(walk, Unknown):
                raise LimitUncheckedError(
                    limit="max_forms_per_page", allowed=forms_limit, reason=walk
                )
            if walk > forms_limit:
                raise LimitExceededError(
                    limit="max_forms_per_page", allowed=forms_limit, found=walk
                )
            self._deadline()
            self._forms_passed.add(index)
            return
        unreadable_page = (
            f"QPDF cannot read a content stream of page {index}, or warns that it"
            " misread an object of the file, or reads a name without bytes in one"
        )
        refused = None
        walk = None
        try:
            walk = self._qpdf.parsed_content(index, forms_limit, bytes_limit, check)
        except EngineFailure as failure:
            if failure.kind is not FailureKind.FORMAT:
                refused = EngineError(engine="qpdf", detail=failure.detail)
        if refused is not None:
            # Raised once the handler has ended (#272).
            raise refused
        if stopped is not None:
            raise stopped
        if walk is not None and walk.exceeded == "max_content_bytes_per_page":
            raise LimitExceededError(
                limit="max_content_bytes_per_page", allowed=bytes_limit, found=bytes_limit + 1
            )
        if walk is not None and walk.exceeded == "max_forms_per_page" and forms_limit is not None:
            found_count = walk.found if walk.found is not None else forms_limit + 1
            raise LimitExceededError(
                limit="max_forms_per_page", allowed=forms_limit, found=found_count
            )
        if walk is None or walk.detail is not None:
            detail = walk.detail if walk is not None and walk.detail else unreadable_page
            raise LimitUncheckedError(
                limit="max_content_bytes_per_page",
                allowed=bytes_limit,
                reason=Unknown(UnknownReason.UNREADABLE, detail),
            )
        if forms_limit is not None and walk.forms is not None and walk.forms > forms_limit:
            raise LimitExceededError(
                limit="max_forms_per_page", allowed=forms_limit, found=walk.forms
            )
        if walk.content_bytes is not None and walk.content_bytes > bytes_limit:
            raise LimitExceededError(
                limit="max_content_bytes_per_page", allowed=bytes_limit, found=bytes_limit + 1
            )
        # Walking and counting takes time with the size of the content and the
        # places a stream without /Resources is drawn; check the deadline after it.
        self._deadline()
        self._forms_passed.add(index)

    def _form_count(self, index: int, check: Callable[[int], bool]) -> int | Unknown:
        assert self._qpdf is not None
        refused = None
        try:
            found = self._qpdf.parsed_streams(index, check)
        except EngineFailure as failure:
            if failure.kind is not FailureKind.FORMAT:
                refused = EngineError(engine="qpdf", detail=failure.detail)
            found = Unknown(UnknownReason.UNREADABLE, failure.detail)
        if refused is not None:
            # Raised once the handler has ended (#272).
            raise refused
        if found is None:
            found = Unknown(
                UnknownReason.UNREADABLE,
                f"QPDF cannot read a content stream of page {index}, or warns that it"
                " misread an object of the file, or reads a name without bytes in one",
            )
        return found


class _Opened:
    """What open() hands to Document."""

    def __init__(
        self,
        *,
        pdfium: PdfiumDocument,
        page_count: int,
        qpdf: QpdfDocument | None,
        qpdf_unknown: Unknown | None,
        trailer_size: int | Unknown,
        notes: list[str],
        deadline: Callable[[], None],
        max_render_pixels: int | None,
        max_items_per_page: int | None,
        max_forms_per_page: int | None,
        max_content_bytes_per_page: int | None = None,
    ) -> None:
        self.pdfium = pdfium
        self.page_count = page_count
        # None when QPDF could not open the file.
        self.qpdf = qpdf
        # Why every value from QPDF is unknown, when it is.
        self.qpdf_unknown = qpdf_unknown
        self.trailer_size = trailer_size
        self.notes = notes
        self.deadline = deadline
        self.max_render_pixels = max_render_pixels
        self.max_items_per_page = max_items_per_page
        self.max_forms_per_page = max_forms_per_page
        self.max_content_bytes_per_page = max_content_bytes_per_page


@contextmanager
def _collect(failures: list[EngineError]) -> Iterator[None]:
    """An EngineError is kept, so that the next close still runs."""
    try:
        yield
    except EngineError as failure:
        failures.append(failure)


def _quiet_close(pdfium: PdfiumDocument, qpdf: QpdfDocument | None) -> Callable[[], None]:
    """The close of a document nobody closed; nobody is left to hear of a failure."""

    def close() -> None:
        with suppress(EngineFailure):
            pdfium.close()
        if qpdf is not None:
            with suppress(EngineFailure):
                qpdf.close()

    return close


def open(
    data: bytes,
    *,
    password: str | None = None,
    limits: Limits | None = None,
) -> Document:
    """Open a PDF file from its bytes.

    The caller keeps the bytes: the facts describe exactly them, and their
    hash identifies them. A path would hide which bytes were read.

    Raises EmptyInputError, NotPdfError or DamagedFileError for input that is
    not a readable PDF, PasswordRequiredError when a password is needed or
    wrong, LimitExceededError when a limit is exceeded, LimitUncheckedError
    when max_objects is set and the object count is unknown or
    max_forms_per_page or max_content_bytes_per_page is set and QPDF cannot
    count, and EngineError when an engine fails otherwise. MemoryError passes
    unchanged.
    """
    started, clock = _start()
    limits = classified(data, password, limits)
    return _open(data, password, limits, _deadline(limits.deadline_seconds, started, clock))


def _open(
    data: bytes, password: str | None, limits: Limits, deadline: Callable[[], None]
) -> Document:
    """open() once the input is classified. The document's reads are held to
    `deadline`, which may be that of an operation the document is a part of;
    limits.max_bytes and limits.deadline_seconds are not looked at."""
    # A file cut short can end in an earlier revision's cross-reference table,
    # which PDFium then reads without a word; so can one with bytes appended.
    end = data.rfind(END)
    if end < 0 or data[end + len(END) :].strip(WHITE_SPACE):
        raise DamagedFileError(
            detail="it does not end with %%EOF and white space; it may be cut short "
            "or have bytes appended"
        )
    if revision_part_follows(data):
        raise DamagedFileError(
            detail="part of a revision follows the end of its last whole revision: its last "
            "startxref may be unreadable or name another section, or its last update may be "
            "unfinished, and the engines could then read an earlier revision without a word"
        )

    runtime.start()
    with runtime.engine():
        pdfium = _translated(
            lambda: PdfiumDocument.open(data, password),
            lambda failure: _open_error(failure, password),
        )
        qpdf: QpdfDocument | None = None
        try:
            page_count = _pdfium_call(pdfium.page_count)
            # The limit first: a file over the limit is refused before the
            # check that reads every page dictionary, and a file both over the
            # limit and with a page missing gets LimitExceededError.
            if limits.max_pages is not None and page_count > limits.max_pages:
                raise LimitExceededError(
                    limit="max_pages", allowed=limits.max_pages, found=page_count
                )
            _translated(pdfium.check_pages, lambda failure: _open_error(failure, password))
            revision = _pdfium_call(pdfium.security_handler_revision)
            qpdf, qpdf_unknown = _open_qpdf(data, password, page_count, revision)
            if (
                (
                    limits.max_objects is not None
                    or limits.max_forms_per_page is not None
                    or limits.max_content_bytes_per_page is not None
                )
                and qpdf is not None
                and qpdf_unknown is None
            ):
                # Limits that need QPDF's values are checked at open(), so the
                # lazy rule A verdict is needed now (cached on QpdfDocument).
                if (detail := _qpdf_call(qpdf.tokens_read_otherwise)) is not None:
                    qpdf_unknown = Unknown(UnknownReason.ENGINES_DISAGREE, detail)
            trailer_size = _trailer_size(qpdf, qpdf_unknown)
            if limits.max_objects is not None:
                if isinstance(trailer_size, Unknown):
                    raise LimitUncheckedError(
                        limit="max_objects", allowed=limits.max_objects, reason=trailer_size
                    )
                # QPDF reads any object its cross-reference holds, whatever
                # /Size says; the larger of the two is checked. The count is a
                # number only where QPDF opened the file (_trailer_size).
                assert qpdf is not None
                found = max(trailer_size, _qpdf_call(qpdf.cross_reference_count))
                if found > limits.max_objects:
                    raise LimitExceededError(
                        limit="max_objects", allowed=limits.max_objects, found=found
                    )
            if qpdf_unknown is not None:
                for name, allowed in (
                    ("max_forms_per_page", limits.max_forms_per_page),
                    ("max_content_bytes_per_page", limits.max_content_bytes_per_page),
                ):
                    if allowed is not None:
                        # QPDF walks what PDFium parses for a page; without QPDF
                        # no page could be checked.
                        raise LimitUncheckedError(limit=name, allowed=allowed, reason=qpdf_unknown)
            return Document(
                _Opened(
                    pdfium=pdfium,
                    page_count=page_count,
                    qpdf=qpdf,
                    qpdf_unknown=qpdf_unknown,
                    trailer_size=trailer_size,
                    notes=[qpdf_unknown.detail] if qpdf_unknown is not None else [],
                    deadline=deadline,
                    max_render_pixels=limits.max_render_pixels,
                    max_items_per_page=limits.max_items_per_page,
                    max_forms_per_page=limits.max_forms_per_page,
                    max_content_bytes_per_page=limits.max_content_bytes_per_page,
                )
            )
        except BaseException:
            # The first exception is the one to report. MemoryError is never
            # swallowed.
            with suppress(EngineFailure):
                pdfium.close()
            if qpdf is not None:
                with suppress(EngineFailure):
                    qpdf.close()
            raise


def classified(data: bytes, password: str | None, limits: Limits | None) -> Limits:
    """The limits to apply, once the arguments and the input have passed.

    TypeError or ValueError for an argument of the wrong kind. Then the input
    is classified before an engine sees it, since PDFium gives the same error
    for an empty file, a file without a header and a truncated one:
    EmptyInputError, LimitExceededError for max_bytes, NotPdfError.
    """
    if not isinstance(data, bytes):
        raise TypeError(f"data must be bytes, not {type(data).__name__}")
    if password is not None:
        _check_password(password)
    if limits is None:
        limits = Limits()
    elif not isinstance(limits, Limits):
        raise TypeError(f"limits must be a Limits or None, not {type(limits).__name__}")
    if not data:
        raise EmptyInputError()
    if limits.max_bytes is not None and len(data) > limits.max_bytes:
        raise LimitExceededError(limit="max_bytes", allowed=limits.max_bytes, found=len(data))
    if HEADER not in data[:HEADER_SEARCH_BYTES]:
        raise NotPdfError()
    return limits


def _open_qpdf(
    data: bytes, password: str | None, page_count: int, revision: int | None
) -> tuple[QpdfDocument | None, Unknown | None]:
    """QPDF's view of the file, and why its values are unknown if they are.

    A failure of QPDF does not end open(): PDFium has read the file, and
    only the values that come from QPDF become unknown (issue #11, decision 6).
    """
    try:
        qpdf = QpdfDocument.open(data, password)
    except EngineFailure as failure:
        return None, Unknown(
            UnknownReason.UNREADABLE, f"QPDF could not open the file: {failure.detail}"
        )
    try:
        # First: where the engines read the encryption otherwise, they read
        # every other value, the object streams too, from other bytes.
        found = _qpdf_call(qpdf.security_handler_revision)
        if found != revision:
            return qpdf, Unknown(
                UnknownReason.ENGINES_DISAGREE,
                f"PDFium reads the file as {_encrypted(revision)}, QPDF as {_encrypted(found)}",
            )
        if not _qpdf_call(qpdf.objects_as_written):
            return qpdf, Unknown(UnknownReason.INVALID, OBJECT_STREAMS)
        count = _qpdf_call(qpdf.page_count)
    except BaseException:
        # open() does not know of this document yet, so it would not close it.
        with suppress(EngineFailure):
            qpdf.close()
        raise
    if count != page_count:
        return qpdf, Unknown(
            UnknownReason.ENGINES_DISAGREE, f"PDFium counts {page_count} pages, QPDF {count}"
        )
    return qpdf, None


def _encrypted(revision: int | None) -> str:
    return "not encrypted" if revision is None else f"encrypted, revision {revision}"


def _trailer_size(qpdf: QpdfDocument | None, unknown: Unknown | None) -> int | Unknown:
    if unknown is not None:
        return unknown
    assert qpdf is not None
    count = _qpdf_call(qpdf.trailer_size)
    if count is None:
        return Unknown(
            UnknownReason.INVALID, "the trailer has no /Size that is a whole number above 0"
        )
    return count


def _now() -> float:
    """The time the deadlines count in, time.monotonic(). A test sets the time
    by replacing this function (#272)."""
    return time.monotonic()


def _start() -> tuple[float, Callable[[], float]]:
    """The time a call starts at, and the clock its deadline reads: `_now` as
    it is when the call starts, also for the reading after it returns."""
    clock = _now
    return clock(), clock


def _deadline(
    seconds: float | None, started: float, clock: Callable[[], float]
) -> Callable[[], None]:
    """What raises LimitExceededError once `seconds` have passed since `started`."""

    def check() -> None:
        if seconds is None:
            return
        elapsed = clock() - started
        if elapsed > seconds:
            raise LimitExceededError(limit="deadline_seconds", allowed=seconds, found=elapsed)

    return check


def _visible_box(index: int, box: Box) -> Rect:
    """PDFium's visible box as a Rect; DamagedFileError when it is none.

    Not finite: the file writes a number beyond what PDFium holds. No area:
    the crop box lies outside the media box, and PDFium answers (0, 0, 0, 0),
    or it touches it only. Neither is a box to report (docs/conventions.md,
    "Damaged files").
    """
    if not all(math.isfinite(value) for value in box):
        raise DamagedFileError(detail=f"page {index} has a visible box that is not finite: {box}")
    rect = Rect(*box)
    if rect.width == 0 or rect.height == 0:
        raise DamagedFileError(detail=f"page {index} has no visible area: {box}")
    return rect


def _qpdf_visible_box(index: int, page: PageObject) -> Box | None:
    """The visible box from QPDF's values, in PDFium's form, or None.

    The media box intersected with the crop box, corners in order. Where QPDF
    has no media box it can use, US letter stands for it, as PDFium takes for
    a page without one, so that the crop box and a box PDFium reads otherwise
    are still compared. None when US letter and the crop box leave no area:
    that says nothing about the file, and the page disagrees.

    DamagedFileError when the boxes the file writes leave no area: a flat crop
    box, or a media box that is flat or that, intersected with the crop box,
    has no area. PDFium puts in US letter for a flat media box and ignores a
    flat crop box, both of which are values the file does not write
    (docs/conventions.md, "Damaged files").
    """
    written = f"media box {page.media_box}, crop box {page.crop_box}"
    crop = _ordered(page.crop_box) if page.crop_box is not None else None
    if crop is not None and _flat(crop):
        raise DamagedFileError(detail=f"page {index} has no visible area: {written}")
    media = _ordered(page.media_box) if page.media_box is not None else LETTER
    visible = media if crop is None else _intersection(media, crop)
    if visible is None or _flat(visible):
        if page.media_box is None:
            return None
        raise DamagedFileError(detail=f"page {index} has no visible area: {written}")
    return visible


def _disagreement(box: Box, rotation: int, theirs: Box | None, rotate: int | None) -> str | None:
    """How QPDF's page differs from PDFium's, or None.

    QPDF's values are brought into PDFium's form first: corners in order, the
    media box intersected with the crop box, the rotation into 0..270
    (issue #11, decision 7). A rotation that is not a multiple of 90 counts
    as 0 here, while PDFium turns 135 into 90: such a page disagrees, which is
    the safe answer.
    """
    turned = _normal_rotation(rotate)
    if turned != rotation:
        return f"PDFium turns it by {rotation}, QPDF by {turned}"
    if theirs is None:
        return (
            f"PDFium's visible box is {box}; QPDF has no media box it can use, and "
            "US letter in its place leaves no area with the crop box"
        )
    if any(abs(a - b) > BOX_TOLERANCE for a, b in zip(box, theirs, strict=True)):
        return f"PDFium's visible box is {box}, QPDF's {theirs}"
    return None


def _normal_rotation(rotate: int | None) -> int:
    """value % 360; a result that is not a multiple of 90 counts as 0."""
    if rotate is None:
        return 0
    turned = rotate % 360
    return turned if turned % 90 == 0 else 0


def _ordered(box: Box) -> Box:
    x0, y0, x1, y1 = box
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def _flat(box: Box) -> bool:
    """No area: a box with ordered corners and no width or no height."""
    return box[0] == box[2] or box[1] == box[3]


def _intersection(first: Box, second: Box) -> Box | None:
    """The overlap of two boxes with ordered corners; None when they do not overlap."""
    x0, y0 = max(first[0], second[0]), max(first[1], second[1])
    x1, y1 = min(first[2], second[2]), min(first[3], second[3])
    if x0 > x1 or y0 > y1:
        return None
    return (x0, y0, x1, y1)


def _user_unit(page: PageObject) -> float | Unknown:
    """1.0 when absent, the default ISO 32000 defines; unknown when not usable."""
    if page.user_unit_unreadable:
        return Unknown(
            UnknownReason.UNREADABLE, "QPDF warns while it reads the /UserUnit of the pages"
        )
    if page.user_unit_invalid:
        return Unknown(UnknownReason.INVALID, "UserUnit is not a number greater than 0")
    if page.user_unit is None:
        return 1.0
    return page.user_unit


def _check_password(password: object) -> None:
    if not isinstance(password, str):
        raise TypeError(f"password must be a str or None, not {type(password).__name__}")
    # PDFium takes the password as text ending at NUL: everything after a NUL
    # would be ignored, and "user\x00junk" would open a file whose password
    # is "user".
    if "\x00" in password:
        raise ValueError("a password cannot contain NUL")
    try:
        password.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("the password cannot be written as UTF-8") from None


def _open_error(failure: EngineFailure, password: str | None) -> Exception:
    if failure.kind is FailureKind.PASSWORD:
        return PasswordRequiredError(password_was_given=password is not None)
    if failure.kind is FailureKind.FORMAT:
        return DamagedFileError(detail=failure.detail)
    return EngineError(engine="pdfium", detail=failure.detail)


def _translated[T](call: Callable[[], T], translate: Callable[[EngineFailure], Exception]) -> T:
    """call(), with a failure of an engine raised as the public error that
    `translate` makes of it.

    The error is raised once the handler has ended, so that neither the
    EngineFailure nor the engine's own exception is its __cause__ or
    __context__: no object of an engine reaches the caller (#272). The
    engine's message is in the error's detail.
    """
    try:
        return call()
    except EngineFailure as failure:
        error = translate(failure)
    raise error


def _pdfium_call[T](call: Callable[[], T]) -> T:
    """call(), with a failure of PDFium as EngineError."""
    return _translated(call, lambda failure: EngineError(engine="pdfium", detail=failure.detail))


def _qpdf_call[T](call: Callable[[], T]) -> T:
    """call(), with a failure of QPDF as EngineError."""
    return _translated(call, lambda failure: EngineError(engine="qpdf", detail=failure.detail))
