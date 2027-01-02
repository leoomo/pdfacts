"""Write docs/reference.md from the signatures and docstrings of pdfacts.

    uv run python tools/reference.py            # write the file
    uv run python tools/reference.py --check    # status 1 where it is out of date

The docstrings are the source; nothing is explained here. SECTIONS puts the
names in the order a caller meets them. Every name of pdfacts.__all__ stands in
it once; tests/test_reference.py checks that, and that the docstring of a fact
names its fields. Standard library only, beside pdfacts itself.
"""

from __future__ import annotations

import dataclasses
import enum
import inspect
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pdfacts

FILE = Path(__file__).resolve().parents[1] / "docs" / "reference.md"

SECTIONS: dict[str, tuple[str, ...]] = {
    "Open a file": ("open", "Document", "Pages"),
    "A page": ("Page", "PageGeometry", "PageRef", "Bitmap", "PixelFormat"),
    "Values and what is unknown": ("Unknown", "UnknownReason", "Name", "NameEncoding"),
    "Text": (
        "glyphs",
        "words",
        "lines",
        "find_text",
        "TextMatch",
        "TextRules",
        "Glyph",
        "GlyphRef",
        "Word",
        "Line",
    ),
    "Forms": (
        "widgets",
        "fields",
        "Widget",
        "Field",
        "FieldRef",
        "FieldType",
        "ChoiceOption",
        "BorderStyle",
        "DeviceColour",
    ),
    "Metadata": (
        "xmp_metadata",
        "compare_metadata",
        "XmpMetadata",
        "XmpDate",
        "MetadataComparison",
        "document_info",
        "DocumentInfo",
        "TextValue",
        "PdfDate",
    ),
    "Navigation": (
        "outline",
        "OutlineItem",
        "links",
        "page_labels",
        "Link",
        "LinkAction",
        "Destination",
        "DestinationView",
    ),
    "Annotations": (
        "annotations",
        "Annotation",
        "AnnotationAppearance",
        "appearances",
        "AppearanceStream",
        "AppearanceKind",
        "AnnotationRef",
    ),
    "Paths and images": (
        "paths",
        "images",
        "Path",
        "Subpath",
        "SubpathSource",
        "Segment",
        "SegmentKind",
        "ShapeKind",
        "FillRule",
        "LineCap",
        "LineJoin",
        "Dash",
        "DisplayColour",
        "Image",
        "ColourSpace",
        "GraphicRef",
    ),
    "Inspection": (
        "inspect",
        "scripts",
        "Inspection",
        "ObjectCounts",
        "PageContents",
        "ContentsForm",
        "Contents",
        "ContentsStream",
        "Encryption",
        "CryptMethod",
        "CryptFilter",
        "Permissions",
        "ActiveContent",
        "ActionTrigger",
        "ActionPlace",
        "Action",
        "Script",
        "EmbeddedFile",
        "ObjectRef",
    ),
    "New files: recovery, decryption, the edit session": (
        "recover",
        "Recovery",
        "decrypt",
        "Decryption",
        "EditSession",
        "Rewrite",
        "Decrypt",
        "Fill",
        "PlaceImage",
        "PlaceMark",
        "RotatePage",
        "CropPage",
        "SelectPages",
        "PageSelectionReport",
        "PlaceText",
        "MarkKind",
        "FlattenForms",
        "RemovedAction",
        "RemovedFieldAction",
        "StaticLoss",
        "Edited",
    ),
    "Limits": ("Limits",),
    "Errors": (
        "PdfactsError",
        "InputError",
        "EmptyInputError",
        "NotPdfError",
        "DamagedFileError",
        "PasswordRequiredError",
        "LimitError",
        "LimitExceededError",
        "LimitUncheckedError",
        "RecoveryFailedError",
        "NotEncryptedError",
        "DecryptionFailedError",
        "FillFailedError",
        "OverlayFailedError",
        "PageEditFailedError",
        "FlattenFailedError",
        "UnsupportedError",
        "ConfigurationError",
        "ClosedError",
        "EngineError",
    ),
    "Geometry": ("Point", "Rect", "Quad", "Matrix"),
    "Versions, capabilities, configuration": (
        "engine_info",
        "EngineInfo",
        "capabilities",
        "require",
        "Capability",
        "configure",
        "FontPolicy",
        "__version__",
    ),
}


def reference() -> str:
    """The whole text of docs/reference.md."""
    listed = [name for names in SECTIONS.values() for name in names]
    if sorted(listed) != sorted(pdfacts.__all__):
        odd = sorted({*listed} ^ {*pdfacts.__all__}) or "a name twice"
        raise SystemExit(f"SECTIONS and pdfacts.__all__ differ: {odd}")
    parts = [
        "# Reference\n\nWritten by `tools/reference.py` from the docstrings, which `help()` shows"
        " as well;\nedit those and not this file. What the values mean across names, their"
        " spaces,\nlimits and reasons, is in [conventions.md](conventions.md). The fields after"
        " `_: KW_ONLY` are\ngiven by name.\n"
    ]
    parts += [f"- [{title}](#{_anchor(title)})" for title in SECTIONS]
    for title, names in SECTIONS.items():
        parts.append(f"\n## {title}")
        parts += (entry for name in names for entry in _entries(name))
    return "\n".join(parts) + "\n"


