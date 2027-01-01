# Third-party components

pdfacts is a pure Python package. It bundles no third-party code and no
binaries; it bundles data extracted from two sets of Adobe's files, listed
under "Bundled data". The components below are installed as dependencies.
Anyone who distributes a product or image containing them has to carry their
notices.

License identifiers are taken from the metadata and license files of the
wheels named here (macOS arm64, read on 2026-09-27 for the original versions
and re-read on 2026-12-24 for pypdfium2, pikepdf, Pillow, lxml and packaging
from this repository's locked environment, pikepdf again on 2027-01-01 for
10.21.0; for pypdfium2, Pillow and pikepdf
some rows also record a 2026-12-23 read of all three platforms' wheels, as
stated in each section). Other platforms ship the same projects but may
vendor different system libraries. Check the wheel you actually deploy.
This file is an inventory, not legal advice.

## Bundled data

`src/pdfacts/backends/adobe_fonts.py` holds data extracted from these files
by `tools/adobe_fonts.py`; the module carries their notices in full and
states what was extracted.

| Source | Version | License | What is extracted |
| --- | --- | --- | --- |
| Core 14 AFM files (`Core14_AFMs.zip`, Adobe) | as published, SHA-256 of each file in `tools/adobe_fonts.py` | APAFML: Adobe's notice in their ReadMe (MustRead.html): use, copy and distribute, with or without modification, keeping the copyright notices and this notice, modifications noted | each font's name, Ascender, Descender and FontBBox; each glyph's name, width and code, plus the WinAnsi glyph boxes of the Latin faces |
| Adobe Glyph List (`glyphlist.txt`, `zapfdingbats.txt` of `adobe-type-tools/agl-aglfn`) | as published, SHA-256 in `tools/adobe_fonts.py` | BSD-3-Clause | each glyph name and the text it stands for |

