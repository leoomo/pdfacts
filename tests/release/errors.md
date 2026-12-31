| Error | Parent | Attributes | Raised when |
| --- | --- | --- | --- |
| `InputError` | `PdfactsError` | - | never directly |
| `EmptyInputError` | `InputError` | - | the input has 0 bytes |
| `NotPdfError` | `InputError` | - | there is no `%PDF-` in the first 1029 bytes |
| `DamagedFileError` | `InputError` | `detail` | there is a header, and the engine cannot load the file |
| `PasswordRequiredError` | `PdfactsError` | `password_was_given` | a password is needed, or the one given is wrong |
| `LimitError` | `PdfactsError` | `limit`, `allowed` | never directly |
| `LimitExceededError` | `LimitError` | `found` | a limit was exceeded |
| `LimitUncheckedError` | `LimitError` | `reason` | a limit was set and could not be checked |
| `RecoveryFailedError` | `PdfactsError` | `detail` | recovery did not produce a usable file |
| `NotEncryptedError` | `PdfactsError` | - | `decrypt()` was given a file both engines read as not encrypted |
| `DecryptionFailedError` | `PdfactsError` | `detail` | `decrypt()` refused the file, or its result failed a check |
| `FillFailedError` | `PdfactsError` | `detail` | a field fill is refused or fails verification |
| `FlattenFailedError` | `PdfactsError` | `detail` | form flattening is refused or fails verification |
| `UnsupportedError` | `PdfactsError` | `capability` | a feature was asked for that this version does not have; every capability of this version is available, so it does not occur |
| `ClosedError` | `PdfactsError` | - | a document or page was used after it was closed |
| `ConfigurationError` | `PdfactsError` | - | the runtime was configured with another font policy than the one it started with; there is one policy, so it does not occur |
| `EngineError` | `PdfactsError` | `engine`, `detail` | an engine failed in a way none of the above describes |

| Entry | Errors |
| --- | --- |
| `open()` | `TypeError` for `data` that is not `bytes`, a `password` that is not a string or None, `limits` that are not `Limits` or None; `ValueError` for a password holding a NUL or not writable as UTF-8; `EmptyInputError`, `NotPdfError`, `DamagedFileError`, `PasswordRequiredError`; `LimitExceededError` for `max_bytes`, `max_pages`, `max_objects`; `LimitUncheckedError` for `max_objects` and `max_forms_per_page` where they cannot be checked; `EngineError` otherwise, for example for a security handler PDFium does not support |
| `recover()` | the argument errors of `open()`; `EmptyInputError`, `NotPdfError`, `PasswordRequiredError`; `RecoveryFailedError` where QPDF cannot rebuild the file or the result fails a check, never `DamagedFileError`; `LimitExceededError` for `max_bytes`, `max_pages`, `max_objects`, `deadline_seconds`; `EngineError` |
| `decrypt()` | every error of `open()`, then `NotEncryptedError`, `DecryptionFailedError`, the errors of `pages[i]` for a page of the input, `LimitExceededError` for `deadline_seconds`, `max_items_per_page`, `max_render_pixels`, and `EngineError` |
| `EditSession(data, *, password=None)`, `add(operation)` | `TypeError` for non-bytes data, a positional password or another invalid call shape. `add` accepts `Rewrite`, `Decrypt`, `Fill` and `FlattenForms`, otherwise raises `TypeError`. |
| `EditSession.apply(*, limits=None)` | `TypeError` for invalid call shape or password or limits type, `ValueError` for invalid password content. Then `EmptyInputError`, `LimitExceededError` for `max_bytes`, or `NotPdfError` for a missing header. Flattening takes precedence over filling. Both form families retain opening, reading and limit errors. Conflicts, unsupported operations within the selected family and verification failures raise `FlattenFailedError` or `FillFailedError` respectively. Otherwise an empty or rewrite-only session has the errors of `recover()`, and decryption those of `decrypt()` plus rebuild errors when combined with `Rewrite` (see below). |
| `pages[i]`, iterating `Document.pages` | `TypeError` for an index that is not an `int`, a `bool` or a slice too; `IndexError` outside 0 to `page_count - 1`, a negative index too; `ClosedError`; `DamagedFileError` ("Damaged files"); `LimitExceededError` for `deadline_seconds` and `max_forms_per_page`; `LimitUncheckedError` for `max_forms_per_page`; `EngineError`. A page already given raises only `ClosedError`. Iteration stops at the first page that raises |
| `widgets()`, `annotations()`, `paths()`, `images()`, `glyphs()`, `words()`, `lines()` | `TypeError` where the first argument is no `Document`; the errors of `pages[i]`; `LimitExceededError` for `deadline_seconds`, also for a page already given, and for `max_items_per_page`; for `glyphs()`, `words()` and `lines()`, `ValueError` where `rules` is neither a `TextRules` nor one's value |
| `scripts()` | `TypeError` where the first argument is no `Document` or `max_script_bytes` no `int`; `ValueError` for a negative `max_script_bytes`; the errors of `inspect()` |
| `appearances()` | `TypeError` where the first argument is no `Document` or `max_bytes` no `int`; `ValueError` for a negative `max_bytes`; the errors of `pages[i]`; `LimitExceededError` for `deadline_seconds`, also for a page already given, and for `max_items_per_page`; `EngineError` |
| `fields()`, `inspect()` | `TypeError` where the argument is no `Document`; `ClosedError`; `LimitExceededError` for `deadline_seconds`; `EngineError` |
| `Page.render()` | `ClosedError`; `TypeError` for a scale that is not a number or a region that is not a `Rect`; `ValueError` for a scale that is not finite and above 0, a pixel format that is no `PixelFormat`, a region without area on the page, a page of more pixels than PDFium addresses at this scale, or less than a pixel left; `LimitExceededError` for `deadline_seconds` and `max_render_pixels`; `EngineError` |
| `Document.page_count`, `trailer_size`, `pages`, entering `with`; `Page.index`, `ref`, `geometry` | `ClosedError` |
| `Document.warnings` | `ClosedError`, `EngineError` |
| `Document.close()`, leaving `with` | `EngineError` where an engine fails to close; the document is closed all the same, and a further `close()` does nothing |
| `configure()` | `ValueError` for a name that is no `FontPolicy`; `ConfigurationError`, which does not occur in this version |
| `require()` | `ValueError` for a name that is no `Capability`; `UnsupportedError`, which does not occur in this version |
| `capabilities()`, `engine_info()` | none |
| `Limits`, `Rect` and the other facts, built by a caller | `TypeError` or `ValueError` for a value of the wrong type or range |
| `Matrix.apply()`, `apply_rect()`, `then()`, `inverse()` | `TypeError` for an argument of another type; `ValueError` where the result has a number beyond a float, and for `inverse()` where the determinant is 0 or beyond a float |
