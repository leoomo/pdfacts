# Provenance

Where the knowledge in this library comes from, and what may not be copied
into it.

## Rule

Reading the source code of MuPDF and PyMuPDF to learn from it is allowed.

**Their code is not copied or translated line by line into pdfacts.** Both are
licensed under the AGPL. A work that contains their code has to be released
under the AGPL as well, which would defeat the purpose of this library.

In practice:

- Understand the idea, close the source, write the implementation with its own
  structure and names.
- When a module was written after reading third-party source, add a row to the
  log below.
- Behaviour rules are covered by constructed test files. This is first of all
  for correctness; it also shows that the implementation follows behaviour.
- MuPDF bindings appear only under `bench/`. The library, its tests and its
  tools never import them. `tools/check_architecture.py` checks the import
  statements for this; an import made at run time, for example with
  `importlib`, is not detected.
- Coding agents may read third-party source. They must not paste or translate
  AGPL code.

Before third-party code is reused, its license is checked and the component is
added to `THIRD_PARTY.md`.

This document is an engineering rule, not legal advice.

## Log

| Date | Module | Source consulted | What was taken |
| --- | --- | --- | --- |
| 2026-09-27 | `backends/pdfium.py`, `backends/qpdf.py` | pypdfium2 and pikepdf documentation | version attributes |
| 2026-09-28 | `backends/pdfium.py` (font policy) | PDFium source, branch `chromium/7999`: `fpdfsdk/fpdf_sysfontinfo.cpp`, `public/fpdf_sysfontinfo.h` (BSD-3-Clause) | that every callback of an external font info is checked for null, and that only versions 1 and 2 are accepted |
| 2026-09-28 | `backends/qpdf.py` | pikepdf source: `_methods.py`, `_explicit_conv.py` (MPL-2.0) | that the input stream is named by its `repr` and kept referenced; the order in which conversion modes apply |
| 2026-09-28 | `backends/pdfium.py` (open) | pypdfium2 source: `_helpers/document.py`, `_open_pdf` and `PdfDocument` (Apache-2.0 or BSD-3-Clause); PDFium `public/fpdfview.h` | the load call and how the password is passed; that a document without pages is refused with its handle left open; the error codes |
| 2026-09-28 | `backends/qpdf.py` (recovery) | pikepdf source: `_methods.py`, `Pdf.save` (MPL-2.0) | the options of `save`: `encryption`, `object_stream_mode`, `linearize`, `deterministic_id`; that `save` writes through `_save` and adds a warning about widgets the form does not reach; `_cpphelpers.py`, `update_xmp_pdfversion`: that `fix_metadata_version` writes the XMP anew |
| 2026-09-28 | `backends/pdfium.py` (rendering) | pypdfium2 source: `_helpers/page.py`, `PdfPage.render` and `_parse_renderopts`; `_helpers/bitmap.py`, `PdfBitmap.new_native`, `new_foreign` and `_get_buffer`; `internal/bases.py`, `AutoCloseable` (Apache-2.0 or BSD-3-Clause) | how the size of the bitmap follows from the page size, the scale and the crop; that a crop leaving less than one pixel raises ValueError before a bitmap is made; which flags grey and the reversed byte order set; that the default bitmap is made with `needs_free=False` and never destroyed in PDFium, that `new_foreign` is destroyed on close, and what `force_packed` does |
| 2026-10-01 | `text/layout.py` | MuPDF's structured text device (`stext-device.c`, AGPL), as recalled in the measurements of 2026-09-27; nothing copied | measuring the pen's movement along and across the baseline in units of the font size; the thresholds 0.15 for a space and 0.8 for a new line |
| 2026-10-03 | `backends/qpdf.py` (active content) | MuPDF source, branch `master`: `source/pdf/pdf-form.c`, `pdf_execute_action_chain`, the document, page, annotation and field events, and `pdf_calculate_form`; `source/pdf/pdf-js.c`, `pdf_js_load_document_level`; `source/pdf/pdf-stream.c`, `pdf_obj_num_is_stream`; `source/pdf/pdf-object.c`, `pdf_dict_get`; `source/pdf/pdf-nametree.c`, `pdf_load_name_tree` (AGPL); read, nothing copied | the entries that name an action to run and their events, and the JavaScript name tree; that `/Next` names a dictionary or an array of them; that a stream is read as its dictionary wherever a dictionary is read; that the fields of `/AcroForm`'s `/CO` have their C run. Not taken: MuPDF runs an action again where `/Next` names it again in another branch, which a listing cannot follow, so each action is listed once and named by its index; it reads `/AA` through `/Parent`, which a listing of what is written does not |
| 2026-10-07 | `backends/adobe_fonts.py`, `tools/adobe_fonts.py` | Adobe's Core 14 AFM files and their ReadMe; the Adobe Glyph List (`agl-aglfn`, BSD-3-Clause) | the data the module holds, extracted with the notices, as `THIRD_PARTY.md` lists; WinAnsiEncoding and MacRomanEncoding from Python's `cp1252` and `mac_roman` codecs and ISO 32000-1, Annex D |
| 2026-10-07 | `backends/fonts.py`, `backends/content_text.py` | ISO 32000-1, 8.4, 9.3, 9.4, 9.6 to 9.10; Adobe Type 1 Font Format, 2.3; the text probe of M4b (`bench/probes/m4b_text` on `probe/m4b-text-interpreter`), written for pdfacts | the text state and the fonts; nothing of a third party's code |
| 2026-10-07 | `text/glyphs.py` (`TextRules.V2` boxes) | the output of PyMuPDF 1.27.2.3 on the corpus, measured (2026-10-06); its source not read | that a glyph box whose ascent and descent span less than the size is scaled to span it |
| 2026-10-07 | `backends/fonts.py` (the heights of a font descriptor) | MuPDF source, branch `master`: `source/pdf/pdf-font.c`, `pdf_load_font_descriptor`; `source/fitz/font.c`; `include/mupdf/fitz/font.h` (AGPL); read, nothing copied. PDFium's glyph boxes on the corpus, measured | that a positive `/Descent` is read as its negation, which PDFium does too. Not taken: MuPDF's heights of 0.8 and −0.2 for an `/Ascent` at or below 0, which pdfacts would make up; it takes the top of the descriptor's `/FontBBox` instead |
| 2026-12-23 | `backends/pdfium.py` (upgrade to PDFium 161.0.8216.0) | PDFium source, branch `chromium/8216`: `fpdfsdk/fpdf_sysfontinfo.cpp`, `public/fpdf_sysfontinfo.h` (BSD-3-Clause); pypdfium2 5.16.0 source: `_helpers/bitmap.py`, `version.py` (Apache-2.0 or BSD-3-Clause) | that both PDFium files are the same as on `chromium/7999`, so every callback is still checked for null; the attribute `warn_on_close`; that `tag` is the version without its origin |
| 2026-12-24 | `backends/pdfium.py` (the substitute fonts, #241) | PDFium source, branch `chromium/8216`: `core/fxge/cfx_face.cpp` (`AdjustVariationParams`), `core/fxge/cfx_glyphcache.cpp`, `core/fxge/cfx_fontmgr.cpp`, `core/fxge/cfx_fontmapper.cpp` (`UseInternalSubst`), `core/fxge/cfx_substfont.cpp`, `core/fpdfapi/font/cpdf_font.cpp` (`LoadFontDescriptor`), `fpdfsdk/fpdf_edittext.cpp` (`FPDFFont_GetGlyphPath`) (BSD-3-Clause) | that the two generic fonts are shared by the process and their design coordinates set when a glyph's outline, bitmap or width is made and left so; that outlines are kept by glyph, width, weight and slant, and widths by glyph, width and weight, while a font uses them; that only a negative `/ItalicAngle` is taken. Nothing copied; the weights were found by measuring |
| 2026-12-24 | `backends/qpdf.py` (the count of Type 3 glyphs, #266) | PDFium source, branch `chromium/8216`: `core/fpdfapi/font/cpdf_type3font.cpp` (`Load`, `LoadChar`), `core/fpdfapi/font/cpdf_font.cpp` (`CheckFontMetrics`, `Create`, `GetAdobeCharName`), `core/fpdfapi/font/cpdf_type3char.cpp`, `core/fpdfapi/page/cpdf_streamcontentparser.cpp` (`AddForm`, `Handle_SetFont`, `FindFont`, `AddTextObject`, `Handle_ShowText`, `Handle_ShowText_Positioning`, `GetString`, `Handle_BeginImage`, `kInlineKeyAbbr`), `core/fpdfapi/page/cpdf_allstates.cpp` (`ProcessExtGS`), `core/fpdfapi/page/cpdf_form.cpp`, `core/fpdfapi/page/cpdf_tilingpattern.cpp` (`Load`), `core/fpdfapi/render/cpdf_renderstatus.cpp` (`LoadSMask`), `core/fpdfapi/page/cpdf_textobject.cpp`, `core/fpdfapi/parser/cpdf_array.cpp`, `core/fpdfapi/page/cpdf_streamparser.cpp` (`ReadInlineStream`), `core/fpdfapi/page/cpdf_streamparser.h`, `core/fpdfapi/parser/fpdf_parser_utility.cpp` (`kPDFCharTypes`), `core/fxcrt/fx_coordinates.cpp` (BSD-3-Clause) | that a Type 3 code is loaded once for the font and kept, after its glyph is parsed; that a shown code is loaded, and codes 65 and 103 when the font is selected, every code where the scaled `/FontBBox` cuts to an empty box; that a glyph loaded again before it is kept is parsed at up to four levels; that a form takes the font of what draws it and a glyph, a pattern and a soft mask group start with none; how `Tj`, `TJ` and an `/ExtGState`'s `/Font` take their operands; that a font that fails to load leaves the one before; that an `/ExtGState` key is told by its first four bytes, that the first value of its `/Font` is taken as a string whatever it is, and that the content parser keeps 254 bytes of a name and ends one at 0x80 or 0xFF; how PDFium sizes an unfiltered inline image and finds the `EI` of any other: why pdfacts counts every Type 3 font the page can reach instead of following which one is selected. Nothing copied; each was measured as well |
| 2026-12-24 | `backends/qpdf.py` (duplicate-key relaxation limits, #195) | PDFium source, branch `chromium/8216`: `core/fpdfapi/parser/cpdf_syntax_parser.h` (`word_buffer_`, line 131), `core/fpdfapi/parser/cpdf_syntax_parser.cpp` (`GetNextWordInternal`, lines 177–245; `GetObjectBodyInternal`, lines 534–645), `core/fpdfapi/parser/fpdf_parser_utility.h` (`PDFCharIs*` inline helpers), `core/fpdfapi/parser/fpdf_parser_utility.cpp` (`kPDFCharTypes` table, line 32) (BSD-3-Clause); read, nothing copied | `word_buffer_` is 257 bytes and a word keeps at most `sizeof(word_buffer_) - 1` (256) bytes; a leading `/` takes slot 0, leaving 255 raw name bytes before `PDF_NameDecode` and 256 bytes for non-delimiter words; `true`/`false`/`null` exact keywords and `N G R` reference lookahead. The refused thresholds and rule were written for pdfacts, not copied |
| 2026-12-24 | `backends/qpdf.py` (names written longer than PDFium keeps, #291) | PDFium source, branch `chromium/8216`: `core/fpdfapi/page/cpdf_streamparser.cpp` (`GetNextWord`, `kMaxWordLength`) (BSD-3-Clause); PDFium 161.0.8216.0 rendering of constructed files | that the content parser keeps the first 255 bytes of a word and drops the rest, so that a name operand is looked up cut to 254 bytes after its slash; measured for `Do`, `gs`, `cs`, `CS`, `scn`, `SCN`, `Tf`, `sh` and `BDC`. Nothing copied |
| 2026-12-23 | `backends/qpdf.py` (content parser, #212) | pikepdf 10.14.0 source: `models/_content_stream.py` (`parse_content_stream`, MPL-2.0); docstrings and type stubs of `StreamParser`, `Page.parse_contents` and `Object._parse_stream` | `parse_content_stream` builds a list through `_parse_stream_grouped`; `Page.parse_contents` takes a `StreamParser` for a page; per-object `StreamParser` callbacks run through `Object._parse_stream`. Interface facts only, no code copied |
| 2026-12-25 | `backends/qpdf.py` (`Do`/`gs`/`Tf` string operands and `SMas` mask keys, #271) | PDFium source facts (`GetString`, `ProcessExtGS` key prefix, 254-byte name token cut) taken from the notes and provenance of pdfacts branch `limits/string-operands` (503fcd3, citing PDFium `chromium/8216` `core/fpdfapi/page/cpdf_streamcontentparser.cpp` and `core/fpdfapi/page/cpdf_allstates.cpp`, BSD-3-Clause); PDFium source not reopened here; confirmed by own measurements of PDFium 161.0.8216.0 page objects and rendering (nothing copied) | that strings and booleans are read as names by `Do`, `gs` and `Tf` (strings looked up whole, not cut to 254 bytes, with the last operand used; numbers/null give the empty name and find nothing); that `gs` applies a mask under any `SMas`-prefix key; and that `Tf` string operands select Type 3 fonts whose glyph procedures #266's reachability already counts |
| 2026-12-25 | `backends/pdfium.py` (`_clip_count`, #207) | PDFium source, branch `main` (read 2026-12-25): `core/fpdfapi/page/cpdf_clippath.cpp`, `core/fpdfapi/page/cpdf_contentparser.cpp` (`CheckClip`), `core/fpdfapi/page/cpdf_streamcontentparser.cpp` (`AddPathObject`), `fpdfsdk/fpdf_transformpage.cpp` (`FPDFPageObj_GetClipPath`, `FPDFClipPath_CountPaths`) (BSD-3-Clause); read, nothing copied; behaviour measured on pinned PDFium 161.0.8216.0 | that `FPDFPageObj_GetClipPath` returns a borrowed handle and NULL on failure; that `FPDFClipPath_CountPaths` returns -1 when the clip path has none and counts path entries only, not text entries; that -1 is given as 0 and NULL or another negative as Unknown |
| 2026-12-25 | `backends/qpdf.py` (parser limits, #311) | pikepdf 10.19.0, `pikepdf.settings.qpdf_limit_errors` docstring and measurements on constructed streams | the process-wide counter advances for parser limits including `parser_max_errors`, even where QPDF gives only a warning. No code copied |

## Knowledge gathered before the first implementation

Recorded so that later modules can cite it.

| Topic | How it was obtained |
| --- | --- |
| How the reference engine turns path operators into lines, rectangles and quads | black-box tests on constructed files |
| Page geometry under rotation, crop box and UserUnit | constructed files compared with rendering |
| Thresholds for joining glyphs into words and lines | recalled from MuPDF's structured text code; to be pinned by constructed cases before use |
| PDFium text interface behaviour: omitted spaces, line-end hyphen marker, ligature expansion, angle sign | measurement on the corpus |