def _anchor(title: str) -> str:
    kept = "".join(one for one in title.lower() if one.isalnum() or one in " -")
    return kept.replace(" ", "-")


def _entries(name: str) -> Iterator[str]:
    value = getattr(pdfacts, name)
    yield f"\n### {name}\n"
    if not inspect.isclass(value):
        if callable(value):
            yield _code(_signature(name, value))
            yield _doc(value)
        else:
            yield f"The version of pdfacts, a `{type(value).__name__}`."
        return
    yield _code(_shape(name, value))
    yield _doc(value)
    for member, held in vars(value).items():
        if member.startswith("_"):
            continue
        if isinstance(held, property):
            kind = f"{name}.{member} -> {_annotation(held.fget.__annotations__['return'])}"
        elif inspect.isfunction(held):
            kind = _signature(f"{name}.{member}", held)
        else:
            continue
        yield f"\n#### {name}.{member}\n"
        yield _code(kind)
        yield _doc(held)


def _code(text: str) -> str:
    return f"```python\n{text}\n```\n"


def _doc(value: object) -> str:
    text = inspect.cleandoc(value.__doc__ or "")
    if not text:
        raise SystemExit(f"{value!r} has no docstring")
    return text


def _shape(name: str, kind: type) -> str:
    """How the class is made, or what it holds where a caller does not make it."""
    if issubclass(kind, enum.Enum):
        return "\n".join(
            [f"class {name}({kind.__bases__[0].__name__}):"]
            + [f"    {member.name} = {member.value!r}" for member in kind]
        ).replace("'", '"')
    if dataclasses.is_dataclass(kind):
        fields = [
            f"    {field.name}: {_annotation(field.type)}"
            + (_default(field.default) if field.init else " = field(init=False)")
            for field in dataclasses.fields(kind)
        ]
        by_name = [field.name for field in dataclasses.fields(kind) if field.kw_only]
        if by_name:  # as a dataclass writes it: what follows is given by name only
            fields.insert(len(fields) - len(by_name), "    _: KW_ONLY")
        return "\n".join([f"class {name}:", *(fields or ["    pass"])])
    if issubclass(kind, Exception):
        held = [
            f"    {field}: {_annotation(written)}"
            for field, written in vars(kind).get("__annotations__", {}).items()
        ]
        return "\n".join([f"class {name}({kind.__bases__[0].__name__}):", *(held or ["    pass"])])
    if name == "EditSession":
        return _signature(name, kind.__init__).removesuffix(" -> None")
    return f"class {name}"


def _signature(name: str, function: object) -> str:
    """The signature as the source writes it, without `self` and private parameters."""
    shown: list[str] = []
    keyword_only = False
    for parameter in inspect.signature(function).parameters.values():
        if parameter.name == "self" or parameter.name.startswith("_"):
            continue
        if parameter.kind is parameter.KEYWORD_ONLY and not keyword_only:
            keyword_only = True
            shown.append("*")
        written = "" if parameter.annotation is parameter.empty else parameter.annotation
        shown.append(
            parameter.name
            + (f": {_annotation(written)}" if written else "")
            + _default(parameter.default)
        )
    returns = _annotation(function.__annotations__.get("return", "None"))
    line = f"{name}({', '.join(shown)}) -> {returns}"
    if len(line) <= 88:
        return line
    body = textwrap.indent(",\n".join(shown), "    ")
    return f"{name}(\n{body},\n) -> {returns}"


def _annotation(written: object) -> str:
    return written if isinstance(written, str) else getattr(written, "__name__", str(written))


def _default(value: object) -> str:
    if value is inspect.Parameter.empty or value is dataclasses.MISSING:
        return ""
    if isinstance(value, enum.Enum):
        return f" = {type(value).__name__}.{value.name}"
    if isinstance(value, str):
        return f' = "{value}"'
    if isinstance(value, pdfacts.Unknown):
        # In three lines, as ruff formats it: with a field before it, it does not fit in one.
        return f' = Unknown(\n        UnknownReason.{value.reason.name}, "{value.detail}"\n    )'
    return f" = {value!r}"


def main(arguments: list[str]) -> int:
    text = reference()
    if arguments == ["--check"]:
        if FILE.is_file() and FILE.read_text(encoding="utf-8") == text:
            return 0
        print("docs/reference.md is out of date; run: uv run python tools/reference.py")
        return 1
    if arguments:
        print(__doc__)
        return 2
    FILE.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
