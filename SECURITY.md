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
file can end the process that reads it and, for the use-after-free
advisories below, do worse than that. The limits `Limits` offers bound what
pdfacts reads; they do not contain a fault inside an engine. Read files from
untrusted sources in a process of their own, with limits on its memory and
its time.

The pinned engines have these published vulnerabilities, as of 2026-12-23:

| Advisory | Kind | Severity | Affected QPDF | Fixed in |
| --- | --- | --- | --- | --- |
| [GHSA-m6gh-7c39-8qc3](https://github.com/qpdf/qpdf/security/advisories/GHSA-m6gh-7c39-8qc3) | heap use-after-free, a damaged file read with recovery disabled — how `open()` reads every file | critical | 12.3.0 to 12.4.3 | 12.4.4 |
| [GHSA-8gqx-h23j-2xx8](https://github.com/qpdf/qpdf/security/advisories/GHSA-8gqx-h23j-2xx8) | use-after-free, reading object streams | high | up to 12.4.2 | 12.4.3 |
| [GHSA-3v42-h8mj-8q3h](https://github.com/qpdf/qpdf/security/advisories/GHSA-3v42-h8mj-8q3h) | stack overflow, chained stream `/Length` references — reproduced through pdfacts: `open()` returns, `glyphs(rules=V2)`, `inspect()` and `recover()` end the process with a segmentation fault | high | up to 12.4.3 | 12.4.4 |
| [GHSA-3pf6-p758-8f9x](https://github.com/qpdf/qpdf/security/advisories/GHSA-3pf6-p758-8f9x) | crash on an encrypted file, before a password is checked | high | up to 12.4.3 | 12.4.4 |
| [GHSA-xx67-gh88-599v](https://github.com/qpdf/qpdf/security/advisories/GHSA-xx67-gh88-599v) | read out of bounds, decoding a stream with a PNG predictor | medium | 12.4.0 to 12.4.2 | 12.4.3 |

The pinned pikepdf 10.14.0 carries QPDF 12.4.1, which all five reach. No
released wheel of pikepdf carries a QPDF that fixes them yet (pikepdf
10.18.6 of 2026-12-23 carries 12.4.2); [#198](https://github.com/leoomo/pdfacts/issues/198)
follows the upgrade. The other four advisories were not reproduced here.
