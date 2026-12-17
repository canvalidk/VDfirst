"""Compile a tiny first-order expression language to stock Jsonnet, in two ways."""
from __future__ import annotations

import argparse
import ast
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from derivation import build_record, explain
from object_sheets import (complete_scene, display_value, fields, given_values, is_input,
                           render_sheets, unknown_values, validate_scene)

HERE = Path(__file__).resolve().parent
LOCAL_VM = HERE.parent / ".tools" / "jsonnet-0.22.0" / "jsonnet.exe"
HEADER = re.compile(r"([a-zA-Z_]\w*)(?:\[(\w+)\])?(?:\(([^()]*)\))?\s*(:=|=)\s*(.+)", re.ASCII)
OPS = {
    ast.Add: ("+", "□ plus □"),
    ast.Sub: ("-", "□ minus □"),
    ast.Mult: ("*", "□ times □"),
    ast.Div: ("/", "□ divided by □"),
    ast.Eq: ("==", "□ equals □"),
    ast.Lt: ("<", "□ is less than □"),
}
IF = "if □ then □ otherwise □"


def literal(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def residue_call(body, names, definitions):
    """Turn a := body into one R call. Only declared names create holes."""
    operands = []

    def replace(match):
        name, arguments = match.groups()
        if arguments is not None and name in definitions:
            # Each explicit call occupies one hole, including all its arguments.
            operand = ast.parse(match.group(), mode="eval").body
        elif name in names and arguments is None:
            operand = ast.Name(id=name, ctx=ast.Load())
        elif name in definitions and not definitions[name][0] and arguments is None:
            operand = ast.Call(func=ast.Name(id=name, ctx=ast.Load()), args=[], keywords=[])
        else:
            return name
        operand.wording = match.group()
        operands.append(operand)
        return "□"

    text = re.sub(r"\b([A-Za-z_]\w*)\b(?:\(([^()]*)\))?", replace, body)
    return ast.Call(func=ast.Name(id="R", ctx=ast.Load()),
                    args=[ast.Constant(value=text), *operands], keywords=[])


def parse(source, catalog=None):
    """Index all definitions before resolving calls, including mutual recursion."""
    definitions = {}
    for line_no, line in enumerate(source.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = HEADER.fullmatch(line)
        if not match:
            raise ValueError(f"Bad entry on line {line_no}")
        word, label, raw, syntax, body = match.groups()
        # A bare headword uses dictionary wording, with input() as a declaration.
        if raw is None and syntax == "=" and not re.fullmatch(r"input\(\s*\)", body):
            syntax = ":="
        raw = raw or ""
        names = [s.strip() for s in raw.split(",")] if raw.strip() else []
        if word in ("R", "input") or len(set(names)) != len(names) or any(
            not n.isascii() or not n.isidentifier() for n in names
        ):
            raise ValueError(f"Invalid signature on line {line_no}")
        formals, entries = definitions.setdefault(word, (names, {}))
        label = label or "only"
        if names != formals or label in entries:
            raise ValueError(f"Conflicting signature or duplicate label on line {line_no}")
        if catalog is not None:
            catalog.setdefault(word, {})[label] = dict(
                line=line_no, entry=line, parameters=names, body=body, syntax=syntax)
        entries[label] = body if syntax == ":=" else ast.parse(body, mode="eval").body
    for names, entries in definitions.values():
        for label, body in entries.items():
            if isinstance(body, str):
                entries[label] = residue_call(body, names, definitions)
                entries[label].wording = body
    return definitions


def compile_program(source, questions, choices, *, mode="vd", trace=False, reader="reader.libsonnet",
                    scene=None, present=False, record=False):
    """Compile calls and reductions. The host binds, suspends, shares and evaluates."""
    if mode not in ("native", "vd"):
        raise ValueError("Expected native or vd")
    vd = mode == "vd"
    if present and not vd:
        raise ValueError("Presenting residues requires VD mode")
    if record and not vd:
        raise ValueError("Derivation records require VD mode")
    catalog = {} if record else None
    definitions = parse(source, catalog)
    trace = trace or record
    addressed = present or record
    scene = {} if scene is None else complete_scene(scene)
    attributes = validate_scene(scene, definitions)
    symbols = {name: f"f_{name}" for name in definitions}
    bindings = []
    has_inputs = False
    if vd:
        bindings.append(f"reader = (import {literal(str(reader))})({literal(choices)})")
        if addressed:
            bindings.append('frame = "root"')
        if present:
            if not trace:
                bindings.append("event(info, v) = v")
            bindings.append('R(at, text, holes) = (import "R.libsonnet")(text, holes, '
                            '(import "present.libsonnet")(at, vdInputs, event))')
        else:
            bindings.append('R(text, holes=[]) = (import "R.libsonnet")(text, holes, reader)')
    if trace:
        bindings.extend([
            # Force the trace before v. Go Jsonnet evaluates both std.trace arguments.
            'event(info, v) = if std.trace("VD " + std.toString(info), null) == null then v else error "trace"',
            'finish(site, v) = event(["return", site, v], v)',
        ])
    if record:
        # Opening a step only logs syntax. Its argument thunks remain suspended.
        bindings.append('step(at, info, v) = event(["start", at, info], event(["end", at, v], v))')
        if scene:
            bindings.append('field(at, obj, name) = event(["link", at, obj + "." + name], objects[obj][name])')

    def observe(info, value):
        return f"event({info}, {value})" if trace else value

    def arguments(args, address):
        # Repeated and recursive calls at the same source site need independent replies.
        return ", ".join(filter(None, [address if addressed else "", args]))

    def spelling(node):
        return node.wording if hasattr(node, "wording") else ast.unparse(node)

    def emit(node, scope, site):
        address = f"frame + {literal('/' + site)}"
        def step(kind, code, **details):
            if not record:
                return code
            info = literal(dict(kind=kind, expression=spelling(node), **details))
            if kind == "parameter":
                info += " + { scope: frame }"
            return f"step({address}, {info}, {code})"

        def child(sub, index):
            subsite = f"{site}/{index}"
            code = emit(sub, scope, subsite)
            return observe(literal(["need", subsite]), code)

        if isinstance(node, ast.Constant) and type(node.value) in (bool, int, str):
            return step("literal", literal(node.value))
        if isinstance(node, ast.Name) and node.id in scope:
            return step("parameter", scope[node.id], position=list(scope).index(node.id))
        if isinstance(node, ast.Name) and node.id in scene:
            return step("object", literal(node.id))
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            obj = node.value.id
            if not (obj in scope and node.attr in attributes or
                    obj not in scope and obj in scene and node.attr in fields(scene[obj])):
                raise ValueError(f"Unknown object or attribute: {obj}.{node.attr}")
            arg = emit(node.value, scope, f"{site}/0")
            return step("call", f"{symbols[node.attr]}({arguments(arg, address)})",
                        word=node.attr, arguments=[obj])
        if isinstance(node, ast.Name) and node.id in definitions and not definitions[node.id][0]:
            return step("call", f"{symbols[node.id]}({arguments('', address)})",
                        word=node.id, arguments=[])
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            name = node.func.id
            if name != "R":
                if name not in definitions or len(node.args) != len(definitions[name][0]):
                    raise ValueError(f"Unknown call or wrong arity at {site}: {name}")
                args = ", ".join(child(arg, i) for i, arg in enumerate(node.args))
                return step("call", f"{symbols[name]}({arguments(args, address)})",
                            word=name, arguments=[spelling(arg) for arg in node.args])
            if not vd:
                raise ValueError("An explicit residue needs a reader")
            if (not node.args or not isinstance(node.args[0], ast.Constant)
                    or type(node.args[0].value) not in (str, int)):
                raise ValueError("R requires literal wording or a nonnegative integer")
            text, parts = str(node.args[0].value), node.args[1:]
            if text.count("□") != len(parts):
                raise ValueError("Residue hole count differs from operand count")
        elif isinstance(node, ast.IfExp):
            text, parts = IF, [node.test, node.body, node.orelse]
        else:
            if isinstance(node, ast.BinOp):
                op, parts = node.op, [node.left, node.right]
            elif isinstance(node, ast.Compare) and len(node.ops) == 1:
                op, parts = node.ops[0], [node.left, node.comparators[0]]
            else:
                raise ValueError(f"Unsupported expression at {site}: {ast.unparse(node)}")
            if type(op) not in OPS:
                raise ValueError(f"Unsupported operator at {site}")
            symbol, text = OPS[type(op)]

        items = [child(part, i) for i, part in enumerate(parts)]
        if vd:
            operands = f"{literal(text)}, [{', '.join(items)}]"
            result = f"R({arguments(operands, address) if present else operands})"
        elif text == IF:
            result = f"(if {items[0]} then {items[1]} else {items[2]})"
        else:
            result = f"({items[0]} {symbol} {items[1]})"
        if trace:
            result = f"finish({literal(site)}, {result})"
        return step("residue", observe(literal(["reduce", site, text]), result),
                    template=text, operands=[spelling(part) for part in parts])

    for word, (names, entries) in definitions.items():
        scope = {name: f"p_{name}" for name in names}
        args = ", ".join(scope.values())
        bodies = {}
        for key, node in entries.items():
            if is_input(node):
                if node.args or node.keywords:
                    raise ValueError("Declare the input arguments on the headword, e.g. mass(p) = input()")
                has_inputs = True
                bodies[key] = f"readInput({literal(word)}, [{args}])"
            else:
                bodies[key] = emit(node, scope, f"{word}[{key}]")
        if vd:
            pick = f"reader.pick({literal(word)}, [{args}], {literal(list(entries))})"
            alternatives = ",\n    ".join(f"{literal(k)}: {v}" for k, v in bodies.items())
            value = observe(f'["pick", {literal(word)}, label]', "bodies[label]")
            code = f"local label = {pick}, bodies = {{\n    {alternatives}\n  }};\n  {value}"
        else:
            label = choices.get(word, next(iter(entries)) if len(entries) == 1 else None)
            if label not in entries:
                raise ValueError(f"Select a valid native body for {word}")
            code = observe(literal(["pick", word, label]), bodies[label])
        signature = arguments(args, "frame")
        if word in attributes:
            # Both mass(A) and A.mass use the same lazy Jsonnet field.
            lookup = (f"field(frame, {args}, {literal(word)})" if record
                      else f"objects[{args}][{literal(word)}]")
            bindings.append(f"{symbols[word]}({signature}) = {lookup}")
            bindings.append(f"compute_{word}({signature}) = {code}")
        else:
            bindings.append(f"{symbols[word]}({signature}) = {code}")
    if scene:
        if trace:
            bindings.append('capture(obj, field, v) = event(["attribute", obj, field, v], v)')
        records = []
        for name, obj_record in scene.items():
            members = []
            for field in fields(obj_record):
                params = arguments(literal(name), literal(f"{name}.{field}"))
                call = f"compute_{field}({params})"
                if record:
                    info = dict(kind="attribute", expression=f"{name}.{field}", word=field, arguments=[name])
                    call = f"step({literal(info['expression'])}, {literal(info)}, {call})"
                if trace:
                    call = f"capture({literal(name)}, {literal(field)}, {call})"
                members.append(f"{literal(field)}: {call}")
            records.append(f"{literal(name)}: {{ {', '.join(members)} }}")
        bindings.append("objects = {\n  " + ",\n  ".join(records) + "\n}")
    queries = [emit(ast.parse(s.removeprefix("call "), mode="eval").body, {}, f"q{i}")
               for i, s in enumerate(questions)]
    if has_inputs:
        # The lazy field for one fully applied call records its input once.
        # JSON quoting keeps distinct IDs and multiple arguments unambiguous.
        answer = observe('["input", k, vdInputs[k]]', "vdInputs[k]")
        given = observe('["given", k, supplied[k]]', "supplied[k]")
        unknown = (observe('["symbol", k, symbols[k]]', "symbols[k]") if vd
                   else 'error "Symbolic values require VD mode"')
        read = observe('["read", k]', "answers[k]")
        bindings.extend([
            f"supplied = {literal(given_values(scene))}",
            f"symbols = {literal(unknown_values(scene))}",
            f"answers = {{ [k]: {unknown} for k in std.objectFields(symbols) }} + "
            f"{{ [k]: {answer} for k in std.objectFields(vdInputs) }} + "
            f'{{ [k]: assert !std.objectHas(vdInputs, k) : "Already given: " + k; '
            f"{given} for k in std.objectFields(supplied) }}",
            'readInput(word, args) = local k = if std.length(args) == 0 then word else '
            'word + "(" + std.join(", ", std.map(std.manifestJsonMinified, args)) + ")"; '
            f'if std.objectHas(answers, k) then {read} else error "VD_INPUT " + k',
        ])
    preamble = "local " + ",\n".join(bindings) + ";\n" if bindings else ""
    if has_inputs or present:
        preamble = "function(vdInputs={})\n" + preamble
    result = "[\n  " + ",\n  ".join(queries) + "\n]"
    if record:
        reader_path = Path(reader)
        context = dict(dictionary=source, entries=catalog, questions=questions, choices=choices,
                       reader=reader_path.name if reader_path.parent == HERE else str(reader), present=present)
        result = f'event(["context", {literal(context)}], {result})'
    return preamble + result + "\n"


def execute(program, *, inputs=None, ask=None, respond=None):
    """Replay a pure computation when it first demands a missing named answer."""
    vm = os.getenv("JSONNET") or shutil.which("jsonnet") or LOCAL_VM
    answers = dict(inputs or {})
    while True:
        # Pass data over stdin as JSON literals. Only input programs take this parameter.
        code = program
        if answers:
            code = (f"local computation = ({program});\n"
                    f"if std.isFunction(computation) then computation({literal(answers)}) else computation")
        proc = subprocess.run([vm, "-J", HERE, "-s", "10000", "-"], input=code,
                              capture_output=True, encoding="utf-8", timeout=30)
        if not proc.returncode:
            break
        request = re.search(r"^RUNTIME ERROR: VD_PRESENT (.*)$", proc.stderr, re.MULTILINE)
        if request:
            address, wording, conditional = json.loads(request[1])
            if respond is None:
                raise ValueError(f"Reader response required for {wording}")
            replies = answers.setdefault("$replies", {})
            if address in replies:
                raise RuntimeError(f"Repeated request at {address}")
            reply = respond(wording, conditional)
            if not isinstance(reply, str) or not reply.strip():
                raise ValueError("The reader must supply a nonempty replacement")
            replies[address] = {"before": wording, "after": reply}
            continue
        missing = re.search(r"^RUNTIME ERROR: VD_INPUT ([A-Za-z_]\w*(?:\(.*\))?)$", proc.stderr, re.MULTILINE)
        if not missing:
            raise RuntimeError(proc.stderr.strip())
        word = missing[1]
        if ask is None or word in answers:
            raise ValueError(f"Input required for {word}")
        answers[word] = ask(word)
    events = [json.loads(line.split(" VD ", 1)[1]) for line in proc.stderr.split("\n")
              if line.startswith("TRACE: ") and " VD " in line]
    return json.loads(proc.stdout), events


def read_answer(word):
    while True:
        try:
            value = json.loads(input(f"{word} = "))
            if type(value) in (int, float, str, bool):
                literal(value)  # Reject non-finite numbers before calling Jsonnet.
                return value
        except EOFError:
            raise ValueError(f"Input required for {word}") from None
        except ValueError:
            pass
        print('Enter a number, true, false or a double-quoted string.', file=sys.stderr)


def read_replacement(wording, conditional):
    hint = " [:then, :else or replacement]" if conditional else ""
    try:
        return input(f"{wording}{hint} -> ")
    except EOFError:
        raise ValueError(f"Reader response required for {wording}") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", nargs="*")
    parser.add_argument("--dictionary", type=Path)
    parser.add_argument("--scene", type=Path, help="Jsonnet object declarations")
    parser.add_argument("--sheet", action="append", default=[], metavar="NAME",
                        help="inspect one object or 'all', repeatable")
    parser.add_argument("--fill", action="store_true", help="evaluate every field on selected sheets")
    parser.add_argument("--save-sheet", type=Path, metavar="PATH", help="write sheets to a Markdown file")
    parser.add_argument("--reader", type=Path, default=HERE / "reader.libsonnet")
    parser.add_argument("--pick", action="append", default=[], metavar="WORD=LABEL")
    parser.add_argument("--mode", choices=["vd", "native"], default="vd")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--explain", action="store_true", help="explain each result from its recorded steps")
    parser.add_argument("--save-trace", type=Path, metavar="PATH", help="save the derivation as JSON")
    parser.add_argument("--explain-trace", type=Path, metavar="PATH", help="read a saved derivation offline")
    parser.add_argument("--why", metavar="STEP", help="explain one attribute or step in a saved derivation")
    parser.add_argument("--present", action="store_true", help="ask the reader to replace each demanded residue")
    parser.add_argument("--emit", action="store_true", help="print the generated Jsonnet")
    opts = parser.parse_args()
    if opts.explain_trace:
        if opts.question or opts.save_trace or opts.emit or opts.sheet or opts.fill or opts.save_sheet:
            parser.error("Use --explain-trace by itself to read a saved run")
        print(explain(json.loads(opts.explain_trace.read_text(encoding="utf-8")), why=opts.why))
        return
    if opts.why is not None:
        parser.error("Use --why with --explain-trace PATH")
    if (opts.explain or opts.save_trace) and (opts.emit or opts.mode != "vd"):
        parser.error("Recording an explanation requires running in VD mode")
    if opts.dictionary is None:
        opts.dictionary = opts.scene.with_suffix(".vd") if opts.scene else HERE / "arithmetic.vd"
    if (opts.sheet or opts.fill or opts.save_sheet) and not opts.scene:
        parser.error("Object sheets require --scene")
    scene = {}
    if opts.scene:
        scene, _ = execute(f"import {literal(opts.scene.resolve().as_posix())}")
        scene = complete_scene(scene)
        if not isinstance(scene, dict) or not scene:
            parser.error("Expected a scene containing named objects")
    if (opts.save_sheet or opts.fill) and not opts.sheet:
        opts.sheet = ["all"]
    selected = list(scene) if "all" in opts.sheet else list(dict.fromkeys(opts.sheet))
    if not opts.question and not selected:
        parser.error("Provide a question or select an object with --sheet")
    if selected and opts.emit:
        parser.error("Choose either --emit or a sheet")
    for name in opts.sheet:
        if name != "all" and name not in scene:
            parser.error(f"Unknown object: {name}")
    choices = {}
    if opts.dictionary.resolve() == HERE / "arithmetic.vd":
        choices.update(json.loads((HERE / "choices.json").read_text(encoding="utf-8")))
    choices.update(dict(item.split("=", 1) for item in opts.pick))
    source = opts.dictionary.read_text(encoding="utf-8")
    questions = list(opts.question)
    if opts.fill:
        questions.extend(f"{name}.{field}" for name in selected for field in fields(scene[name]))
    record = opts.mode == "vd" and not opts.emit
    program = compile_program(source, questions, choices, mode=opts.mode, trace=opts.trace or bool(selected),
                              reader=opts.reader.resolve().as_posix(), scene=scene, present=opts.present,
                              record=record)
    if opts.emit:
        print(program)
        return
    results, events = execute(program, ask=read_answer, respond=read_replacement if opts.present else None)
    if record:
        derivation = build_record(events)
        if opts.save_trace:
            opts.save_trace.write_text(json.dumps(derivation, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8")
    if opts.trace:
        for event in events:
            print(literal(event))
    if opts.explain:
        print(explain(derivation))
    else:
        for question, result in zip(opts.question, results):
            display = result if opts.present and isinstance(result, str) else display_value(result)
            print(f"{question} = {display}")
    if selected:
        sheets = render_sheets(scene, selected, events)
        print(sheets)
        if opts.save_sheet:
            opts.save_sheet.write_text(sheets, encoding="utf-8")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except (RuntimeError, ValueError, SyntaxError, OSError, subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc))
