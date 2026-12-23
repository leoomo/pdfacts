# Architecture

Status: design; M5b is done. The package layout below is the target, not
a list of what exists.

## Layers

```text
callers
   |
public interface      open / Page / facts / forms / inspect / edit session
   |
feature packages      text, graphics, annotations, forms, inspection, edit, render
core                  geometry, object references, errors, limits,
                      capabilities, runtime, digest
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
| PDFium | what needs interpretation: text positions of `TextRules.V1` (M4b), paths, rendering |
| QPDF | file structure: objects, dictionaries, streams, rewrite, decryption; the tokens of content streams |

A value that is written directly in a dictionary may be read through QPDF:
object numbers, `UserUnit`, the field tree.

pdfacts interprets content streams itself, on QPDF's tokens, where a fact
needs what PDFium's interface does not give. There are two such places:
- the colour state that confirms a path's pattern colour ("Paths and
  images" in [conventions.md](conventions.md));
- from M4b, the text of `TextRules.V2`, whose glyphs include the white space
  that PDFium's text interface leaves out. The text probe of M4b in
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
  core/          document, geometry, refs, errors, limits,
                 capabilities, runtime, digest, engines
  backends/      protocols, pdfium, qpdf
  text/          angles, glyphs, layout, reader
  graphics/      paths, images, reader
  annotations/   model, reader            later: ops, appearance
  forms/         model, reader            later: fill
  inspection/    report, active_content
  edit/          session, operations
  render/
  content/       content-stream tokens and graphics state
```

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
none of their own. A minor version may add fields to a fact and members to an
enum, so a caller that matches every member of an enum needs a case for the
others. Removing a field or a member, renaming one, or changing a field's type
or a member's value needs a major version. This holds for the facts pdfacts
gives; a caller that builds a fact itself may have to change where a field is
added.

A name that is to go is deprecated first: for at least one minor version it
keeps working and warns with `DeprecationWarning`, and the CHANGELOG says so;
it goes in the next major version.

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
| writer protocol, edit session | M5b | rewrite and decrypt, which exist as plain functions from M5a on |

Form filling is the feature the skeleton is measured against. It needs
appearance generation, font embedding and, for signed files, incremental
saving, which makes it the hardest of the planned write features. A one-page
note that shows how it can be added by adding modules only is written in M5b:
[docs/design/form-filling.md](design/form-filling.md).

## Saving

A write backend declares whether it supports incremental saving. QPDF rewrites
the whole file. PDFium can save incrementally. A signed file keeps its
signature only with an incremental save, so callers must be able to ask.

## Planned features and the rules they rely on

| Feature | Reading | Writing | Relies on |
| --- | --- | --- | --- |
| Annotations | widgets in M2, common properties of the others in M5b, subtype details later | add, change, remove, build appearance | references, edit session, writer protocol |
| Form filling and flattening | M2 | set value, build appearance, embed fonts | same |
| Merge, split, rotate pages | M1 | page operations | edit session |
| Outlines, links, attachments, metadata | new reader packages | new operations | object backend |
| Redaction, watermarks | content-stream interpretation | content-stream rewriting | `content/` |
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
