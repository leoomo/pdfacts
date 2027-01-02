# Architecture

The package layout below is what exists. What is planned is in "Planned
features and the rules they rely on".

## Layers

```text
callers
   |
public interface      pdfacts/__init__.py: every name a caller may use
   |
feature packages      text, graphics, annotation, metadata, navigation, forms, inspection, overlay, edit
core                  open, the document and its pages, rendering, geometry,
                      object references, errors, limits, runtime
   |
backend protocols     one protocol per capability
   |
backend modules       pdfium (what needs interpretation)
                      qpdf   (file structure, content-stream tokens)
```

Dependencies point downwards. Core never imports a feature package.

## The two engines

| Engine | Responsible for |
| --- | --- |
| PDFium | what needs interpretation: text positions of `TextRules.V1` (M4a), paths, rendering |
| QPDF | file structure: objects, dictionaries, streams, rewrite, decryption; the tokens of content streams used for `TextRules.V2` (M4b) and `TextRules.V3` (M5b) |

A value that is written directly in a dictionary may be read through QPDF:
object numbers, `UserUnit`, the field tree.

pdfacts interprets content streams itself, on QPDF's tokens, where a fact
needs what PDFium's interface does not give. There are two such places:
- the colour state that confirms a path's pattern colour ("Paths and
  images" in [conventions.md](conventions.md));
- from M4b, the text of `TextRules.V2`, whose glyphs include the white space
  that PDFium's text interface leaves out. `TextRules.V3` (M5b, #142)
  uses the same glyphs apart from the line-dependent `hyphen` flag.
  The text probe of M4b in
  [ROADMAP.md](../ROADMAP.md) decided this on 2026-10-07.

Every document is opened by both engines. They are checked against each other
at run time, and a value that depends on a failed check is unknown. The checks
are listed under "Object identity" in [conventions.md](conventions.md). The
glyphs of `TextRules.V2` are checked against PDFium's characters on the
corpus at the gate of M4b, not at run time. On 2026-10-07, reading both took
1.93 times the reference engine's median time on a sample of 21 corpus
files, and the gate allows 1.5.

## Package layout

```text
src/pdfacts/
  core/         document     open(), Document, Page, rendering; how a feature
                             package reaches the engines (FeatureAccess)
                runtime      the start of the engines, the font policy, the lock
                engines      engine_info(): which engines this process runs on
                geometry, refs, strings, values, bitmap, text_rules
                             the types facts are made of
                font_programs  character encoding and font preparation for both writers
                errors, limits, capabilities
                decryption, recovery
                             a file written anew by QPDF, and what is said of it
                written      what a value written in the file is as a fact
                made         facts made without the checks of a constructor
  backends/     protocols    what the engines are asked, one protocol per capability
                pdfium       PDFium, through pypdfium2
                qpdf         QPDF, through pikepdf; the walk of a content stream
                static_xref  cross-reference rows and save history for static copies
                truetype     caller-supplied fonts and optional subsetting
                content_text the text state of a content stream
                fonts        widths and code maps, with Adobe's data in adobe_fonts
                closing      closes what the documents of the engines hold
  text/         glyphs, layout, angles, reader
  graphics/     paths, images, reader
  annotation/   model, reader, appearances
  metadata/     document information, dates and XMP comparison
  navigation/   destinations, links, bookmarks and page labels
  forms/        model, reader
                edit/        fill planning, text, choices and flattening
  inspection/   report, active_content, scripts
  overlay/      plan marks, text and images, verify through paths(), glyphs() and images()
  edit/         session, page edits and verification
```

In 0.4.0, `edit/session.py` dispatches form
operations to `forms/edit/`. That package plans changes and verifies the
reopened copy. The QPDF adapter owns the mutable PDF objects and uses
`static_xref` to check save history. FeatureAccess reads caller-supplied
fonts through `truetype`, which also checks the saved font for the adapter.
Neither helper imports a PDF engine.

## Rules that keep new features additive

These seven rules are fixed now so that adding a feature later means adding a
package, not changing existing interfaces.

### 1. Everything is addressable

Every fact that corresponds to a PDF object carries a reference: page index,
kind, index within the page and, when it can be obtained, the object number.
Changing one particular annotation later requires pointing at it exactly.
Adding references afterwards would change every fact type.

### 2. Annotation is the base type

`Annotation` holds what all annotations share. `Widget` is a subtype that links
to a form field. Comments, links and form widgets are the same kind of object
in the file.

