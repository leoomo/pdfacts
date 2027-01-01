# Reporting a security problem

Report it through GitHub's private vulnerability reporting, on this
repository's [Security tab](https://github.com/leoomo/pdfacts/security).
Please do not open a public issue for it.

Say what you found with:

- the output of `pdfacts.engine_info()` — the engine versions the facts
  depend on;
- the file that shows the problem, or one built to show it;
- what happens, and what you expected instead.

## Supported versions

Fixes go into the newest release only. A fix is not backported to an older
minor or major version: a caller who pins an older version upgrades to the
newest release to get it. Before 1.0, each 0.x release replaces the one before
it. From 1.0 on, the newest minor version of the newest major version is
supported; the changelog says what an upgrade changes.

## Reading files from untrusted sources

Both engines pdfacts builds on, PDFium and QPDF, are native code. A crafted
file can crash the process that reads it, and the memory errors below may
allow more than that. For files from untrusted sources:

- Read them in a process of their own, with few rights. A child process of the
  same user is no protection for that user's files, secrets and network.
- Limit its memory and its time from outside, and discard what an ended
  process had begun to give.
- Set `Limits`. None is set by default. They bound what pdfacts reads, but do
  not interrupt an engine that runs and do not contain a fault inside it.
  Decoded content bytes of a page are bounded only where
  `max_content_bytes_per_page` is set
  ([#213](https://github.com/leoomo/pdfacts/issues/213)): then QPDF sizes
  counted content streams before PDFium loads the page and refuses a page
  past the limit, where it can determine their size (undetermined sizes
  refuse the page with `LimitUncheckedError`). Even with it set, streams
  whose size fits are still parsed into whole arrays by QPDF (about 130
  bytes per array content byte, within what the limit allows), ASCIIHex and
  ASCII85 data are decoded whole before sizing (ASCII85 can grow fourfold,
  as `z` does), and images, fonts, other streams and object streams decoded
  at `open()` are not bounded by it. With the setting unset, there is no
  general decoded page-content budget. The separate byte budgets for scripts
  and appearance data still apply to those calls. An outer memory and time
  bound on the process remains necessary for every setting.

The versions are pinned exactly, so a fix in an engine reaches an ordinary
installation only with a release of pdfacts. What is published about the
pinned versions; each section gives the date of its check:

### QPDF 12.4.4 (pikepdf 10.21.0)

None of the [advisories of QPDF](https://github.com/qpdf/qpdf/security/advisories)
concerns 12.4.4 (as of 2027-01-01), the version in pikepdf's wheels. A pikepdf
built from source uses the QPDF it finds: `pdfacts.engine_info()` says which.

On 2027-01-01 we also checked [pikepdf’s advisories](https://github.com/pikepdf/pikepdf/security/advisories).
Four published on 2026-12-30 cover the previous pin, 10.19.0.
Version 10.20.1 fixes a use-after-free in attachment, form and name-tree
helpers (GHSA-292m-fjqq-p7m2) and two issues in `pikepdf.sanitize`
(GHSA-2783-7cgh-ff6r and GHSA-5p4h-hm46-vp4p). Version 10.21.0 fixes
GHSA-f22x-5qjr-fxwg in `PdfImage` extraction with Pillow before 12.3.0.
These paths are not reachable through pdfacts as far as checked. The backend
reads raw PDF objects and calls none of those APIs.

The 10.21.0 wheels also bring a native JBIG2 decoder (hayro-jbig2, written in
Rust) that QPDF can select when a stream is decoded at the specialized level,
for example while it parses page content or writes document metadata. The
check above does not cover that decoder. On 2027-01-01 neither OSV nor the
RustSec database listed an advisory for hayro-jbig2 0.5.0 or hayro-ccitt 0.6.0.

The releases 0.1.0 and 0.2.0 of pdfacts have QPDF 12.4.1, which five of them
concern in the way pdfacts calls QPDF; the worst is
[GHSA-m6gh-7c39-8qc3](https://github.com/qpdf/qpdf/security/advisories/GHSA-m6gh-7c39-8qc3),
critical, a use after free when a damaged file is read with recovery disabled,
as `open()` has QPDF read. The five are listed in
[#198](https://github.com/leoomo/pdfacts/issues/198). Do not read files from
untrusted sources with those versions.

### PDFium 161.0.8216.0 (pypdfium2 5.16.0)

PDFium's vulnerabilities are published with Chrome's releases. The pinned
build, 8216, holds in its history the original of every change on PDFium's
release branches for Chrome 153 to 159, up to 159.0.8154.107. The 16
vulnerabilities published from 2026-09-09 (CVE-2026-87585) to 2026-12-16
(CVE-2026-153142) that name PDFium are listed in
[#199](https://github.com/leoomo/pdfacts/issues/199). None is known here that
was published since and names PDFium (as of 2026-12-23).

### Pillow

pikepdf depends on Pillow, and pdfacts requires Pillow 13.0.0 or later as a
floor under that dependency. pdfacts imports Pillow only when preparing
a `PlaceImage` operation. Importing pdfacts alone does not load Pillow.
Reading a constructed page that draws an image through `Page.render()`,
`images()` and `inspect()` loaded no Pillow module in the 2026-12-24 check.
[GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)
(CVE-2026-137940, medium) concerns `ImageMath` in Pillow up to 13.0.0, and the advisory lists no
patched version as of 2026-12-24. Neither pdfacts nor pikepdf calls
`ImageMath`. A caller that uses Pillow itself is concerned by its own use.
