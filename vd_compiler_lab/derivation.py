"""Freeze one successful VD run and explain its results without evaluating it again."""
from __future__ import annotations

import ast

from object_sheets import display_value


def fill(template, replacements):
    """Fill positional holes once. A response may itself contain a square."""
    first, *tails = template.split("□")
    return first + "".join(value + tail for value, tail in zip(replacements, tails, strict=True))


def attribute_definition(entry, owner, body, steps):
    """Use the object's name only at parameter references, never inside literal text."""
    parameter = entry["parameters"][0]

    def qualify(expr):
        if expr.isidentifier():
            return owner if expr == parameter else expr
        tree = ast.parse(expr, mode="eval")
        functions = {node.func for node in ast.walk(tree) if isinstance(node, ast.Call)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id == parameter and node not in functions:
                node.id = owner
        return ast.unparse(tree)

    if entry["syntax"] == "=":
        return qualify(entry["body"])
    names = [qualify(operand) for operand in body["operands"]]
    for i, h in enumerate(body["holes"]):
        child = steps.get(h.get("step"), {})
        if "target" in child:
            names[i] = child["target"]
    return fill(body["template"], names)


def build_record(events):
    """Link occurrences by their runtime addresses, never by equal text or values."""
    if not events or events[0][0] != "context":
        raise ValueError("Compile with record=True to collect a derivation")
    record = dict(events[0][1], version=1, steps={}, facts={}, verification="unchecked")
    steps, facts = record["steps"], record["facts"]
    stack = []
    for index, (kind, *data) in enumerate(events):
        if kind == "start":
            address, info = data
            if address in steps:
                raise ValueError(f"Repeated step {address}")
            stack.append(address)
            steps[address] = dict(info, start=index)
        elif kind == "end":
            address, value = data
            if stack.pop() != address:
                raise ValueError(f"Mismatched return at {address}")
            steps[address].update(end=index, value=value)
        elif kind == "link":
            address, target = data
            steps[address].update(target=target, linked=index)
        elif kind == "pick":
            word, label = data
            step = steps[stack[-1]]
            if word != step["word"]:
                raise ValueError(f"Misplaced definition choice for {word}")
            entries = record["entries"][word]
            candidates = sorted(entries, key=lambda k: entries[k]["line"])
            step["choice"] = dict(event=index, selected=label, candidates=candidates,
                                  line=entries[label]["line"])
        elif kind == "read":
            steps[stack[-1]].update(fact=data[0], read=index)
        elif kind in ("given", "input", "symbol"):
            key, value = data
            facts[key] = dict(source=kind, value=value, event=index)
        elif kind == "response":
            address, before, reply = data
            steps[address].update(presented=before, reply=reply, replied=index)
    if stack:
        raise ValueError(f"Missing result for {stack[-1]}")

    def slot(address, i, expression):
        ref = f"{address}/{i}"
        item = dict(position=i, expression=expression)
        if ref in steps:
            item.update(step=ref, value=steps[ref]["value"])
        return item

    for address, step in steps.items():
        if step["kind"] in ("call", "attribute"):
            word = step["word"]
            entries = record["entries"][word]
            params = next(iter(entries.values()))["parameters"]
            bindings = [dict(slot(address, i, arg), parameter=params[i]) for i, arg in enumerate(step["arguments"])]
            if step["kind"] == "attribute":
                bindings[0]["value"] = bindings[0]["expression"]
            step["bindings"] = bindings
            if "target" in step:
                continue  # Shared field. Its original computation owns the choice.
            choice = step["choice"]
            label = choice["selected"]
            choice["arguments_demanded_before_pick"] = [
                b["position"] for b in bindings
                if "step" in b and steps[b["step"]]["start"] < choice["event"]]
            if "fact" not in step:
                step["body"] = f"{address}/{word}[{label}]"
                if step["body"] not in steps:
                    raise ValueError(f"Missing body of {address}")
        elif step["kind"] == "parameter":
            binding = steps[step["scope"]]["bindings"][step["position"]]
            step["actual"] = binding["expression"]
            if "step" in binding:
                step["argument"] = binding["step"]
        elif step["kind"] == "residue":
            holes = [slot(address, i, expr) for i, expr in enumerate(step["operands"])]
            step["holes"] = holes
            conditional = step["template"] == "if □ then □ otherwise □"
            if record["present"]:
                # A branch directive is a choice, not a claim that ':then' means the result.
                step["before"] = step["presented"]
            else:
                step["before"] = fill(step["template"], [
                    display_value(h["value"]) if "step" in h and not (conditional and h["position"])
                    else "□" for h in holes])
            if conditional:
                step["branches"] = [name for name, h in zip(("then", "else"), holes[1:]) if "step" in h]
    for step in steps.values():
        if step["kind"] == "attribute" and "body" in step:
            entry = record["entries"][step["word"]][step["choice"]["selected"]]
            step["definition"] = attribute_definition(entry, step["arguments"][0], steps[step["body"]], steps)
    record["questions"] = [
        dict(question=q, step=f"root/q{i}", answer=steps[f"root/q{i}"]["value"])
        for i, q in enumerate(record["questions"])
    ]
    return record


def explain(record, *, why=None):
    """Explain the questions or a particular recorded occurrence without re-execution."""
    if not isinstance(record, dict) or record.get("version") != 1 or "steps" not in record:
        raise ValueError("Expected a saved VD derivation, version 1")
    questions = record["questions"]
    if why is not None:
        if why not in record["steps"]:
            raise ValueError(f"No recorded step for {why} in this run")
        step = record["steps"][why]
        questions = [dict(question=step["expression"], step=why, answer=step["value"])]
    return "\n\n".join(_Explanation(record).render(q) for q in questions)


class _Explanation:
    def __init__(self, record):
        self.record = record
        self.steps = record["steps"]
        self.seen = set()
        self.lines = []

    def value(self, value):
        if self.record["present"] and isinstance(value, str):
            return value
        return display_value(value)

    def render(self, question):
        name = question["question"].removeprefix("call ")
        self.lines.append(f'{name} = {self.value(question["answer"])}')
        self.visit(question["step"], 1, name)
        return "\n".join(self.lines)

    def visit(self, address, depth, subject=None):
        if address in self.seen:
            return
        self.seen.add(address)
        step = self.steps[address]
        kind = step["kind"]
        indent = "  " * depth
        name = subject or step["expression"]
        result = self.value(step["value"])

        def line(text):
            self.lines.append(indent + text)

        if kind == "parameter":
            if subject is not None:
                line(f'Because {name} was bound to {step["actual"]} in {step["scope"]}.')
            if "argument" in step:
                self.visit(step["argument"], depth)
        elif kind in ("literal", "object"):
            if subject is not None:
                line(f"Because {name} was given directly as {result}.")
        elif kind in ("call", "attribute"):
            def arguments():
                for b in step["bindings"]:
                    if "step" in b:
                        self.visit(b["step"], depth + 1)

            if "target" in step:
                arguments()
                if subject and subject != step["target"]:
                    line(f'Because {subject} refers to {step["target"]}.')
                self.visit(step["target"], depth, step["target"] if subject else None)
                return
            choice = step["choice"]
            selected = choice["selected"]
            entry = self.record["entries"][step["word"]][selected]
            if len(choice["candidates"]) > 1:
                others = ", ".join(label for label in choice["candidates"] if label != selected)
                line(f'For {name}, the picker chose {selected} over {others}.')
            if "fact" in step:
                arguments()
                source = self.record["facts"][step["fact"]]["source"]
                if source == "symbol":
                    line(f"No value was supplied for {name}, so its name was retained.")
                else:
                    why = "given in the scene" if source == "given" else "supplied as input"
                    line(f"Because this value was {why}." if subject else f"{name} = {result} ({why}).")
                return
            body = self.steps[step["body"]]
            definition = step.get("definition", entry["body"])
            prefix = "Because " if subject else ""
            line(f"{prefix}{name} = {definition}.")
            arguments()
            if kind != "attribute":
                pairs = [f'{b["parameter"]} = {self.value(b["value"])}'
                         for b in step["bindings"] if "value" in b]
                if pairs:
                    line("Here " + ", ".join(pairs) + ".")
            if body["kind"] == "residue":
                self.visit(step["body"], depth, name)
            elif body["kind"] not in ("literal", "object", "parameter"):
                self.visit(step["body"], depth + 1)
                line(f"Therefore {name} = {result}.")
        elif kind == "residue":
            branches = step.get("branches", [])
            for h in step["holes"]:
                if "step" not in h:
                    continue
                if branches and h["position"] > 0:
                    branch = "then" if h["position"] == 1 else "else"
                    line(f'The reader requested the {branch} branch of “{step["before"]}”, {h["expression"]}.')
                self.visit(h["step"], depth + 1)
            if branches:
                line(f"Therefore {name} = {result}.")
            else:
                before = step["before"]
                if subject and step["holes"] and name != before:
                    line(f"Therefore {name} = {before}.")
                line(f'The reader took “{before}” to mean “{result}”.')
