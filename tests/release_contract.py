"""Rule 7 declarations. No import of the candidate or access to the fixture here."""

import dataclasses
import enum
import inspect
import types
import typing

REFS = {"PageRef", "AnnotationRef", "FieldRef", "ObjectRef", "GraphicRef", "GlyphRef"}
CALLERS = REFS | {
    "Limits",
    "Unknown",
    "Point",
    "Quad",
    "Rect",
    "Matrix",
    "Rewrite",
    "Decrypt",
    "EditSession",
    "Fill",
    "FlattenForms",
}
PROTOCOLS = {"__enter__", "__exit__", "__len__", "__iter__", "__getitem__"}


def _type(t):
    if t is Ellipsis:
        return "..."
    origin = typing.get_origin(t)
    if origin in (typing.Union, types.UnionType):
        return [_type(v) for v in typing.get_args(t)]
    if origin is not None:
        if origin.__name__ not in ("type", "Mapping", "tuple", "Iterator", "dict", "list"):
            raise ValueError(f"review unsupported generic {origin}")
        return {origin.__name__: [_type(v) for v in typing.get_args(t)]}
    if not isinstance(t, type) or t is typing.Any:
        raise ValueError(f"review unsupported annotation {t}")
    return t.__name__


def _default(value):
    if isinstance(value, enum.Enum):
        return {"enum": type(value).__name__, "name": value.name}
    if value is None or type(value) in (str, int, float, bool):
        return value
    raise ValueError(f"review unsupported default of type {type(value)}")


def _call(function, method=False):
    hints = typing.get_type_hints(function)
    params = []
    for i, p in enumerate(inspect.signature(function).parameters.values()):
        if method and not i:
            continue
        if p.kind in (p.VAR_KEYWORD, p.VAR_POSITIONAL):
            raise ValueError(f"review variadic parameter {p.name}")
        row = {"name": p.name, "kind": p.kind.name, "type": _type(hints[p.name])}
        if p.default is not p.empty:
            row["default"] = _default(p.default)
        params.append(row)
    return {"parameters": params, "returns": _type(hints["return"])}


def surface(exports):
    """One record per exported name, member or constructor."""
    rows = {}
    for name, value in exports.items():
        if not inspect.isclass(value):
            rows[name] = _call(value) if callable(value) else {"value": _type(type(value))}
            continue
        rows[name] = {"class": True}
        if issubclass(value, BaseException):
            rows[name]["errors"] = [
                base.__name__ for base in value.__mro__[1:] if issubclass(base, BaseException)
            ]
        if issubclass(value, enum.Enum):
            rows[name]["enum_base"] = value.__bases__[0].__name__
            for key, member in value.__members__.items():
                rows[name + "." + key] = {"enum": member.value}
        if name in CALLERS:
            rows[name + "()"] = _call(value.__init__, True)
        if dataclasses.is_dataclass(value):
            if value.__hash__ is not None:
                rows[name]["hashable"] = True
        if name in REFS:
            rows[name]["identity"] = sorted(f.name for f in dataclasses.fields(value) if f.compare)
            rows[name]["hash"] = sorted(
                f.name
                for f in dataclasses.fields(value)
                if (f.compare if f.hash is None else f.hash)
            )
        for key, t in typing.get_type_hints(value).items():
            if not key.startswith("_"):
                rows[name + "." + key] = {"returns": _type(t)}
        for key in {k for base in value.__mro__ for k in vars(base)}:
            if key.startswith("_") and key not in PROTOCOLS:
                continue
            member = inspect.getattr_static(value, key)
            if isinstance(member, property):
                rows[name + "." + key] = {
                    "returns": _type(typing.get_type_hints(member.fget)["return"])
                }
            elif inspect.isfunction(member):
                rows[name + "." + key] = _call(member, True)
    return rows


def _subset(a, b):
    if a == b or b == "object":
        return True
    if isinstance(a, list):
        return all(_subset(t, b) for t in a)
    if isinstance(b, list):
        return any(_subset(a, t) for t in b)
    if isinstance(a, dict) and isinstance(b, dict) and a.keys() == b.keys():
        key = next(iter(a))
        if key in ("tuple", "Iterator", "type", "Mapping"):
            left, right = a[key], b[key]
            if key == "Mapping" and left[0] != right[0]:
                return False
            return len(left) == len(right) and all(
                _subset(x, y) for x, y in zip(left, right, strict=True)
            )
    return False


def _parameters(old, new):
    """Every old positional slot and keyword stays usable, including omission."""
    by_name = {p["name"]: p for p in new}
    for i, p in enumerate(old):
        q = by_name.get(p["name"])
        if not q or not _subset(p["type"], q["type"]):
            return False
        if p["kind"] != "KEYWORD_ONLY" and (new[i] != q or q["kind"] == "KEYWORD_ONLY"):
            return False
        if p["kind"] != "POSITIONAL_ONLY" and q["kind"] == "POSITIONAL_ONLY":
            return False
        if "default" in p and (
            "default" not in q
            or type(p["default"]) is not type(q["default"])
            or p["default"] != q["default"]
        ):
            return False
    return all("default" in q or q["name"] in {p["name"] for p in old} for q in new)


def differences(old, new):
    problems = []
    for name, prior in old.items():
        now = new.get(name, {})
        for key, expected in prior.items():
            if key == "returns" and ("parameters" in prior) != ("parameters" in now):
                problems.append((name, "callable"))
            if key not in now:
                problems.append((name, key))
                continue
            actual = now[key]
            if key == "parameters":
                ok = _parameters(expected, actual)
            elif key == "returns":
                ok = _subset(actual, expected)
            elif key == "errors":
                ok = set(expected) <= set(actual)
            else:
                ok = type(expected) is type(actual) and expected == actual
            if not ok:
                problems.append((name, key))
    return problems