### 3. Reading and writing are separate

Facts are immutable. A change is expressed as an operation. An edit session
collects operations and applies them in one step. Write features can therefore
be added one at a time without touching the read model.

### 4. Writes are verified

After applying, the session reopens the result and checks every operation
against its expected outcome. A write that went wrong is found immediately.

### 5. Backends are split by capability

Feature packages depend on protocols such as text reader, annotation reader or
writer, never on an engine. Replacing or adding an engine does not touch
feature code.

### 6. One package per feature

Core does not import features. Adding annotations does not touch text or forms.

### 7. Structures only grow

The version of the package is the version of its facts' structures; they carry
none of their own. From 1.0 on, a caller may rely on this until the next major
version:

- every name in `pdfacts.__all__`, and the public attributes and methods of
  these classes;
- the parameters of the functions and constructors: their names, their
  defaults, and their order where they can be given by position;
- the values of the enumerations, and the strings a function accepts in their
  place;
- the classes of the errors, what they derive from, and their attributes, and
  which error a function raises for which condition, as the table "Errors" in
  [conventions.md](conventions.md) says. Another class for the same condition
  breaks callers unless it derives from the class raised before;
- the type annotations as promises in both directions: a parameter may come to
  accept more, and a result may come to give less, but a parameter that accepts
  less or a result that can give more breaks callers;
- facts and references are equal where their fields are, and hash by the same
  fields: one that can be a key of a dictionary stays one. The number a hash
  gives is no promise. An `Unknown`'s detail is one of the fields, and its text
  may change: compare reasons;
- what a fact means: its unit, its space, when it is None and when it is
  `Unknown`, as [conventions.md](conventions.md) says.

A minor version may:

- add a name, a parameter with a default, a field with a default, a member of an
  enumeration, a reason of `Unknown`, a limit that is off by default, and an
  error class, either for a newly introduced condition, such as a new limit
  that is off by default, or derived from the class raised before. A caller
  that tells members or reasons apart needs a case for those it does not know. A
  field added to a reference takes no part in its equality or its hash, so that
  a stored reference equals the one read again where the older fields do;
- give a value where an `Unknown` stood;
- correct a value that was wrong, or replace it with `Unknown` where the
  annotation of that value already allows an `Unknown`;
- raise an engine's version, which can change facts. The changelog says which
  engine, and what changed on the corpora of the project;
- raise the oldest Python or the oldest system, where the wheels of an engine
  or the end of that Python's support make it necessary.

A patch version corrects and adds nothing. An upgrade of an engine for a fault
in its security may come in one, with the same notes.

A rule set of `TextRules` is held more strictly: it never makes words and lines
otherwise from the same glyphs. Other rules are a new member.

Not covered:

- modules, names that are not in `pdfacts.__all__`, and whatever else begins
  with an underscore; `__version__` is in `__all__` and is covered;
- the texts of messages, warnings and details, and `repr()`;
- the cause and context of an error, and what the frames of its traceback
  hold;
- pickles carried from one version to another;
- the constructors of what only pdfacts makes, to which a field without a
  default may be added: all facts and results, and the handles `Document`,
  `Pages` and `Page`, which `open()` gives. Callers make `Limits`, the operations
  and the `EditSession`, the geometry (`Point`, `Rect`, `Quad`, `Matrix`), and
  what they stored of references (`PageRef`, `AnnotationRef`, `FieldRef`,
  `ObjectRef`, `GraphicRef`, `GlyphRef`, and an `Unknown` in one);
- the constructors of the error classes, which pdfacts raises and callers
  catch: a parameter without a default may be added, and `PdfactsError` and
  `LimitError` may stop accepting attributes that the table "Errors" in
  [conventions.md](conventions.md) does not list. The classes, what
  they derive from, their documented attributes, and which error a function
  raises for which condition are covered, as above.

A name that is to go is deprecated first: for at least one minor version it
keeps working and warns with `DeprecationWarning`, and the changelog says so
under "Deprecated"; it goes in the next major version, under "Removed". The
same holds for a string a function accepts and for a member of an
enumeration.

This rule takes effect with version 1.0. Before that, the interface may change
in ways that break callers, and every such change is recorded in
[CHANGELOG.md](../CHANGELOG.md).

## How much of this exists at each milestone

A milestone builds only the parts of the skeleton that its own features call.

