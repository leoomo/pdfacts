"""Identity of the engines this process is running on.

Extracted facts depend on the exact engine build, so every digest, receipt or
bug report should be able to name it.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from importlib import metadata

from pdfacts.backends import pdfium, qpdf
from pdfacts.core import runtime
from pdfacts.core.runtime import FontPolicy
from pdfacts.core.values import _check_str_tuple


@dataclass(frozen=True, kw_only=True)
class EngineInfo:
    """The versions a fact depends on, and the font policy.

    - `pdfacts`: The version of pdfacts.
    - `pypdfium2`, `pdfium`: The version of the binding, and that of the
      PDFium in it.
    - `pdfium_origin`, `pdfium_flags`: Who built PDFium, and the flags of the
      build, as pypdfium2 names them.
    - `pikepdf`, `qpdf`: The version of the binding, and that of the QPDF in
      it.
    - `font_policy`: The active `FontPolicy`, which changes the facts; None until
      the runtime has started.
    """

    pdfacts: str
    pypdfium2: str
    pdfium: str
    pdfium_origin: str
    pdfium_flags: tuple[str, ...]
    pikepdf: str
    qpdf: str
    font_policy: FontPolicy | None

    def __post_init__(self) -> None:
        for name in ("pdfacts", "pypdfium2", "pdfium", "pdfium_origin", "pikepdf", "qpdf"):
            value = getattr(self, name)
            if type(value) is not str:
                raise TypeError(f"{name} must be a str, not {type(value).__name__}")
        _check_str_tuple("pdfium_flags", self.pdfium_flags)
        if self.font_policy is not None and not isinstance(self.font_policy, FontPolicy):
            raise TypeError(
                f"font_policy must be a FontPolicy or None, not {type(self.font_policy).__name__}"
            )

    def as_dict(self) -> dict[str, object]:
        """The fields by name, for a receipt written as JSON."""
        return asdict(self)


def engine_info() -> EngineInfo:
    """Return the versions of pdfacts and of both engines, and the font policy.

    The font policy is None until the runtime has started; asking does not
    start it.
    """
    pdfium_versions = pdfium.versions()
    qpdf_versions = qpdf.versions()
    return EngineInfo(
        pdfacts=metadata.version("pdfacts"),
        pypdfium2=pdfium_versions.binding,
        pdfium=pdfium_versions.engine,
        pdfium_origin=pdfium_versions.origin,
        pdfium_flags=pdfium_versions.flags,
        pikepdf=qpdf_versions.binding,
        qpdf=qpdf_versions.engine,
        font_policy=runtime.active_font_policy(),
    )
