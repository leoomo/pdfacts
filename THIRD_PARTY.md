# Third-party components

pdfacts is a pure Python package. It bundles no third-party code and no
binaries; it bundles data extracted from two sets of Adobe's files, listed
under "Bundled data". The components below are installed as dependencies.
Anyone who distributes a product or image containing them has to carry their
notices.

License identifiers are taken from the metadata and license files of the
wheels named here (macOS arm64, read on 2026-09-27 for the original versions
and re-read on 2026-12-24 for pypdfium2, pikepdf, Pillow, lxml and packaging
from this repository's locked environment; for pypdfium2, Pillow and pikepdf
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
| Core 14 AFM files (`Core14_AFMs.zip`, Adobe) | as published, SHA-256 of each file in `tools/adobe_fonts.py` | APAFML: Adobe's notice in their ReadMe (MustRead.html): use, copy and distribute, with or without modification, keeping the copyright notices and this notice, modifications noted | each font's name, Ascender, Descender and FontBBox; each glyph's name, width and code |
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
Redistributors must keep that module and its docstring intact (note that
Python's `-OO` flag strips docstrings at compile time; ship the source or
unstripped bytecode) so the Adobe notices travel with the data.

## Runtime dependencies

pdfacts pins only its two engines' Python packages in `pyproject.toml`:
`pypdfium2==5.16.0` and `pikepdf==10.19.0`. Their bundled engine builds come
with those wheels: PDFium `161.0.8216.0` (`pypdfium2.PDFIUM_INFO` reads
`161.0.8216.0@sourcebuild-toolchained` in the locked wheel) and QPDF `12.4.4`
(`pikepdf.__libqpdf_version__`).

Every other version in this table is **only the lock of this repository**
(`uv.lock`), not a version pdfacts pins for its users:

- pdfacts declares `pillow>=13.0.0` (a minimum, not an exact pin).
- pikepdf 10.19.0's wheel metadata declares `Pillow>=10.0.1`, `lxml>=4.8` and
  `packaging` (no version bound on `packaging`). `lxml` and `packaging` are
  dependencies of pikepdf, not direct dependencies in pdfacts's
  `pyproject.toml`.
- `uv.lock` here locks Pillow `13.0.0`, lxml `6.1.3` and packaging `26.3`.
  A wheel install outside this repository resolves current releases: on
  2026-12-24 PyPI's latest versions (queried from `https://pypi.org/pypi/<pkg>/json`)
  were lxml `6.2.1`, packaging `26.4` and Pillow `13.0.0`. So a fresh install
  gets lxml 6.2.1 and packaging 26.4, not 6.1.3 and 26.3. The licence
  descriptions for lxml and packaging below are read from the locked wheels
  named here; read the metadata and licence files of whatever version your
  product actually resolves.

| Component | Version | Version source | License | Role |
| --- | --- | --- | --- | --- |
| pypdfium2 | 5.16.0 | pinned by pdfacts (`pyproject.toml`) | Apache-2.0 or BSD-3-Clause (wheel `License` field: `BSD-3-Clause, Apache-2.0, dependency licenses`) | binding to PDFium |
| PDFium | 161.0.8216.0 (`sourcebuild-toolchained` build of pypdfium2, without V8 and XFA) | built into pinned pypdfium2 | BSD-3-Clause (see `pypdfium2-5.16.0.dist-info/licenses/BUILD_LICENSES/pdfium.txt`, which also includes Apache-2.0 by reference) | engine |
| pikepdf | 10.19.0 | pinned by pdfacts (`pyproject.toml`) | MPL-2.0 (`License-Expression`) | binding to QPDF |
| QPDF | 12.4.4 | built into pinned pikepdf | Apache-2.0 | engine (`libqpdf` shared library) |
| Pillow | 13.0.0 | uv.lock only (`pyproject.toml` requires `pillow>=13.0.0`) | MIT-CMU (`License-Expression`) | dependency of pikepdf, also required by pdfacts at that minimum version |
| lxml | 6.1.3 | uv.lock only (pikepdf requires `lxml>=4.8`; wheel `License` field `BSD-3-Clause`) | BSD-3-Clause, with the exceptions in `LICENSES.txt` (below) | dependency of pikepdf |
| packaging | 26.3 | uv.lock only (pikepdf requires `packaging`) | Apache-2.0 OR BSD-2-Clause (`License-Expression`, dual choice) | dependency of pikepdf |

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
`pikepdf-10.19.0.dist-info/licenses/third-party-licenses/` and MPL-2.0 at
`pikepdf-10.19.0.dist-info/licenses/LICENSE.txt`. According to that README
(read on 2026-12-24 from pikepdf 10.19.0, and cross-checked against the files
in the macOS wheel here):

| Component | License | Where |
| --- | --- | --- |
| QPDF (`libqpdf`, version 12.4.4 in `pikepdf.__libqpdf_version__`) | Apache-2.0 | all platforms, a shared library (`pikepdf/.dylibs/libqpdf.30.4.4.dylib` on macOS, linked by `_core`); text `third-party-licenses/qpdf.txt` |
| libjpeg-turbo | IJG, BSD-3-Clause and Zlib | all platforms (on macOS `pikepdf/.dylibs/libjpeg.8.3.2.dylib`, linked by `libqpdf.30.4.4.dylib`; statically inside `qpdf30.dll` on Windows); texts `libjpeg-turbo.txt` and `libjpeg-turbo-README.ijg.txt` |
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
`site-packages` found none); re-check the wheels you ship for `NOTICE`.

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