Both archives carry pdfacts's own code under MIT (`LICENSE`), the Core 14 AFM
data under the ReadMe paragraph (`APAFML`, the Adobe Postscript AFM License:
its text on spdx.org is a copyright line followed by that exact paragraph)
and the Adobe Glyph List under `BSD-3-Clause`. `pyproject.toml` therefore
declares `License-Expression: MIT AND APAFML AND BSD-3-Clause`, and
`license-files` keeps `LICENSE` and `THIRD_PARTY.md` in both archives. The
full notices of both Adobe sources, including all copyright lines, the
unmodified ReadMe paragraph, the statement of what was extracted (the
modifications) and the BSD-3-Clause conditions and disclaimer, are in the
docstring of `src/pdfacts/backends/adobe_fonts.py` inside the package itself.
Redistributors must retain all copyright notices, keep the MustRead
paragraph unmodified and keep the statement noting the modifications (all
in that docstring; Python's `-OO` flag strips docstrings at compile time, so
ship the source or unstripped bytecode so the notices reach recipients).
The module itself may be modified provided those conditions are met; the
ReadMe also asks that if anyone distributes the AFM files themselves, those
are not distributed without MustRead.html ("that the AFM files are not
distributed without this file"). pdfacts's archives distribute extracted
data only, not AFM files.

## Runtime dependencies

The default installation pins its two engines' Python packages in `pyproject.toml`:
`pypdfium2==5.16.0` and `pikepdf==10.21.0`. Their bundled engine builds come
with those wheels: PDFium `161.0.8216.0` (`pypdfium2.PDFIUM_INFO` reads
`161.0.8216.0@sourcebuild-toolchained` in the locked wheel) and QPDF `12.4.4`
(`pikepdf.__libqpdf_version__`).

Every other version in this table is **only the lock of this repository**
(`uv.lock`), not a version pdfacts pins for its users:

- pdfacts declares `pillow>=13.0.0` (a minimum, not an exact pin).
- pikepdf 10.21.0's wheel metadata declares `Pillow>=13.0.0`, `lxml>=4.8` and
  `packaging` (no version bound on `packaging`). `lxml` and `packaging` are
  dependencies of pikepdf, not direct dependencies in pdfacts's
  `pyproject.toml`.
- `uv.lock` here locks Pillow `13.0.0`, lxml `6.2.1` and packaging `26.3`.
  A wheel install outside this repository resolves current releases: on
  2026-12-24 PyPI's latest versions (queried from `https://pypi.org/pypi/<pkg>/json`)
  were lxml `6.2.1`, packaging `26.4` and Pillow `13.0.0`. Wheel consumers resolve
  these dependencies independently of the lock. The licence
  descriptions for lxml and packaging below are read from the locked wheels
  named here; read the metadata and licence files of whatever version your
  product actually resolves.

| Component | Version | Version source | License | Role |
| --- | --- | --- | --- | --- |
| pypdfium2 | 5.16.0 | pinned by pdfacts (`pyproject.toml`) | Apache-2.0 or BSD-3-Clause (wheel `License` field: `BSD-3-Clause, Apache-2.0, dependency licenses`) | binding to PDFium |
| PDFium | 161.0.8216.0 (`sourcebuild-toolchained` build of pypdfium2, without V8 and XFA) | built into pinned pypdfium2 | BSD-3-Clause (see `pypdfium2-5.16.0.dist-info/licenses/BUILD_LICENSES/pdfium.txt`, which also includes Apache-2.0 by reference) | engine |
| pikepdf | 10.21.0 | pinned by pdfacts (`pyproject.toml`) | MPL-2.0 (`License-Expression`) | binding to QPDF |
| QPDF | 12.4.4 | built into pinned pikepdf | Apache-2.0 | engine (`libqpdf` shared library) |
| Pillow | 13.0.0 | uv.lock only (`pyproject.toml` requires `pillow>=13.0.0`) | MIT-CMU (`License-Expression`) | dependency of pikepdf, also required by pdfacts at that minimum version |
| lxml | 6.2.1 | uv.lock only (pikepdf requires `lxml>=4.8`; wheel `License` field `BSD-3-Clause`) | BSD-3-Clause, with the exceptions in `LICENSES.txt` (below) | dependency of pikepdf |
| packaging | 26.3 | uv.lock only (pikepdf requires `packaging`) | Apache-2.0 OR BSD-2-Clause (`License-Expression`, dual choice) | dependency of pikepdf |

## Optional TrueType support

The `fonts` extra and development tests pin `fonttools==4.69.1` (#352).
The macOS arm64 wheel metadata and `fonttools-4.69.1.dist-info/licenses/LICENSE`
read on 2026-12-26 identify the MIT licence, copyright 2017 Just van Rossum.
Keep that notice and the accompanying `LICENSE.external` when redistributing
the wheel. The default installation does not require fontTools.

No font program is packaged with pdfacts. Callers supply any TrueType
bytes and must have permission to embed and distribute the full program
or, with `subset=True`, to create, embed and distribute the subset.
Callers are responsible for any licence notices that must accompany the
output. The external display check used Ma Shan Zheng Regular from
[Google Fonts](https://github.com/google/fonts/tree/main/ofl/mashanzheng)
under the accompanying SIL Open Font License 1.1, copyright 2018 The Ma
Shan Zheng Project Authors. Neither the font nor a PDF containing it is
part of this distribution.

## Components inside the pypdfium2 wheel

pypdfium2 5.16.0 builds PDFium itself (origin `sourcebuild-toolchained`). Its
wheels carry license files under `pypdfium2-5.16.0.dist-info/licenses/`: the
macOS arm64 wheel read here on 2026-12-24 has 37 of them, and their presence
in all three supported platforms' wheels was read on 2026-12-23:

| Folder | What the files are for |
| --- | --- |
| `LICENSES/` | pypdfium2's own: `Apache-2.0.txt`, `BSD-3-Clause.txt`, `CC-BY-4.0.txt` |
| `BUILD_LICENSES/` | PDFium (`pdfium.txt`), abseil, agg23, dragonbox, fast_float, FreeType (`freetype.txt`), HarfBuzz, Highway, ICU, Little CMS, libjpeg-turbo (`libjpeg_turbo.ijg`, `libjpeg_turbo.md`), OpenJPEG, libpng, libtiff, libyuv, simdutf, zlib; the notice of pdfium-binaries |
| `BUILD_LICENSES/SHARED/` | the text of Apache-2.0 (`Apache-2.0.txt`) |
| `BUILD_LICENSES/all_except_musl/` | llvm-libc |
| `BUILD_LICENSES/pbin_and_sbuild/` | Brotli |
| `BUILD_LICENSES/android/`, `cibw_musl/`, `pbin_musl/`, `v8_xfa/` | builds for Android, for musl and with V8 and XFA; none of these is a build pdfacts is checked with |

Two details of these files, verified in the macOS arm64 wheel:

- `LICENSES/BSD-3-Clause.txt` is the generic template (`Copyright (c) <year>
  <owner>`). PDFium's own copyright line (`Copyright 2014 The PDFium Authors`),
  its BSD-3-Clause conditions (including the non-endorsement condition naming
  Google Inc.) and its disclaimer are in `BUILD_LICENSES/pdfium.txt`, whose
  last line is `#include ./SHARED/Apache-2.0.txt` and so also needs
  `BUILD_LICENSES/SHARED/Apache-2.0.txt` beside it.
- PDFium's shared library in this wheel (`pypdfium2_raw/libpdfium.dylib`)
  contains compiled FreeType and libjpeg code (`nm -a` finds `_FT_Init_FreeType`
  and `_chromium_jpeg_CreateDecompress`). The FreeType and libjpeg-turbo/IJG
  notices in `BUILD_LICENSES/` and their acknowledgments (below) apply to it.

## Components inside the pikepdf wheel

The wheel ships a third-party README and license texts at
`pikepdf-10.21.0.dist-info/licenses/third-party-licenses/` and MPL-2.0 at
`pikepdf-10.21.0.dist-info/licenses/LICENSE.txt`. According to that README
(read on 2027-01-01 from pikepdf 10.21.0, and cross-checked against the files
in the macOS wheel here):

| Component | License | Where |
| --- | --- | --- |
| QPDF (`libqpdf`, version 12.4.4 in `pikepdf.__libqpdf_version__`) | Apache-2.0, plus the separate sphlib MIT notice in QPDF's upstream `NOTICE.md` (below) | all platforms, a shared library (`pikepdf/.dylibs/libqpdf.30.4.4.dylib` on macOS, linked by `_core`, with sphlib sha2 code compiled in); license text `third-party-licenses/qpdf.txt` (Apache-2.0 only). QPDF's upstream `NOTICE.md` is not shipped in the wheel (below) |
| libjpeg-turbo | IJG, BSD-3-Clause and Zlib | all platforms (on macOS `pikepdf/.dylibs/libjpeg.8.3.2.dylib`, linked by `libqpdf.30.4.4.dylib`; statically inside `qpdf30.dll` on Windows); texts `libjpeg-turbo.txt` and `libjpeg-turbo-README.ijg.txt` |
| hayro-jbig2 0.5.0 and hayro-ccitt 0.6.0 | MIT in this wheel (upstream also offers Apache-2.0) | statically linked into `pikepdf/_core`, notice in `hayro.txt` |
| Rust standard library | MIT in this wheel (upstream also offers Apache-2.0) | statically linked into `pikepdf/_core`, notice in `rust-std.txt` |
| GCC runtime libraries | GPL-3.0-or-later with the GCC Runtime Library Exception 3.1 | musllinux wheels only (per the README); texts `GPL-3.0.txt` and `GCC-exception-3.1.txt` |
| OpenSSL, zlib, Microsoft Visual C++ runtime | Apache-2.0, Zlib, Microsoft terms | Windows wheels only (per the README); texts `openssl.txt`, `zlib.txt`, `microsoft-visual-cpp-runtime.txt` |
| sRGB ICC profile (`pikepdf/pdfa/data/sRGB.icc`) | Zlib | data file in all wheels; text `sRGB-icc-profile.txt` |
| veraPDF validation rules (`pikepdf/pdfa/data/verapdf_rules.json`) | CC-BY-4.0 | data file in all wheels; text and attribution header `CC-BY-4.0-veraPDF.txt` |
| pdfminer.six Latin encoding table (`pikepdf/pdfa/_latin_enc.py`) | MIT | source file in all wheels; text `pdfminer.six.txt` |

For veraPDF, `CC-BY-4.0-veraPDF.txt` and the README state what was changed:
the profiles (`https://github.com/veraPDF/veraPDF-validation-profiles`,
Copyright (c) veraPDF Consortium) were converted from profile XML to JSON
and reorganized by rule id, with the rule text otherwise unchanged, and the
veraPDF Consortium does not endorse pikepdf or its PDF/A validator. Linux
wheels also carry a software bill of materials at
`pikepdf-<version>.dist-info/sboms/auditwheel.cdx.json` (per the README; the
macOS wheel here has no `sboms` directory). No file named `*NOTICE*` exists
in any of the five locked macOS wheels inspected here (`rglob` over
`site-packages` found none). In particular, QPDF's upstream `NOTICE.md` is
**not** in pikepdf's wheel: `third-party-licenses/qpdf.txt` holds only the
Apache-2.0 license text (no QPDF copyright line and no sphlib text;
`rg -i 'sphlib|SAPHIR'` over the wheel's license directory finds nothing),
while `libqpdf` itself contains sphlib's sha2 functions (`nm -a` on
`pikepdf/.dylibs/libqpdf.30.4.4.dylib` lists `_sph_sha224`,
`_sph_sha224_init` and other `_sph_sha*` symbols). Redistributors must
therefore obtain QPDF's upstream `NOTICE.md` for the QPDF version they ship
and preserve its applicable notices as well — see "QPDF's upstream NOTICE.md
and the sphlib notice" below.

## Components inside the Pillow wheel

In the locked macOS arm64 wheel of Pillow 13.0.0 (read here on 2026-12-24),
`pillow-13.0.0.dist-info/licenses/LICENSE` is the single license file: it
holds MIT-CMU (copyright Secret Labs AB / Fredrik Lundh and contributors and
Jeffrey 'Alex' Clark and contributors) followed by the component terms, and
`PIL/.dylibs/` holds the bundled shared libraries (among them
`libfreetype.6.dylib` and `libjpeg.62.4.0.dylib`; `PIL/_imagingft*.so` links
`libfreetype.6.dylib` and `PIL/_imaging*.so` links `libjpeg.62.4.0.dylib`).
There is also a CycloneDX SBOM at
`pillow-13.0.0.dist-info/sboms/pillow-13.0.0.cdx.json`.

The component table below was read on 2026-12-23 from the wheels of Pillow
13.0.0 for the three supported platforms. Pillow 13.0.0 is this repository's
lock (`pillow>=13.0.0` allows newer releases):

| Component | License | Where |
| --- | --- | --- |
| Brotli, Little CMS | MIT | all platforms |
| bzip2 1.0.8 | bzip2 | inside FreeType in the Linux wheels |
| FreeType | FreeType License or GPL-2.0-or-later | all platforms |
| HarfBuzz | MIT-style ("Old MIT") | all platforms |
| libavif with AOM, dav1d and libyuv | BSD-2-Clause and BSD-3-Clause | all platforms |
| libjpeg-turbo | IJG, BSD-3-Clause and Zlib | all platforms |
| liblzma 5.8.4 | 0BSD; the text in Pillow's `LICENSE` is that of an older version, public domain | all platforms |
| libpng | PNG Reference Library License 2 | all platforms |
| libtiff | libtiff | all platforms |
| libwebp with libsharpyuv | BSD-3-Clause | all platforms |
| libxcb, libXau | X11, MIT-style | all platforms |
| OpenJPEG | BSD-2-Clause | all platforms |
| Raqm | MIT | all platforms, part of Pillow's own module |
| zlib-ng | Zlib | all platforms |
| Zstandard | BSD-3-Clause | a library of its own in the Linux wheels |

They also name libimagequant (GPL-3.0-or-later) and FriBiDi
(LGPL-2.1-or-later). Neither was in those wheels on 2026-12-23: no library of
either name was there, and `PIL.features.check()` gave False for both in the
three environments of the checks. Pillow would load a FriBiDi of the system
through a small file of its own, `fribidi-shim`, under Pillow's license.
Re-run `PIL.features.check()` on the Pillow wheel you ship.

## What the licenses ask of this project

For pdfacts itself: its Python code is under `LICENSE` (MIT), and its bundled
Adobe data carries the `APAFML` and `BSD-3-Clause` notices in
`src/pdfacts/backends/adobe_fonts.py` (reflected in `License-Expression`).
pdfacts's archives contain **none** of the runtime dependencies below — not
their code and not their binaries — and simply depending on pdfacts so that
each user installs dependencies from their package index is not
redistributing those dependency packages.

Whoever **redistributes** a product, wheel bundle, container image or
installer that includes any of these dependency packages or their binaries
takes on the duties for what they ship. Keep the files and meet the duties
below (each clause checked against the licence text named; inventory, not
legal advice).

### Files and notices to keep

Keep these from the versions you actually ship, unaltered and unabridged.
This list is conservative retention guidance: it keeps whole files where a
licence requires only some of their text. What each licence expressly requires
is stated in its section below.

- **pypdfium2 (including PDFium)**: the whole
  `pypdfium2-<version>.dist-info/licenses/` tree — at minimum all of
  `LICENSES/` (`Apache-2.0.txt`, `BSD-3-Clause.txt`, `CC-BY-4.0.txt`) and the
  `BUILD_LICENSES/` entries for PDFium and its libraries (`pdfium.txt`,
  `SHARED/Apache-2.0.txt`, `freetype.txt`, `libjpeg_turbo.ijg`,
  `libjpeg_turbo.md`, and the other `BUILD_LICENSES/` files for the
  components compiled into your platform's PDFium). Keeping the whole
  directory is simplest and avoids dropping a notice a build uses. Because
  `LICENSES/BSD-3-Clause.txt` is a `<year> <owner>` template, make sure the
  actual PDFium copyright and notice in `BUILD_LICENSES/pdfium.txt` reaches
  recipients.
- **pikepdf (including QPDF and its bundled libraries and data)**:
  `pikepdf-<version>.dist-info/licenses/LICENSE.txt` (MPL-2.0) and the whole
  `pikepdf-<version>.dist-info/licenses/third-party-licenses/` directory,
  which includes `qpdf.txt` (QPDF's Apache-2.0 license text),
  `libjpeg-turbo.txt` and `libjpeg-turbo-README.ijg.txt`,
  `CC-BY-4.0-veraPDF.txt`, `README.md`, `sRGB-icc-profile.txt`,
  `pdfminer.six.txt`, `hayro.txt`, `rust-std.txt`, and the OpenSSL/zlib/MSVC or GPL/GCC-exception texts
  for the platforms whose wheels you redistribute. Under Apache-2.0 §4(a)
  give recipients a copy of the Apache-2.0 license; under §4(c)–(d) retain
  copyright/patent/trademark/attribution notices from distributed derivative
  source and include readable attribution notices from a `NOTICE` file where
  the work includes one (no file named `NOTICE` is in the locked macOS wheels
  checked here; check the wheels you ship). **Also** obtain and preserve
  QPDF's upstream `NOTICE.md` for the version shipped (sphlib MIT notice and
  QPDF copyright below), which is not in the wheel.
- **Pillow**: the entire `pillow-<version>.dist-info/licenses/LICENSE`
  file (MIT-CMU and every bundled component's terms — MIT-CMU requires the
  copyright notice in all copies and both copyright and permission notices
  in supporting documentation, and the BSD/MIT/Zlib-like component terms in
  it ask for their notices in source and/or binary documentation).
- **lxml**: `lxml-<version>.dist-info/licenses/LICENSE.txt` (BSD-3-Clause)
  and `lxml-<version>.dist-info/licenses/LICENSES.txt` (all copyright and
  license notices and terms it prints for zlib, libxml2, libxslt and
  libexslt, the iconv license reference, and the lxml exceptions), plus the
  license notices inside `lxml/isoschematron/resources/` named by
  `LICENSES.txt`. Note that `LICENSES.txt` gives URLs instead of the full
  texts of PSF v2 (`https://docs.python.org/3/license.html`), Zlib
  (`https://www.zlib.net/zlib_license.html`) and LGPL 2.1
  (`https://www.gnu.org/licenses/old-licenses/lgpl-2.1.en.html`): supply
  those license texts with your distribution rather than relying on a URL
  alone (LGPL 2.1 §6 expressly requires supplying a copy of the license).
  Keep `lxml/_elementpath.py` with its Fredrik Lundh header, and include its
  ElementTree copyright and permission notices in your supporting
  documentation (section below): `LICENSES.txt` points to
  `doc/licenses/elementtree.txt` for that license, and `elementtree.txt` is
  **not** shipped in the wheel (no `elementtree.txt` anywhere in `lxml/` in
  the installed wheel; `_elementpath.py` carries the permission header).
  Also carry libxml2's file-specific copyright and permission notices for
  `dict.c` and `list.c` (next subsection after ElementTree below): `LICENSES.txt`
  expressly excludes those two files from its Veillard grant, so keeping
  `LICENSES.txt` alone does NOT supply their notices.
- **packaging**: `packaging-<version>.dist-info/licenses/LICENSE` together
  with `LICENSE.APACHE` or `LICENSE.BSD` (or keep all three).

### MPL-2.0 (pikepdf): source availability for binaries, notices and Larger Works

Checked against MPL-2.0 §§3.1–3.4 (`https://spdx.org/licenses/MPL-2.0.html`;
section numbers quoted as in that text and in `pikepdf` `LICENSE.txt`):

- Distributing pikepdf's compiled extension (`_core`, covered by pikepdf's
  MPL-2.0 notices; QPDF's own `libqpdf` is Apache-2.0 and covered below)
  **even unchanged** is distribution of Covered Software in Executable Form (§3.2). You must make Covered Software also
  available in Source Code Form (§3.1) and inform recipients of the
  executable form how they can obtain a copy of that Source Code Form by
  reasonable means in a timely manner, at a charge no more than the cost of
  distribution to the recipient (§3.2(a)). Inform recipients that the
  Source Code Form is governed by MPL-2.0 and how to obtain a copy of the
  license (§3.1).
- Covered Software means pikepdf's MPL-covered source files together with
  any modifications to them that you distribute: modifications you make to
  pikepdf's own MPL-covered files must be under MPL-2.0 and made available in
  Source Code Form on those terms (§3.1). Using pikepdf unchanged as a
  dependency and merely running it (or installing it per user) creates no
  such duty.
- MPL-2.0 §3.3 (`Distribution of a Larger Work`) allows combining Covered
  Software with other works into a Larger Work distributed under your own
  terms of choice, provided you comply with MPL-2.0 for the Covered
  Software. It does **not** require publishing your own separate or private
  application source code; the source-availability duty above covers the
  Covered Software, not your Larger Work as a whole.
- You may not remove or alter the substance of license notices (including
  copyright, patent, warranty-disclaimer and limitation-of-liability
  notices) in the Covered Software (§3.4).

### LGPL 2.1 (iconv bundled in lxml's binary wheels): license, source and relinking

lxml 6.2.1's `LICENSES.txt` lists binary-wheel bundled libraries and their
licenses: zlib (Zlib license), iconv (`LGPL 2.1`,
`https://www.gnu.org/licenses/old-licenses/lgpl-2.1.en.html`), libxml2 (MIT,
with `dict.c` and `list.c` carrying different copyright notices under a
similar license, as noted there), libxslt and libexslt (labelled MIT there;
the printed texts also carry a clause barring use of the named authors' or
contributors' names for advertising or promotion without authorization).
Keeping `LICENSES.txt` verbatim preserves all of those printed texts; also
supply the full Zlib and LGPL 2.1 texts as noted above.

Iconv on macOS is statically linked, not dynamically linked. Verified on the
locked macOS wheel here (`lxml/etree.cpython-313-darwin.so` and
`lxml/objectify.cpython-313-darwin.so`):

- `otool -L` on both `etree` and `objectify` lists only
  `/usr/lib/libSystem.B.dylib` (for both x86_64 and arm64 slices of `etree`) —
  no separate `libiconv` dylib is linked.
- `nm -g lxml/etree.cpython-313-darwin.so` shows defined symbols for iconv
  inside the extension, including `T _libiconv`, `T _libiconv_open`,
  `T _libiconv_close` and `D __libiconv_version`.

So whoever redistributes that lxml wheel distributes iconv in object code
inside an extension module and cannot rely on LGPL 2.1 §6(b)'s shared-library
mechanism. Under LGPL 2.1 sections 4 and 6 (section text verified against
SPDX `LGPL-2.1-only`, `https://spdx.org/licenses/LGPL-2.1-only.html`; lxml's
text says `LGPL 2.1` and links the URL above):

- Give prominent notice with each copy of the work that iconv (the Library)
  is used in it and that the Library and its use are covered by LGPL 2.1,
  and supply a copy of that license (§6). If the work displays copyright
  notices during execution, include iconv's copyright notice and a
  reference to the license copy there (§6). Do not state lxml's iconv as
  BSD-3-Clause or MIT: its license in `LICENSES.txt` is LGPL 2.1.
- The license terms under which you distribute the combined work must permit
  modification of the work for the customer's own use and reverse
  engineering for debugging such modifications (§6).
- Provide the source and relinking means under one of the mechanisms §6
  allows (and meet §4's object-code rule: accompany object/executable
  distribution of the Library with complete corresponding machine-readable
  source code on a medium customarily used for software interchange, or
  equivalent source access from the same designated place when distributing
  by offering access to copy):
  - §6(a): accompany with the complete corresponding machine-readable
    source code for iconv (including whatever changes were used) and, because
    this is an executable/extension linked with iconv, the complete
    machine-readable "work that uses the Library" as object code and/or
    source code, so the user can modify iconv and relink to produce a
    modified executable (excluding only major OS components normally
    distributed with the OS, per §6's special exception); or
  - §6(c): a written offer, valid for at least three years, to give those
    materials for no more than the cost of performing that distribution; or
  - §6(d): when distributing by offering access to copy from a designated
    place, offer equivalent access to copy the above materials from the same
    place; or
  - §6(e): verify the user has already received a copy of those materials or
    that you have already sent this user a copy.

lxml's own code is BSD-3-Clause (`LICENSE.txt`); libxml2's `dict.c` and `list.c`
carry their own file notices (section below) excluded from `LICENSES.txt`.
`difflib`-derived code and
newer CPython `xml.etree`-derived code are referenced to PSF v2 in
`LICENSES.txt` (supply PSF v2 text), and `lxml.cssselect`/`lxml.html` are BSD
as stated there. `_elementpath.py` carries its **own** ElementTree/Fredrik
Lundh header permission notice in the subsection below, separate from the
PSF v2 summary and from LGPL 2.1's source and relinking duties for iconv above
(those iconv duties apply to iconv and the combined work's relinking under
§6(a), not lxml's BSD code or your unrelated code).

### ElementTree permission notice in `lxml/_elementpath.py` (carried in the wheel)

Where the wheel carries it: inside the package source file `lxml/_elementpath.py`
in the wheel itself, header lines 19–50 (present in the locked lxml 6.2.1
wheel here; `lxml/_elementpath.cpython-313-darwin.so` is compiled from the
same module). Its copyright lines are line 19 `Copyright (c) 2003-2009 by
Fredrik Lundh.  All rights reserved.` (for `_elementpath.py`) and lines
25–27 `The ElementTree toolkit is` / `Copyright (c) 1999-2009 by Fredrik Lundh`.
Lines 19–49 of that header, with only the leading `# ` comment markers
removed, read verbatim:

```
Copyright (c) 2003-2009 by Fredrik Lundh.  All rights reserved.

fredrik@pythonware.com
http://www.pythonware.com

--------------------------------------------------------------------
The ElementTree toolkit is

Copyright (c) 1999-2009 by Fredrik Lundh

By obtaining, using, and/or copying this software and/or its
associated documentation, you agree that you have read, understood,
and will comply with the following terms and conditions:

Permission to use, copy, modify, and distribute this software and
its associated documentation for any purpose and without fee is
hereby granted, provided that the above copyright notice appears in
all copies, and that both that copyright notice and this permission
notice appear in supporting documentation, and that the name of
Secret Labs AB or the author not be used in advertising or publicity
pertaining to distribution of the software without specific, written
prior permission.

SECRET LABS AB AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH REGARD
TO THIS SOFTWARE, INCLUDING ALL IMPLIED WARRANTIES OF MERCHANT-
ABILITY AND FITNESS.  IN NO EVENT SHALL SECRET LABS AB OR THE AUTHOR
BE LIABLE FOR ANY SPECIAL, INDIRECT OR CONSEQUENTIAL DAMAGES OR ANY
DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS,
WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS
ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR PERFORMANCE
OF THIS SOFTWARE.
```

Duties that places on a redistributor (from that header's own words):
- Keep the copyrights (`Copyright (c) 2003-2009 by Fredrik Lundh` and
  `Copyright (c) 1999-2009 by Fredrik Lundh`): the header's permission
  paragraph requires `"the above copyright notice appears in all copies,
  and that both that copyright notice and this permission notice appear in
  supporting documentation"`. Keep the copyright notice in all copies and
  include both the copyright notice and the ElementTree permission notice in
  your product's supporting documentation — do not rely on lxml's
  `LICENSE.txt` (BSD-3-Clause) or `LICENSES.txt` (which points to an
  unshipped `elementtree.txt` and gives a PSF v2 URL) to carry them for you.
- Non-promotion condition from the same permission text (verbatim words):
  `"the name of Secret Labs AB or the author not be used in advertising or
  publicity pertaining to distribution of the software without specific,
  written prior permission"` — do not use the name of Secret Labs AB or the
  author in advertising or publicity pertaining to your distribution of the
  software without specific, written prior permission.
- Keep the warranty disclaimer from that header with the notice text (the
  `SECRET LABS AB AND THE AUTHOR DISCLAIMS ALL WARRANTIES...` paragraph in
  the block above).

Upstream reference for the same header lines:
`https://github.com/lxml/lxml/blob/lxml-6.2.1/src/lxml/_elementpath.py#L19-L48`.

### libxml2's `dict.c` and `list.c` file notices (linked into lxml's binary wheel, notices not in the wheel)

Verified on this machine's locked lxml 6.2.1 wheel (macOS arm64):
- lxml's `etree` links **libxml2 2.14.6**: `lxml.etree.LIBXML_COMPILED_VERSION`
  prints `(2, 14, 6)`. Both functions from the two files are in the binary:
  `nm -g` on `lxml/etree*.so` lists defined `T _xmlDictCreate` and `T _xmlListCreate`.
- lxml's `LICENSES.txt` expressly **excludes** them from the Veillard grant it
  prints — its own sentence (verbatim, line break joined) is:
  `"Except where otherwise noted in the source code (e.g. the files dict.c and list.c, which are covered by a similar licence but with different Copyright notices) all the files are:"`
- The wheel's `lxml-*.dist-info/licenses/*.txt` files supply **neither**
  header's copyright or permission text (`2003-2012 Daniel` and
  `2000 Gary Pennington` appear in none of them). Keeping `LICENSES.txt`
  therefore omits these two file-specific notices entirely.
- Where in the source these apply: in upstream `dict.c` at tag `v2.14.6`,
  `xmlDictCreate` is defined at line **265**, above the comment block at
  lines **458–463** (`"The code below was rewritten and
  is additionally licensed under the main license in file 'Copyright'"` at line
  460), so that later secondary licence block does not cover
  `xmlDictCreate` — the file-header licence below does. `xmlListCreate` is
  defined at `list.c` line **188**.

Where the notices come from (upstream GNOME/libxml2 at tag `v2.14.6`, matching
the linked `LIBXML_COMPILED_VERSION` here):
- `dict.c` lines **5–14**:
  `https://github.com/GNOME/libxml2/blob/v2.14.6/dict.c#L5-L14` (raw
  `https://raw.githubusercontent.com/GNOME/libxml2/v2.14.6/dict.c`). Fetched
  2026-12-24 via both raw URL and `gh api` (`ref=v2.14.6`), byte-identical;
  whole file 25565 bytes, SHA-256 `52cf71efecaf1854f77be151b0402f841df169f41860380f4bdc9b042c71f21d`.
- `list.c` lines **4–13**:
  `https://github.com/GNOME/libxml2/blob/v2.14.6/list.c#L4-L13` (raw
  `https://raw.githubusercontent.com/GNOME/libxml2/v2.14.6/list.c`). Fetched
  2026-12-24 via both raw URL and `gh api`, byte-identical; whole file
  15650 bytes, SHA-256 `3dcfd2c41f7490f687dd88e4000ccd82b60a64045ba9542fa71fb307ae34f198`.

Both headers below are quoted **byte for byte** from those exact numbered
source lines, removing only the C comment margin (` * ` before text, ` *` on a
blank comment line); punctuation (including `` ``AS IS'' ``), spacing and
capitalisation are unchanged:

`dict.c` lines 5–14 (verbatim text inside comment margin):
```text
Copyright (C) 2003-2012 Daniel Veillard.

Permission to use, copy, modify, and distribute this software for any
purpose with or without fee is hereby granted, provided that the above
copyright notice and this permission notice appear in all copies.

THIS SOFTWARE IS PROVIDED ``AS IS'' AND WITHOUT ANY EXPRESS OR IMPLIED
WARRANTIES, INCLUDING, WITHOUT LIMITATION, THE IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE. THE AUTHORS AND
CONTRIBUTORS ACCEPT NO RESPONSIBILITY IN ANY CONCEIVABLE MANNER.
```

`list.c` lines 4–13 (verbatim text inside comment margin):
```text
Copyright (C) 2000 Gary Pennington and Daniel Veillard.

Permission to use, copy, modify, and distribute this software for any
purpose with or without fee is hereby granted, provided that the above
copyright notice and this permission notice appear in all copies.

THIS SOFTWARE IS PROVIDED ``AS IS'' AND WITHOUT ANY EXPRESS OR IMPLIED
WARRANTIES, INCLUDING, WITHOUT LIMITATION, THE IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE. THE AUTHORS AND
CONTRIBUTORS ACCEPT NO RESPONSIBILITY IN ANY CONCEIVABLE MANNER.
```

Duty on someone redistributing lxml's binary wheel:
- Both headers state their permission condition verbatim:
  `"provided that the above copyright notice and this permission notice appear in all copies."`
  So carry **both the copyright notice and the permission notice in all copies**
  of lxml/libxml2 you redistribute — for binary redistribution include both
  copyright lines (`Copyright (C) 2003-2012 Daniel Veillard.` and
  `Copyright (C) 2000 Gary Pennington and Daniel Veillard.`), both permission
  notices and their disclaimers in the licence/notice files or documentation
  shipped with every copy of your product (and in source form of any source
  you ship). Neither header is in lxml's wheel licence files, so add them
  yourself to your redistributed third-party notices.
  The permission condition expressly requires the copyright notice and the
  permission notice; keeping the disclaimers with them is recommended, not
  required by that condition.
- Carry the headers matching the libxml2 version **actually linked** in the
  lxml wheel you ship (check `lxml.etree.LIBXML_COMPILED_VERSION`; here
  `(2, 14, 6)` = upstream `v2.14.6`, whose headers are quoted above; if a
  different libxml2 version is linked, obtain and carry `dict.c`/`list.c`
  headers from that libxml2 tag).
- These are dependency notices in lxml's linked libxml2 code; they do **not**
  change pdfacts's `License-Expression`.

### pypdfium2 / PDFium (BSD-3-Clause, Apache-2.0 and PDFium component notices)

- pypdfium2's own bindings are offered under BSD-3-Clause or Apache-2.0 (both
  texts in `LICENSES/`); keep copyright, conditions and disclaimer of the
  BSD-3-Clause option you choose (or comply with Apache-2.0).
- PDFium (`BUILD_LICENSES/pdfium.txt`) is BSD-3-Clause: retain the copyright
  notice (`Copyright 2014 The PDFium Authors`), conditions and disclaimer in
  source and binary redistributions (in binary documentation/materials for
  binary distribution), without implying Google Inc. or contributor
  endorsement beyond the text's terms. `pdfium.txt` also includes
  `BUILD_LICENSES/SHARED/Apache-2.0.txt`, so keep and supply that Apache-2.0
  text too.
- For every Apache-2.0 component redistributed (QPDF `libqpdf`, and any
  Apache-2.0 dependency kept from `LICENSES/`): meet §4(a)–(d)
  (`https://www.apache.org/licenses/LICENSE-2.0`, text verified against SPDX
  `Apache-2.0`): give recipients a copy of the Apache-2.0 license (§4(a));
  cause modified files to carry prominent notices stating that you changed
  them (§4(b)); retain all copyright, patent, trademark and attribution
  notices from the source form, except notices not pertaining to your
  distributed work (§4(c)); and include readable attribution notices from
  any `NOTICE` file included by the work (§4(d), see above).
- Also keep the `BUILD_LICENSES/` notices of the other libraries compiled
  into the PDFium binary you ship (abseil, agg23, ICU, Little CMS, zlib, etc.).

### QPDF's upstream `NOTICE.md` and the sphlib notice (notice in upstream `NOTICE.md`; code in the wheel's `libqpdf`)

Where it is and is not carried, verified on 2026-12-24 with the pikepdf wheel rechecked on 2027-01-01:
- In the pikepdf 10.21.0 wheel: `libqpdf` (`pikepdf/.dylibs/libqpdf.30.4.4.dylib`
  on macOS; `pikepdf.__libqpdf_version__` is `12.4.4`) contains sphlib 3.0's
  compiled sha2 code — `nm -a` lists defined `_sph_sha*` functions
  (`_sph_sha224`, `_sph_sha224_init`, `_sph_sha224_comp`, etc., 16 matching
  `_sph_sha` symbol lines). The wheel's licence folder carries QPDF's Apache
  text at `third-party-licenses/qpdf.txt`, which is only the Apache-2.0 text
  (no QPDF copyright line and no sphlib text; `rg -i 'sphlib|SAPHIR'` over the
  wheel's `.dist-info/licenses` finds nothing, and no file named `*NOTICE*`
  exists in the wheel).
- The sphlib copyright and permission notice is in QPDF's upstream `NOTICE.md`
  at tag `v12.4.4` (`https://github.com/qpdf/qpdf/blob/v12.4.4/NOTICE.md`; raw
  file `https://raw.githubusercontent.com/qpdf/qpdf/v12.4.4/NOTICE.md`) — not
  in the wheel. Fetched via both `gh api repos/qpdf/qpdf/contents/NOTICE.md?ref=v12.4.4`
  and the raw URL on 2026-12-24, byte-identical: 2,729 bytes, SHA-256
  `b207f65a9e5491195ded63b2941199b19a4d30148871f2742c88eae7bfc513a6`. It says
  `"The embedded sha2 code comes from sphlib 3.0"` (`http://www.saphir2.com/sphlib/`)
  and gives sphlib's license. Its first line is QPDF's copyright notice,
  verbatim:
  `qpdf is copyright (c) 2005-2021 Jay Berkenbilt, 2022-2026 Jay Berkenbilt and Manfred Holger`
  (`NOTICE.md` also notes Artistic-2.0 terms available for qpdf versions
  before 7 at your option, public-domain Rijndael files, and Artistic-2.0
  `qtest` in the qpdf source distribution — read the whole `NOTICE.md` of the
  QPDF version you ship for all applicable entries.)

The sphlib license block from that `NOTICE.md`, verbatim (two spaces after
`2007-2011` are in the original):

```
Copyright (c) 2007-2011  Projet RNRT SAPHIR

Permission is hereby granted, free of charge, to any person obtaining
a copy of this software and associated documentation files (the
"Software"), to deal in the Software without restriction, including
without limitation the rights to use, copy, modify, merge, publish,
distribute, sublicense, and/or sell copies of the Software, and to
permit persons to whom the Software is furnished to do so, subject to
the following conditions:

The above copyright notice and this permission notice shall be included
in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY
CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT,
TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE
SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
```

Duties on someone who redistributes a product containing `libqpdf`:
- Obtain and preserve the applicable upstream notices from QPDF's `NOTICE.md`
  for the QPDF version shipped (for pdfacts's pinned pikepdf 10.21.0 that is
  QPDF `12.4.4`, tag `v12.4.4` above) and give them to recipients with your
  binaries — including QPDF's copyright notice above and the sphlib
  copyright and permission notice above, in your product's third-party
  notices/documentation and other accompanying materials.
- sphlib's own MIT permission condition, verbatim:
  `"The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software."`
  So include its copyright notice on one line, with the two spaces after
  `2007-2011`:
  `Copyright (c) 2007-2011  Projet RNRT SAPHIR`
  — and the full permission notice above in all copies or substantial
  portions; for binary redistribution include both the copyright notice and
  the permission notice in the documentation and/or other materials supplied
  with the binaries, together with the `"AS IS"` warranty disclaimer above.
  Also keep QPDF's own copyright and Apache notices with the Apache-2.0
  conditions stated above.
- The separate sphlib MIT duty stands **on its own**, independent of
  Apache-2.0 §4(c)–(d): §4(c) is about copyright, patent, trademark and
  attribution notices in the Source form of Derivative Works you distribute,
  and §4(d) is about attribution notices in a `NOTICE` text file included by
  the Work. sphlib's MIT obligation comes from the bundled sphlib code itself,
  so it applies even though pikepdf's wheel carries no `NOTICE` file and omits
  sphlib's text.
- Scope: this is QPDF's dependency notice; it does **not** add sphlib or QPDF
  to pdfacts's own `License-Expression` (they are not in pdfacts's archives).

### FreeType and libjpeg-turbo / IJG conditions and acknowledgments

Where the wheels carry the texts:
- pypdfium2: `pypdfium2-<version>.dist-info/licenses/BUILD_LICENSES/libjpeg_turbo.ijg`
  (IJG `README.ijg` license) and `libjpeg_turbo.md` (libjpeg-turbo license
  roll-up and Modified (3-clause) BSD text), for PDFium's build in
  `pypdfium2_raw/libpdfium.dylib`.
- pikepdf: `pikepdf-<version>.dist-info/licenses/third-party-licenses/libjpeg-turbo.txt`
  (libjpeg-turbo license file with its own roll-up and Modified BSD text) and
  `libjpeg-turbo-README.ijg.txt` (IJG README), with the `libjpeg` shared library
  (`pikepdf/.dylibs/libjpeg.8.3.2.dylib` on macOS, linked by `libqpdf`).
- Pillow: `pillow-<version>.dist-info/licenses/LICENSE` contains a `LIBJPEG`
  IJG README section (line 937 here), but **no** libjpeg-turbo
  Modified (3-clause) BSD text and no `TurboJPEG` section: `Commander`,
  `Szathmáry` and `TurboJPEG` appear nowhere in Pillow 13.0.0's `LICENSE`
  (verified). Never take libjpeg-turbo's Modified BSD text from Pillow's
  `LICENSE` (see §2.2 below for where to get it). FreeType's notices are in
  Pillow's `LICENSE` too (see FreeType below).

Both `libjpeg_turbo.md` (pypdfium2) and `libjpeg-turbo.txt` (pikepdf) contain a
`Complying with the libjpeg-turbo Licenses` roll-up whose numbered sections
are **1** (modified source), **2** (binaries), **3** (advertising/publicity)
and **4** (no warranty/liability). Its preamble states verbatim in both files:

> This section provides a roll-up of the libjpeg-turbo licensing terms, to the
> best of our understanding.  This is not a license in and of itself.  It is
> intended solely for clarification.

Because of that, the roll-up text below is quoted verbatim from the wheel
files as their clarification of the underlying IJG, Modified BSD and zlib
licences, and the underlying IJG licence clauses are quoted from the `.ijg` /
`README.ijg` file itself.

**Binary redistribution conditions (roll-up section 2 and IJG licence clause (2))**

Roll-up section 2 preamble (verbatim from both wheels' roll-ups):

> 2.  If you are distributing only libjpeg-turbo binaries without the source, or
>     if you are distributing an application that statically links with
>     libjpeg-turbo, then:

It applies when you distribute only libjpeg-turbo binaries without source
**or** an application that statically links libjpeg-turbo. Its two duties:
- §2.1: your product documentation must include a message stating (roll-up
  text verbatim, line break joined):

  > This software is based in part on the work of the Independent JPEG Group.

  In the underlying IJG licence (`libjpeg_turbo.ijg` and
  `libjpeg-turbo-README.ijg.txt`), clause (2) is verbatim:

  > (2) If only executable code is distributed, then the accompanying
> documentation must state that "this software is based in part on the work of
> the Independent JPEG Group".

  Include that statement (those words `"this software is based in part on
  the work of the Independent JPEG Group"`) in your product documentation.
- §2.2: include the Modified BSD License text in your product documentation
  when the binary uses TurboJPEG — quote the two files' own wordings:
  - pypdfium2 `libjpeg_turbo.md` §2.2: `"If your binary distribution includes
    or uses the TurboJPEG API, then your product documentation must include
    the text of the Modified BSD License (see below.)"` (verbatim words, line
    break joined);
  - pikepdf `libjpeg-turbo.txt` §2.2: `"If your binary distribution includes
    or uses the TurboJPEG API or associated programs, cjpeg, or djpeg, then
    your product documentation must include the text of the Modified BSD
    License (see below.)"` (verbatim words, line break joined).
  When §2.2 applies, put the Modified (3-clause) BSD License text (copyright
  lines, conditions and disclaimer) in your product documentation, taken from
  the **applicable libjpeg-turbo release** matching the libjpeg-turbo build in
  your binary:
  - the release's upstream `LICENSE.md` at that release tag
    (`https://github.com/libjpeg-turbo/libjpeg-turbo` — for example
    `https://github.com/libjpeg-turbo/libjpeg-turbo/blob/3.2.0/LICENSE.md` for
    release 3.2.0; match the release tag to the binary you ship), or
  - the `The Modified (3-clause) BSD License` section printed in that wheel's
    own `libjpeg_turbo.md` (pypdfium2 `BUILD_LICENSES/`) or `libjpeg-turbo.txt`
    (pikepdf `third-party-licenses/`) — check the copyright lines in the file
    you use (the wheels' libjpeg-turbo licence files carry the
    Commander/Szathmáry notices).
  Do **not** source this Modified BSD text from Pillow's `LICENSE` (it carries
  only the IJG `LIBJPEG` notice, no Commander/Szathmáry Modified BSD text).
  Include the applicable libjpeg-turbo Modified BSD text in your product
  documentation whenever §2.2 applies.

**Advertising / publicity restriction (roll-up section 3, from IJG License
and Modified BSD clause 3)** — verbatim from both roll-ups:

> You cannot use the name of the IJG or The libjpeg-turbo Project or the
>     contributors thereof in advertising, publicity, etc.

Do not use the names of IJG, The libjpeg-turbo Project or their contributors
in your advertising, publicity, etc. The IJG README licence itself states
in `libjpeg_turbo.ijg` (verbatim, line break joined):

> Permission is NOT granted for the use of any IJG author's name or company name in advertising or publicity relating to this software or products derived from it.

IJG condition (1), quoted at the end of this list, applies to any distribution
of source code, modified or not. The roll-up's section 1 adds the following.

**Conditions that apply to MODIFIED SOURCE (roll-up section 1 — NOT a general
binary-only README duty)** — these apply only under section 1's condition
`"If you are distributing a modified version of the libjpeg-turbo source"`:
- §1.1 (verbatim): `"You cannot alter or remove any existing copyright or
  license notices from the source."`
- §1.2 (verbatim first sentence): `"You must add your own copyright notice to
  the header of each source file you modified, so others can tell that you
  modified that file."` (the next sentence allows, where no copyright header
  exists, simply adding a notice stating you modified the file).
- §1.3 (verbatim): `"You must include the IJG README file, and you must not
  alter any of the copyright or license text in that file."` — this README
  inclusion condition is item **1.3 under modified source**, not item 3
  (section 3 is the advertising restriction above). The underlying IJG
  licence's source condition (1) in `libjpeg_turbo.ijg` and
  `libjpeg-turbo-README.ijg.txt` is also verbatim:

  > (1) If any part of the source code for this software is distributed, then this
> README file must be included, with this copyright and no-warranty notice
> unaltered; and any additions, deletions, or changes to the original files
> must be clearly indicated in accompanying documentation.

**Required on executable-only distribution vs recommended retention**
- Required by IJG clause (2) on executable-only distributions: **only the
  documentation acknowledgment** — the accompanying documentation stating
  `"this software is based in part on the work of the Independent JPEG Group"`
  as quoted in clause (2) above — plus roll-up §2.2's Modified BSD text in product documentation **where §2.2
  applies** (see the §2.2 trigger wording above) and the no-advertising clause
  / roll-up §3 restriction below. The IJG copyright and no-warranty notice
  preservation requirement belongs to source clause **(1)** (and roll-up
  §1.3), **not** to executable-only clause (2); it is therefore kept in the
  recommended-retention bullet only.
- Recommended retention (recommended so full terms and attributions reach
  recipients — not a clause (2) condition): keep the libjpeg-turbo licence
  files of the applicable release/wheel unabridged with your distribution —
  `libjpeg_turbo.md` and `libjpeg_turbo.ijg` (pypdfium2 `BUILD_LICENSES/`),
  `libjpeg-turbo.txt` and `libjpeg-turbo-README.ijg.txt` (pikepdf
  `third-party-licenses/`), and/or the applicable upstream release's
  `LICENSE.md` — so recipients also receive the IJG copyright and no-warranty
  notice (`libjpeg_turbo.ijg` prints
  `This software is copyright (C) 1991-2020, Thomas G. Lane, Guido Vollbeding.`
  in the `.ijg` file here), the IJG README text as in clause (1), the Modified
  BSD notices from the applicable libjpeg-turbo release (not from Pillow's
  `LICENSE`), and zlib/PNG terms. Keeping Pillow's own full `LICENSE` alongside
  Pillow remains required by Pillow's MIT-CMU licence as stated in the Pillow
  section (just not as a source for libjpeg-turbo's Modified BSD text).

**Other IJG licence conditions (terms of the grant, separate from notices)** —
verbatim from `libjpeg_turbo.ijg` (pypdfium2) and `libjpeg-turbo-README.ijg.txt`
(pikepdf); both clauses below were verified word-for-word (line breaks joined)
in both of those files in their respective wheels:

- Clause **(3)** — permission granted on user's acceptance of responsibility
  and no liability (verbatim):

  > (3) Permission for use of this software is granted only if the user accepts
  > full responsibility for any undesirable consequences; the authors accept
  > NO LIABILITY for damages of any kind.

  Clause (3) is one of the `"subject to these conditions"` conditions of the
  permission grant, not a notice-retention clause and not clause (1) or (2):
  permission for use is granted only if the user accepts full responsibility
  for undesirable consequences and the authors accept no liability for
  damages. (Roll-up §4 likewise states the licence's no-warranty/no-liability
  text as a licence term, separate from notice retention.)

- **Commercial warranty and liability line** — verbatim (with the condition
  it places on commercial products, stated separately from notices):

  > We specifically permit and encourage the use of this software as the basis of
  > commercial products, provided that all warranty or liability claims are
  > assumed by the product vendor.

  This is a condition on the licence's permission to use the software as the
  basis of commercial products: commercial products are permitted, provided
  that **all warranty or liability claims are assumed by the product vendor**
  — the vendor, not the IJG authors, bears warranty and liability claims. It
  is a liability condition of commercial use, not an attribution notice.

- **FreeType** (`BUILD_LICENSES/freetype.txt`, and FreeType section in
  Pillow's `LICENSE`): section 2's binary condition requires that binary
  redistribution provide in the distribution documentation a disclaimer
  stating that the software is based in part on the work of the FreeType
  Team. The licence's credits section also states that use of FreeType code
  must be acknowledged in documentation and gives a preferred credit line
   (verbatim from `freetype.txt`, line break joined and two spaces after
`(www.freetype.org).` preserved):

  > Portions of this software are copyright © <year> The FreeType Project (www.freetype.org).  All rights reserved.

  `freetype.txt` stores `©` as Latin-1 byte `0xA9` (here written as UTF-8 `©`;
  Pillow's `LICENSE` writes `©` in UTF-8). For `<year>` use the copyright
  year from the FreeType version used: `freetype.txt` itself says `"Please
  replace <year> with the value from the FreeType version you actually use."`
  (so fill in the copyright year of that FreeType release, not a pdfacts or
  pypdfium2 version number). Keep `freetype.txt` (or Pillow's `LICENSE`) with
  your other license files as well. Verified applicable on macOS to
  `libpdfium.dylib` in pypdfium2 (`_FT_Init_FreeType` present) and Pillow's
  `PIL/.dylibs/libfreetype.6.dylib` (linked by `PIL/_imagingft*.so`).

### veraPDF rules (CC BY 4.0) and other pikepdf data

Redistributing pikepdf redistributes `pikepdf/pdfa/data/verapdf_rules.json`
(CC BY 4.0), `sRGB.icc` (Zlib) and `pdfminer.six`'s table (MIT). For veraPDF
under CC BY 4.0 section 3(a) (verified in `CC-BY-4.0-veraPDF.txt`):

- Retain the attribution information supplied: creator identification
  (veraPDF Consortium), copyright notice, notice referring to CC BY 4.0,
  notice referring to the warranty disclaimer, and the URI/hyperlink to the
  material (§3(a)(1)(A)); indicate that it was modified and retain the
  indication of previous modifications (§3(a)(1)(B)) — the XML-to-JSON and
  rule-id reorganization note in `CC-BY-4.0-veraPDF.txt` and
  `third-party-licenses/README.md` already gives this; and state it is
  licensed under CC BY 4.0 with the license text or its URI/hyperlink
  (`https://creativecommons.org/licenses/by/4.0/`, §3(a)(1)(C)). All of this
  is in `CC-BY-4.0-veraPDF.txt`, so keeping that file intact (and reachable
  to recipients) with the attribution header satisfies credit, link and
  changes. Do not imply endorsement by the veraPDF Consortium.

### packaging (Apache-2.0 OR BSD-2-Clause)

`packaging` 26.3's `licenses/LICENSE` states the software is made available
under the terms of *either* `LICENSE.APACHE` or `LICENSE.BSD` (recipient's
choice; verified text). Pick one license (or pass on both options) and comply
with it — Apache-2.0 §4 above, or BSD-2-Clause's requirement to retain the
copyright notice, conditions and disclaimer in source and binary
redistributions — keeping `LICENSE` and the license file(s) alongside.

## Development tools

pytest and ruff are used for development only and are not part of any
distributed package. numpy 2.5.3 and scipy 1.18.1, in the dependency
group `dev`, serve the M4b gate's rendering measurement
(`bench/gates/m4b.py`) only; they are not part of any distributed
package.

## Libraries the gates compare with

The dependency group `bench` installs these for the gates in `bench/gates/`;
`bench/gates/run.py` installs the group. They are not dependencies of the
package and are not part of any distributed package. The library, its tests
and the tools never import them. Licenses are read from the wheels' metadata
and license files (macOS arm64, read on 2026-10-05 for the original
versions and on 2026-12-23 for pypdf).

| Component | Version | License | Role |
| --- | --- | --- | --- |
| pypdf | 7.4.2 | BSD-3-Clause | a third-party reader and writer in the M5a gate |
| cryptography | 50.0.2 | Apache-2.0 or BSD-3-Clause | AES for pypdf |
| cffi | 2.1.1 | MIT-0 | dependency of cryptography, not on PyPy |
| pycparser | 3.0 | BSD-3-Clause | dependency of cffi, not on PyPy |
| PyMuPDF | 1.28.2 (MuPDF 1.28.2) | AGPL-3.0 or Artifex's commercial license | a third-party reader and writer in the M5a gate |

The cryptography wheel carries software bills of materials in
`cryptography-<version>.dist-info/sboms/`: the OpenSSL built into it, 4.0.3 in
the wheel read, and the Rust crates it is built from. The PyMuPDF wheel ships
MuPDF in libraries of its own and lists nothing that is built into them.

## Not allowed as a dependency

MuPDF and its bindings (PyMuPDF, MuPDF.js), Ghostscript, Poppler, iText and
borb are licensed under the AGPL or GPL. They are not dependencies of the
library. PyMuPDF is installed for comparison under `bench/` only, in the group
`bench` above.
