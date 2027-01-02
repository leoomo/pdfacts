"""pdfacts: structured, verifiable facts from PDF files."""

from importlib import metadata as _metadata

from pdfacts.annotation.appearances import AppearanceKind, AppearanceStream, appearances
from pdfacts.annotation.model import Annotation, AnnotationAppearance
from pdfacts.annotation.reader import annotations
from pdfacts.core.bitmap import Bitmap, PixelFormat
from pdfacts.core.capabilities import Capability, capabilities, require
from pdfacts.core.decryption import Decryption, decrypt
from pdfacts.core.document import Document, Page, Pages, open
from pdfacts.core.engines import EngineInfo, engine_info
from pdfacts.core.errors import (
    ClosedError,
    ConfigurationError,
    DamagedFileError,
    DecryptionFailedError,
    EmptyInputError,
    EngineError,
    FillFailedError,
    FlattenFailedError,
    InputError,
    LimitError,
    LimitExceededError,
    LimitUncheckedError,
    NotEncryptedError,
    NotPdfError,
    OverlayFailedError,
    PageEditFailedError,
    PasswordRequiredError,
    PdfactsError,
    RecoveryFailedError,
    UnsupportedError,
)
from pdfacts.core.geometry import Matrix, PageGeometry, Point, Quad, Rect
from pdfacts.core.limits import Limits
from pdfacts.core.recovery import Recovery, recover
from pdfacts.core.refs import AnnotationRef, FieldRef, GlyphRef, GraphicRef, ObjectRef, PageRef
from pdfacts.core.runtime import FontPolicy, configure
from pdfacts.core.strings import Name, NameEncoding
from pdfacts.core.text_rules import TextRules
from pdfacts.core.values import Unknown, UnknownReason
from pdfacts.edit import (
    Decrypt,
    Edited,
    EditSession,
    FlattenForms,
    RemovedAction,
    RemovedFieldAction,
    Rewrite,
    StaticLoss,
)
from pdfacts.edit.pages import CropPage, RotatePage
from pdfacts.edit.selection import PageSelectionReport, SelectPages
from pdfacts.forms.edit import Fill
from pdfacts.forms.model import (
    BorderStyle,
    ChoiceOption,
    DeviceColour,
    Field,
    FieldType,
    Widget,
)
from pdfacts.forms.reader import fields, widgets
from pdfacts.graphics.images import ColourSpace, Image
from pdfacts.graphics.paths import (
    Dash,
    DisplayColour,
    FillRule,
    LineCap,
    LineJoin,
    Path,
    Segment,
    SegmentKind,
    ShapeKind,
    Subpath,
    SubpathSource,
)
from pdfacts.graphics.reader import images, paths
from pdfacts.inspection.active_content import (
    Action,
    ActionPlace,
    ActionTrigger,
    ActiveContent,
    EmbeddedFile,
)
from pdfacts.inspection.report import (
    Contents,
    ContentsForm,
    ContentsStream,
    CryptFilter,
    CryptMethod,
    Encryption,
    Inspection,
    ObjectCounts,
    PageContents,
    Permissions,
    inspect,
)
from pdfacts.inspection.scripts import Script, scripts
from pdfacts.metadata.info import DocumentInfo, PdfDate, TextValue, document_info
from pdfacts.metadata.xmp import (
    MetadataComparison,
    XmpDate,
    XmpMetadata,
    compare_metadata,
    xmp_metadata,
)
from pdfacts.navigation.labels import page_labels
from pdfacts.navigation.links import Destination, DestinationView, Link, LinkAction, links
from pdfacts.navigation.outline import OutlineItem, outline
from pdfacts.overlay import MarkKind, PlaceImage, PlaceMark, PlaceText
from pdfacts.text.glyphs import Glyph
from pdfacts.text.layout import Line, Word
from pdfacts.text.reader import glyphs, lines, words
from pdfacts.text.search import TextMatch, find_text

# The version of the installed distribution, which pyproject.toml gives.
__version__ = _metadata.version("pdfacts")

__all__ = [
    "Action",
    "ActionPlace",
    "ActionTrigger",
    "ActiveContent",
    "Annotation",
    "AnnotationAppearance",
    "AnnotationRef",
    "AppearanceKind",
    "AppearanceStream",
    "Bitmap",
    "BorderStyle",
    "Capability",
    "ChoiceOption",
    "ClosedError",
    "ColourSpace",
    "ConfigurationError",
    "Contents",
    "ContentsForm",
    "ContentsStream",
    "CropPage",
    "CryptFilter",
    "CryptMethod",
    "DamagedFileError",
    "Dash",
    "Decrypt",
    "Decryption",
    "DecryptionFailedError",
    "Destination",
    "DestinationView",
    "DeviceColour",
    "DisplayColour",
    "Document",
    "DocumentInfo",
    "EditSession",
    "Edited",
    "EmbeddedFile",
    "EmptyInputError",
    "Encryption",
    "EngineError",
    "EngineInfo",
    "Field",
    "FieldRef",
    "FieldType",
    "Fill",
    "FillFailedError",
    "FillRule",
    "FlattenFailedError",
    "FlattenForms",
    "FontPolicy",
    "Glyph",
    "GlyphRef",
    "GraphicRef",
    "Image",
    "InputError",
    "Inspection",
    "LimitError",
    "LimitExceededError",
    "LimitUncheckedError",
    "Limits",
    "Line",
    "LineCap",
    "LineJoin",
    "Link",
    "LinkAction",
    "MarkKind",
    "Matrix",
    "MetadataComparison",
    "Name",
    "NameEncoding",
    "NotEncryptedError",
    "NotPdfError",
    "ObjectCounts",
    "ObjectRef",
    "OutlineItem",
    "OverlayFailedError",
    "Page",
    "PageContents",
    "PageEditFailedError",
    "PageGeometry",
    "PageRef",
    "PageSelectionReport",
    "Pages",
    "PasswordRequiredError",
    "Path",
    "PdfDate",
    "PdfactsError",
    "Permissions",
    "PixelFormat",
    "PlaceImage",
    "PlaceMark",
    "PlaceText",
    "Point",
    "Quad",
    "Recovery",
    "RecoveryFailedError",
    "Rect",
    "RemovedAction",
    "RemovedFieldAction",
    "Rewrite",
    "RotatePage",
    "Script",
    "Segment",
    "SegmentKind",
    "SelectPages",
    "ShapeKind",
    "StaticLoss",
    "Subpath",
    "SubpathSource",
    "TextMatch",
    "TextRules",
    "TextValue",
    "Unknown",
    "UnknownReason",
    "UnsupportedError",
    "Widget",
    "Word",
    "XmpDate",
    "XmpMetadata",
    "__version__",
    "annotations",
    "appearances",
    "capabilities",
    "compare_metadata",
    "configure",
    "decrypt",
    "document_info",
    "engine_info",
    "fields",
    "find_text",
    "glyphs",
    "images",
    "inspect",
    "lines",
    "links",
    "open",
    "outline",
    "page_labels",
    "paths",
    "recover",
    "require",
    "scripts",
    "widgets",
    "words",
    "xmp_metadata",
]
