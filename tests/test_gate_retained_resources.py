"""Reopened resource ownership on synthetic pages with and without placements."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build
from test_flatten_forms import _objects
from test_flatten_static import form
from test_gate_static_acceptance import gate
from test_static_hairline import mixed
from test_static_navigation import article, article_pdf


def clone_stream(doc, old):
    clone = doc.make_stream(old.read_raw_bytes())
    for key, value in old.items():
        if key != "/Length":
            clone[key] = value
    return clone


def changed(result, change):
    with q.open(
        io.BytesIO(result.data), inherit_page_attributes=False, attempt_recovery=False
    ) as doc:
        change(doc)
        output = io.BytesIO()
        doc.save(output, compress_streams=False, stream_decode_level=q.StreamDecodeLevel.none)
    return replace(result, data=output.getvalue())


@pytest.mark.parametrize("mode", ["strict", "compatible", "static"])
@pytest.mark.parametrize("fault", ["extra", "removed", "split", "swapped", "group"])
def test_original_inherited_graph_includes_unused_names_and_sharing(mode, fault):
    data = build(_objects(), 1)
    result = p.EditSession(data).add(p.FlattenForms(mode=mode)).apply()
    gate.verify_placements(data, result)

    def change(doc):
        page, other = doc.pages
        names = page.Resources.XObject
        assert names.Inner.objgen == names.PdfactsW0.objgen == other.Resources.XObject.Inner.objgen
        if fault == "extra":
            names.PdfactsW77 = names.Inner
        elif fault == "removed":
            del names.Inner
        elif fault == "split":
            # Keep both aliases intact within each page. Only the cross-page edge changes.
            names.Inner = names.PdfactsW0 = clone_stream(doc, names.Inner)
        elif fault == "swapped":
            names.PdfactsW0 = names.PdfactsW1
        else:
            page.obj.Group = q.Dictionary(S=q.Name.Transparency, CS=q.Name.DeviceRGB)

    with pytest.raises(gate.VerificationError, match="resource"):
        gate.verify_placements(data, changed(result, change))


def test_page_without_placements_keeps_its_own_resources():
    data = article_pdf(article())
    result = p.EditSession(data).add(p.FlattenForms(mode="static")).apply()
    gate.verify_placements(data, result)

    def change(doc):
        doc.pages[1].Resources.Font = q.Dictionary()

    with pytest.raises(gate.VerificationError, match="resource"):
        gate.verify_placements(data, changed(result, change))


def test_layer_does_not_replace_other_properties():
    objects = mixed(screen=True)
    objects[3] = objects[3].replace(
        b"/Resources << >>", b"/Resources << /Properties << /Old << /Lang (en) >> >> >>"
    )
    data = build(objects, 1)
    result = p.EditSession(data).add(p.FlattenForms(mode="static")).apply()
    gate.verify_placements(data, result)

    def change(doc):
        doc.pages[0].Resources.Properties.Old.Lang = "fr"

    with pytest.raises(gate.VerificationError, match="resource"):
        gate.verify_placements(data, changed(result, change))


def test_original_name_cannot_double_as_new_placement_even_for_the_same_form():
    objects = form(False)
    objects[3] = objects[3].replace(
        b"/Resources << >>", b"/Resources << /XObject << /PdfactsW0 7 0 R >> >>"
    )
    data = build(objects, 1)
    result = p.EditSession(data).add(p.FlattenForms(mode="static")).apply()
    gate.verify_placements(data, result)

    def collision(doc):
        page = doc.pages[0]
        names = page.Resources.XObject
        assert names.PdfactsW0.objgen == names.PdfactsW1.objgen
        del names.PdfactsW1
        suffix = page.Contents[-1]
        suffix.write(suffix.read_bytes().replace(b"/PdfactsW1 Do", b"/PdfactsW0 Do"))

    with pytest.raises(gate.VerificationError, match="resource"):
        gate.verify_placements(data, changed(result, collision))


def test_shared_contents_cannot_be_split_across_pages_even_with_identical_bytes():
    data = build(_objects(), 1)
    result = p.EditSession(data).add(p.FlattenForms()).apply()

    def split(doc):
        page, other = doc.pages
        original = page.Contents[1]
        assert original.objgen == other.Contents[1].objgen
        page.Contents[1] = doc.make_stream(original.read_raw_bytes())

    with pytest.raises(gate.VerificationError, match="original page content"):
        gate.verify_placements(data, changed(result, split))


def test_saved_form_remains_shared_with_the_original_resources():
    objects = form(False)
    objects[3] = objects[3].replace(
        b"/Resources << >>", b"/Resources << /XObject << /Original 7 0 R >> >>"
    )
    data = build(objects, 1)
    result = p.EditSession(data).add(p.FlattenForms(mode="static")).apply()
    gate.verify_placements(data, result)

    def split(doc):
        names = doc.pages[0].Resources.XObject
        assert names.Original.objgen == names.PdfactsW0.objgen
        names.Original = clone_stream(doc, names.Original)

    with pytest.raises(gate.VerificationError, match="resource"):
        gate.verify_placements(data, changed(result, split))
