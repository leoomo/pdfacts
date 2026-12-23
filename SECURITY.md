# Reporting a security problem

Report it through GitHub's private vulnerability reporting, on this
repository's [Security tab](https://github.com/leoomo/pdfacts/security).
Please do not open a public issue for it.

Say what you found with:

- the output of `pdfacts.engine_info()` — the engine versions the facts
  depend on;
- the file that shows the problem, or one built to show it;
- what happens, and what you expected instead.

## Reading files from untrusted sources

Both engines pdfacts builds on, PDFium and QPDF, are native code. A crafted
file can crash the process that reads it, and the memory errors below may
allow more than that. For files from untrusted sources:

- Read them in a process of their own, with few rights. A child process of the
  same user is no protection for that user's files, secrets and network.
- Limit its memory and its time from outside, and discard what an ended
  process had begun to give.
- Set `Limits`. None is set by default. They bound what pdfacts reads, but do
  not interrupt an engine that runs, do not contain a fault inside it, and do
  not bound the memory a page's content takes
  ([#212](https://github.com/leoomo/pdfacts/issues/212)).

The versions are pinned exactly, so a fix in an engine reaches an ordinary
installation only with a release of pdfacts. What is published about the
pinned versions, as of 2026-12-23:

### QPDF 12.4.1 (pikepdf 10.14.0)

The [advisories of QPDF](https://github.com/qpdf/qpdf/security/advisories),
checked against the way pdfacts calls it
([#198](https://github.com/leoomo/pdfacts/issues/198)). Those about parts for
which no call was found are left out.

| Advisory | Severity | What | Fixed in |
| --- | --- | --- | --- |
| [GHSA-m6gh-7c39-8qc3](https://github.com/qpdf/qpdf/security/advisories/GHSA-m6gh-7c39-8qc3) | critical | use after free when a damaged file is read with recovery disabled, which is how `open()` has QPDF read | 12.4.4 |
| [GHSA-8gqx-h23j-2xx8](https://github.com/qpdf/qpdf/security/advisories/GHSA-8gqx-h23j-2xx8) | high | use after free while object streams are read | 12.4.3 |
| [GHSA-3v42-h8mj-8q3h](https://github.com/qpdf/qpdf/security/advisories/GHSA-3v42-h8mj-8q3h) | high | stack overflow through streams that name one another as `/Length`; with pdfacts on macOS arm64, `glyphs()` with `TextRules.V2`, `inspect()` and `recover()` crashed (#198) | 12.4.4 |
| [GHSA-3pf6-p758-8f9x](https://github.com/qpdf/qpdf/security/advisories/GHSA-3pf6-p758-8f9x) | high | crash on an encrypted file, before a password is checked, where QPDF uses its native or the GnuTLS provider for cryptography | 12.4.4 |
| [GHSA-xx67-gh88-599v](https://github.com/qpdf/qpdf/security/advisories/GHSA-xx67-gh88-599v) | medium | read out of bounds while a stream with a PNG predictor is decoded | 12.4.3 |

The other four were not reproduced here. QPDF 12.4.2, in pikepdf 10.18.6, the
newest release, is within the affected range of all five.

### PDFium 153.0.7999.0 (pypdfium2 5.13.0)

PDFium's vulnerabilities are published with Chrome's releases. Since the
pinned build, 16 that name PDFium have been
([list](https://github.com/leoomo/pdfacts/issues/199)), from CVE-2026-87585 of
2026-09-09 to CVE-2026-153142 of 2026-12-16. Chrome rates ten of them high;
two are named for Windows only. Which of them the pinned build has, and which
pdfacts can reach, has not been determined. pypdfium2 5.16.0 has PDFium
build 8216, whose history holds the original of every change on PDFium's
release branches for Chrome 153 to 159, up to 159.0.8154.107;
[#199](https://github.com/leoomo/pdfacts/issues/199) follows the upgrade.