Keep these from the versions you actually ship, unaltered and unabridged:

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
  `pdfminer.six.txt`, and the OpenSSL/zlib/MSVC or GPL/GCC-exception texts
  for the platforms whose wheels you redistribute. Under Apache-2.0 §4(a)
  and §4(d): give recipients a copy of the Apache-2.0 license and, if a
  build includes a `NOTICE` text file, include a readable copy of the
  attribution notices in it (none is present in the locked macOS wheels
  checked here; check the wheels you ship).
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

lxml 6.1.3's `LICENSES.txt` lists binary-wheel bundled libraries and their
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

lxml's own code is BSD-3-Clause (`LICENSE.txt`); ElementTree/`_elementpath.py`
and `difflib`-derived code and `lxml.cssselect`/`lxml.html` notices in
`LICENSES.txt` fall under PSF v2 or BSD as stated there. LGPL 2.1's source
and relinking duties above are for iconv (and the combined work's relinking
under §6(a)), not for lxml's BSD code or your unrelated code.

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

### FreeType and libjpeg-turbo / IJG acknowledgments (where binaries carry them)

These two are documentation statements, not just license files to drop in
`licenses/`: put them in your product's documentation or third-party
notices wherever you redistribute binaries containing FreeType or
libjpeg-turbo (verified applicable on macOS to `libpdfium.dylib` in pypdfium2,
`PIL/.dylibs/libfreetype.6.dylib` and `libjpeg.62.4.0.dylib` in Pillow, and
`pikepdf/.dylibs/libjpeg.8.3.2.dylib` in pikepdf):

- **IJG** (text in `libjpeg_turbo.ijg` / `libjpeg-turbo-README.ijg.txt` and
  Pillow's `LICENSE`): condition (2) requires that when only executable code
  is distributed, the accompanying documentation state verbatim:
  `"this software is based in part on the work of the Independent JPEG Group"`.
  Keep the IJG copyright (`Copyright (C) 1991-2020, Thomas G. Lane, Guido
  Vollbeding`) and no-warranty notice (`libjpeg_turbo.md` item 3 also states
  the IJG README text accompanies distribution unaltered; shipping
  `libjpeg_turbo.ijg` / `libjpeg-turbo-README.ijg.txt` or Pillow's full
  `LICENSE` keeps it).
- **libjpeg-turbo beyond IJG** (`libjpeg_turbo.md`): if the binary includes
  or uses the TurboJPEG API, product documentation must also include the
  Modified (3-clause) BSD License text (in `libjpeg_turbo.md`); zlib terms
  apply to SIMD source under the IJG licence's umbrella as that file
  describes. `libjpeg-turbo.txt` in pikepdf carries the BSD/Zlib texts.
- **FreeType** (`BUILD_LICENSES/freetype.txt`, and FreeType section in
  Pillow's `LICENSE`): section 2's binary condition requires that binary
  redistribution provide in the distribution documentation a disclaimer
  stating that the software is based in part on the work of the FreeType
  Team. The licence's credits section also states that use of FreeType code
  must be acknowledged in documentation and gives a preferred credit line
  (`Portions of this software are copyright © <year> The FreeType Project
  (www.freetype.org). All rights reserved.`, with `<year>` replaced by the
  FreeType version used). Keep `freetype.txt` (or Pillow's `LICENSE`) with
  your other license files as well.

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