| Part | Arrives with | First caller |
| --- | --- | --- |
| runtime, page references, protocols for geometry, rendering and object access | M1 | open, page geometry, rendering |
| widget references | M2 | form reader |
| references for other annotations | M5b | annotation reader |
| content-stream interpretation for text, on QPDF's tokens: the walk of the content in `backends/qpdf.py`, the text state in `backends/content_text.py`, the fonts in `backends/fonts.py` with Adobe's data in `backends/adobe_fonts.py` | M4b | `glyphs()` with `TextRules.V2` (F2); `words()` and `lines()` with it (F3) |
| edit session | M5b | rewrite and decrypt, which exist as plain functions from M5a on; form filling and flattening use the `FormWriter` protocol since 0.4.0 |

Version 0.4.0 includes form filling and flattening. They write a separate
copy and refuse signed inputs. The [M5b design note](design/form-filling.md)
records the original proposal.

The [static flattening audit](design/static-flattening.md)
traces a form copy through planning, writing, reopening and offline
verification. It identifies which checks share a reader.

## Saving

The document layer delegates form writes and verification to the QPDF
backend through `FormWriter` in `backends/protocols.py`. Its
`incremental_save` flag is false. A form edit rewrites the whole file
into a new copy. Reopen it for new references. Incremental saving remains
future work.

Page placement also rewrites the whole file. Through `PageWriter`, the
QPDF backend checks the graphics state stack and fingerprints the expected
content and resources. The overlay package checks that fingerprint on
reopening and compares paths, glyphs and images through the public readers.
Pillow checks the image header and decodes the input in the overlay
package. The QPDF backend writes image XObjects and checks their saved
bytes and soft masks against the plan.
The page and form writers share font preparation, encoding and the
QPDF code that constructs embedded fonts.

## Planned features and the rules they rely on

| Feature | Reading | Writing | Relies on |
| --- | --- | --- | --- |
| Annotations | widgets in M2, common properties of the others in M5b, subtype details later | add, change, remove, build appearance | references, edit session, writer protocol |
| Form filling and flattening | M2 | set value, build appearance, embed fonts in 0.4.0 | references, edit session, QPDF |
| Merge, split, rotate pages | M1 | page operations | edit session |
| Outlines, links, attachments, metadata | new reader packages | new operations | object backend |
| Placing content | page geometry, paths, glyphs and images | add marks, text and images in streams around existing content | edit session, PageWriter in the QPDF backend |
| Redaction, watermarks | content-stream interpretation, which exists for text | content-stream rewriting | a protocol of its own in `backends/` |
| Signatures | read signature fields | no signing; incremental save keeps existing signatures | incremental save |

## Process-wide constraints

PDFium is initialized once per process, its font configuration is process-wide,
and it must not be called from several threads at once. The runtime therefore
allows one font policy per process and serializes calls. Callers that need
isolation between documents should use separate processes.

**Threads.** Any number of threads may read a document, the same document as
well. One engine call runs at a time, under a lock of the process, so threads
make reading no faster; processes do. When `close()` runs while another thread
reads, that read gives its result, or `ClosedError` where it still had to ask
an engine. An `EditSession` belongs to one thread. Join the threads that read
before the process ends: at its end the binding of PDFium frees PDFium's memory
without asking for the lock.

**In the middle of a call.** Python can run a signal handler, a finalizer or a
method of an object an engine is reading in the middle of an engine call of the
same thread, which the lock does not keep out. Such code is not to use pdfacts,
and not to fork.

**Processes.** Send the bytes to another process and open them there; a document
cannot be sent. `spawn` and `forkserver` are the start methods to use. After a
`fork` the child may open files of its own: the fork waits until no other thread
is in an engine, so that the child does not find the lock held. A document
opened before the fork is not to be used in the child. On macOS Python itself
warns against `fork`, whose child may crash in a library of the system.

## Enforcement

`tools/check_architecture.py` checks three rules on every test run:

| Rule | Where | Meaning |
| --- | --- | --- |
| engine-boundary | `src/pdfacts/` | pypdfium2 only in `backends/pdfium.py`, pikepdf only in `backends/qpdf.py` |
| forbidden | `src/pdfacts/`, `tests/`, `tools/` | MuPDF bindings are never imported; `bench/` is not checked |
| core-isolation | `src/pdfacts/` | `pdfacts.core` does not import feature packages |

Tests and tools may import the engines. A directory that the tool should check
and cannot find is an error, not a pass.

An abstraction is added only when a feature uses it. The rules above do not
justify code that nothing calls.
