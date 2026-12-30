"""Optional metadata in synthetic structure, outline and page walks."""

import io
import sys
from collections import Counter

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import stream
from test_static_structure_navigation import encode, headings, snapshot


@pytest.mark.parametrize("packed", [False, True])
def test_sparse_walks_do_not_fetch_missing_entries(monkeypatch, packed):
    # Other readers of these keys have their own rules for explicit nulls.
    # Limit the counter to these walks and their shared lookup helper.
    scopes = {
        "_StaticNavigation._obsolete": "/Parent",
        "_FlatTags._walk": "/Type",
        "_FlatTags._content_item": "/Pg",
        "_FlatContent.check": "/Type",
        "QpdfDocument.verify_flattened": "/Subtype",
    }
    missing = Counter()
    get = q.Object.get

    def trace(obj, key, *args):
        value = get(obj, key, *args)
        if key in ("/Type", "/Parent", "/Pg", "/Subtype") and key not in obj:
            caller = sys._getframe(1).f_code.co_qualname
            if caller == "_present_value":
                caller = sys._getframe(2).f_code.co_qualname
            scope = caller.split(".<locals>")[0]
            if scopes.get(scope) == key:
                missing[scope] += 1
        return value

    monkeypatch.setattr(q.Object, "get", trace)
    loss = snapshot(encode(headings(), packed)).static_loss
    assert loss.retained_bookmarks == 2 and loss.unlinked_widgets == 0
    assert not missing


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("decl", [b"", b"/Type /StructElem", b"/Type 40 0 R"])
def test_optional_element_type_keeps_the_same_bookmark_target(packed, decl):
    objects = headings()
    if b"40 0 R" in decl:
        objects[40] = b"/StructElem"
    objects[26] = objects[26].replace(b"/S /H1", decl + b" /S /H1")
    result = snapshot(encode(objects, packed))
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        first = copy.Root.Outlines.First.SE
        assert first.objgen == copy.Root.StructTreeRoot.K[0].objgen
        assert first.S == q.Name.H1
        assert ("/Type" in first) == bool(decl)
        if decl:
            assert first.Type == q.Name.StructElem


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("decl", [b"/Ty#70e /Other", b"/Type (StructElem)", b"/Type 40 0 R"])
def test_explicit_wrong_element_type_does_not_take_the_default(packed, decl):
    objects = headings()
    if b"40 0 R" in decl:
        objects[40] = b"/Other"
    objects[26] = objects[26].replace(b"/S /H1", decl + b" /S /H1")
    with pytest.raises(p.FlattenFailedError, match="ambiguous structure parent"):
        snapshot(encode(objects, packed))


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("kind", [b"/OCG", b"/OCMD"])
def test_optional_content_in_a_mark_is_still_refused(packed, kind):
    objects = headings()
    objects[4] = stream(b"/P << /MCID 0 /Type " + kind + b" >> BDC 0 0 20 20 re f EMC")
    with pytest.raises(p.FlattenFailedError, match="unsupported marked content"):
        snapshot(encode(objects, packed))
