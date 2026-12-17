"""Scene declarations and a read-only projection of one run's object attributes."""
from __future__ import annotations

import ast
import html
import json
import keyword


INPUT = {"source": "input"}
DERIVED = {"source": "derived"}
INFIX = {
    "□ equals □": "=", "□ is less than □": "<", "□ plus □": "+",
    "□ minus □": "−", "□ times □": "×", "□ divided by □": "/",
}


def reference(name, field):
    return {"$ref": f"{name}.{field}"}


def display_value(value):
    """Render term structure without turning ordinary strings into references."""
    if isinstance(value, dict) and "$ref" in value:
        return value["$ref"]
    if isinstance(value, dict) and "$op" in value:
        def operand(x):
            text = display_value(x)
            return f"({text})" if isinstance(x, dict) and "$op" in x else text

        left, right = value["args"]
        return f"{operand(left)} {INFIX[value['$op']]} {operand(right)}"
    return json.dumps(value, ensure_ascii=False)


def is_input(body):
    return isinstance(body, ast.Call) and isinstance(body.func, ast.Name) and body.func.id == "input"


def fields(record):
    if not isinstance(record, dict):
        raise ValueError("Expected an object with a kind and named attributes")
    return [key for key in record if key != "kind"]


def complete_scene(scene):
    """A sparse record may omit input fields declared by another instance of its kind."""
    if not isinstance(scene, dict):
        raise ValueError("A scene must be a record of named objects")
    defaults = {}
    for name, record in scene.items():
        if not isinstance(record, dict) or not isinstance(record.get("kind"), str) or not record["kind"]:
            raise ValueError(f"Declare a kind for {name}")
        defaults.setdefault(record["kind"], {}).update(
            {field: None for field in fields(record) if record[field] != DERIVED}
        )
    return {name: {**defaults[record["kind"]], **record} for name, record in scene.items()}


def validate_scene(scene, definitions):
    """Check the declared interface without asking for or evaluating any value."""
    kinds = {}
    attributes = set()
    for name, record in scene.items():
        if (not name.isascii() or not name.isidentifier() or keyword.iskeyword(name)
                or name in definitions or name in ("R", "input")):
            raise ValueError(f"Invalid or conflicting object name {name!r}")
        kind = record["kind"]
        names = set(fields(record))
        if kinds.setdefault(kind, names) != names:
            raise ValueError(f"Inconsistent attributes for kind {kind}")
        for field in fields(record):
            value = record[field]
            if field not in definitions or len(definitions[field][0]) != 1:
                raise ValueError(f"{name}.{field} needs a one-argument dictionary entry")
            entries = definitions[field][1]
            if value not in (None, INPUT, DERIVED) and type(value) not in (str, int, float, bool):
                raise ValueError(f"Expected a scalar, null, input() or derived() for {name}.{field}")
            expects_input = value != DERIVED
            if any(is_input(body) != expects_input for body in entries.values()):
                raise ValueError(f"Source of {name}.{field} conflicts with the dictionary")
            attributes.add(field)
    return attributes


def given_values(scene):
    """Only facts explicitly supplied by the scene can answer an input request."""
    return {f'{field}("{name}")': record[field]
            for name, record in scene.items() for field in fields(record)
            if record[field] not in (None, INPUT, DERIVED)}


def unknown_values(scene):
    return {f'{field}("{name}")': reference(name, field)
            for name, record in scene.items() for field in fields(record)
            if record[field] is None}


def sheet_rows(scene, name, events):
    """One row per declared attribute, even when it was never demanded."""
    record = complete_scene(scene)[name]
    observed = {e[2]: e[3] for e in events if e[0] == "attribute" and e[1] == name}
    for field in fields(record):
        initial = record[field]
        value = observed.get(field, None if initial in (INPUT, DERIVED) else initial)
        if initial is None:
            value = observed.get(field, reference(name, field))
            source = "Symbolic" if value == reference(name, field) else "Entered"
        elif initial == INPUT:
            source = "Entered" if field in observed else "Input required"
        elif initial == DERIVED:
            source = "Derived" if field in observed else "Not evaluated"
            if isinstance(value, dict) and ("$ref" in value or "$op" in value):
                source = "Derived (symbolic)"
        else:
            source = "Given"
        yield field, value, source


def render_sheets(scene, names, events):
    """Produce Markdown from the final run without evaluating more dictionary entries."""
    lines = ["# Object sheets", ""]
    for name in names:
        kind = html.escape(scene[name]["kind"])
        lines.extend([f"## {name} ({kind})", "", "| Attribute | Value | Source |",
                      "| --- | --- | --- |"])
        for field, value, source in sheet_rows(scene, name, events):
            display = "—" if value is None else display_value(value)
            display = html.escape(display, quote=False).replace("|", "&#124;")
            lines.append(f"| {field} | {display} | {source} |")
        lines.append("")
    return "\n".join(lines)
