"""Run with python -B verify.py. Uses only the standard library and Jsonnet."""
from itertools import product
import json
from math import factorial
import unittest

from compile_vd import HERE, compile_program, execute
from counters import entries, TRANSFER
from derivation import build_record, explain
from object_sheets import DERIVED, INPUT, display_value, render_sheets, sheet_rows


SOURCE = (HERE / "arithmetic.vd").read_text(encoding="utf-8")
DEFAULTS = dict(multiply="direct", triangle="recursive")


def run(source, questions, policy=None, mode="vd", trace=True, reader="reader.libsonnet"):
    return execute(compile_program(source, questions, policy or {}, mode=mode, trace=trace, reader=reader))


class ObjectSheets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (HERE / "particles.vd").read_text(encoding="utf-8")
        cls.scene, _ = execute('import "particles.jsonnet"')

    def program(self, *questions):
        return compile_program(self.source, questions, {}, scene=self.scene, trace=True)

    def test_inspection_does_not_force_a_field(self):
        self.assertEqual(execute(self.program()), ([], []))
        self.assertEqual(list(sheet_rows(self.scene, "A", [])), [
            ("acceleration", None, "Input required"), ("mass", 2, "Given"),
            ("net_force", None, "Not evaluated"),
        ])

    def test_only_B_no_prompt_or_A_reads(self):
        results, events = execute(self.program("B.net_force", 'net_force("B")', "net_force(B)"))
        self.assertEqual(results, [-10, -10, -10])
        self.assertEqual([e for e in events if e[0] == "given"],
                         [["given", 'acceleration("B")', -2], ["given", 'mass("B")', 5]])
        self.assertFalse(any(e[0] == "input" for e in events))
        self.assertEqual([e[1] for e in events if e[0] == "attribute"], ["B", "B", "B"])
        self.assertIn("| net_force | -10 | Derived |", render_sheets(self.scene, ["B"], events))
        self.assertIn(("acceleration", None, "Input required"), sheet_rows(self.scene, "A", events))

    def test_full_run_asks_once_and_keeps_input_separate(self):
        requests = []
        program = self.program("net_force(A)", "A.acceleration", "B.net_force", "A.net_force")
        values, events = execute(program, ask=lambda key: requests.append(key) or 3)
        self.assertEqual(values, [6, 3, -10, 6])
        self.assertEqual(requests, ['acceleration("A")'])
        self.assertEqual([e for e in events if e[0] == "input"], [["input", requests[0], 3]])
        self.assertIn(("acceleration", 3, "Entered"), sheet_rows(self.scene, "A", events))
        self.assertIn(("acceleration", -2, "Given"), sheet_rows(self.scene, "B", events))
        self.assertIn(("net_force", 6, "Derived"), sheet_rows(self.scene, "A", events))
        self.assertEqual(execute(program, inputs={requests[0]: 3}), (values, events))
        with self.assertRaisesRegex(ValueError, "Input required"):
            execute(program)

    def test_reject_overrides_and_inconsistent_declarations(self):
        with self.assertRaisesRegex(RuntimeError, "Already given"):
            execute(self.program("B.acceleration"), inputs={'acceleration("B")': 20})
        for change in [{"net_force": 10}, {"mass": DERIVED}, {"typo": INPUT}]:
            with self.assertRaises(ValueError):
                compile_program(self.source, [], {}, scene={"A": {**self.scene["A"], **change}})
        with self.assertRaisesRegex(ValueError, "Inconsistent attributes"):
            compile_program(self.source, [], {}, scene={**self.scene, "C": {"kind": "Particle", "mass": 1}})
        with self.assertRaisesRegex(ValueError, "Unknown object or attribute"):
            self.program("A.speed")

    def test_unrelated_kind_with_zero_and_a_lazy_branch(self):
        source = """
        price(x) = input()
        count(x) = input()
        total(x) = 0 if count(x) == 0 else price(x) * count(x)
        """
        scene = {"Item": {"kind": "Order", "price": INPUT, "count": 0, "total": DERIVED}}
        program = compile_program(source, ["Item.total"], {}, scene=scene, trace=True)
        values, events = execute(program)
        self.assertEqual(values, [0])
        self.assertEqual(list(sheet_rows(scene, "Item", events)), [
            ("price", None, "Input required"), ("count", 0, "Given"), ("total", 0, "Derived"),
        ])

    def test_symbolic_attribute_and_replay(self):
        scene, _ = execute('import "symbolic.jsonnet"')
        questions = ["B.acceleration", "acceleration(B)", "B.net_force", "C.net_force"]
        program = compile_program(self.source, questions, {}, scene=scene, trace=True)
        ref = {"$ref": "B.acceleration"}
        term = {"$op": "□ times □", "args": [ref, 5]}
        values, events = execute(program)
        self.assertEqual(values, [ref, ref, term, -10])
        self.assertEqual([e for e in events if e[0] == "symbol"],
                         [["symbol", 'acceleration("B")', ref]])
        self.assertFalse(any(e[0] == "input" for e in events))
        self.assertIn(("acceleration", ref, "Symbolic"), sheet_rows(scene, "B", []))
        sheet = render_sheets(scene, ["B"], events)
        self.assertIn("| net_force | B.acceleration × 5 | Derived (symbolic) |", sheet)
        values, events = execute(program, inputs={'acceleration("B")': 0})
        self.assertEqual(values, [0, 0, 0, -10])
        self.assertIn(("acceleration", 0, "Entered"), sheet_rows(scene, "B", events))
        self.assertFalse(any(e[0] == "symbol" for e in events))
        with self.assertRaisesRegex(ValueError, "Input required"):
            execute(compile_program(self.source, ["A.acceleration"], {}, scene=scene))

    def test_sparse_objects_preserve_identity_and_quoted_text(self):
        scene = {"A": dict(self.scene["A"], acceleration=None),
                 "B": {"kind": "Particle", "mass": 5, "net_force": DERIVED},
                 "C": dict(self.scene["B"], acceleration="B.acceleration")}
        questions = ["A.acceleration", "B.acceleration", "C.acceleration",
                     "(A.acceleration + B.acceleration) * 2", "B.acceleration == 0"]
        values, events = execute(compile_program(self.source, questions, {}, scene=scene))
        self.assertEqual(events, [])
        self.assertEqual(list(map(display_value, values)), [
            "A.acceleration", "B.acceleration", '"B.acceleration"',
            "(A.acceleration + B.acceleration) × 2", "B.acceleration = 0",
        ])
        with self.assertRaisesRegex(ValueError, "Unknown object or attribute"):
            compile_program(self.source, ["B.acceleraton"], {}, scene=scene)

    def test_symbolic_guard_does_not_guess_or_request_either_branch(self):
        scene, _ = execute('import "symbolic.jsonnet"')
        query = "A.acceleration if B.acceleration < 1 else 1 / 0"
        with self.assertRaisesRegex(RuntimeError, "unresolved condition"):
            execute(compile_program(self.source, [query], {}, scene=scene))


class PresentedResidues(unittest.TestCase):
    def test_the_reader_sees_the_wording_and_its_reply_is_used_verbatim(self):
        source = (HERE / "particles.vd").read_text(encoding="utf-8")
        scene, _ = execute('import "symbolic.jsonnet"')
        program = compile_program(source, ["B.net_force", 'R("Describe □", B.net_force)'],
                                  {}, scene=scene, present=True, trace=True)
        seen = []
        replies = iter(["5a_B", "the reader's second response"])
        values, events = execute(program, respond=lambda text, _: seen.append(text) or next(replies))
        self.assertEqual(seen, ["B.acceleration times 5", "Describe 5a_B"])
        self.assertEqual(values, ["5a_B", "the reader's second response"])
        self.assertEqual([e[2:] for e in events if e[0] == "response"], [list(x) for x in zip(seen, values)])
        self.assertFalse(any(e[0] == "input" for e in events))
        self.assertIsInstance(values[0], str)

    def test_present_concrete_and_zero_hole_steps_per_occurrence(self):
        program = compile_program("f(x) := x times x", ['f(5)', 'f(5)', 'R(0)'], {}, present=True)
        prompts = []
        replies = iter(["25", "five squared", "0"])
        results, events = execute(program, respond=lambda text, _: prompts.append(text) or next(replies))
        self.assertEqual(prompts, ["5 times 5", "5 times 5", "0"])
        self.assertEqual(results, ["25", "five squared", "0"])
        self.assertEqual(events, [])

    def test_recursive_choices_are_lazy_and_distinct_from_inputs(self):
        source = "x = input()\nf(n) = x if n == 0 else f(n - 1)"
        program = compile_program(source, ["f(1)"], {}, present=True, trace=True)
        seen = []
        replies = iter(["false", ":else", "0", "true", ":then"])
        def respond(wording, conditional):
            seen.append(wording)
            self.assertEqual(conditional, wording.startswith("if "))
            return next(replies)
        values, events = execute(program, respond=respond, ask=lambda key: seen.append(key) or 8)
        self.assertEqual(values, [8])
        self.assertEqual(seen, ["1 equals 0", "if false then □ otherwise □", "1 minus 1",
                                "0 equals 0", "if true then □ otherwise □", "x"])
        self.assertEqual(len({e[1] for e in events if e[0] == "response"}), 5)


class Derivations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.force = (HERE / "force.vd").read_text(encoding="utf-8")
        cls.scene, _ = execute('import "force.jsonnet"')

    def test_force_saved_substitutions_and_shared_field(self):
        questions = ["B.net_force", "net_force(B)", "B.mass"]
        program = compile_program(self.force, questions, {}, scene=self.scene, record=True)
        values, events = execute(program)
        self.assertEqual(values, [15, 15, 5])
        record = json.loads(json.dumps(build_record(events)))
        self.assertEqual(record["dictionary"], self.force)
        steps = record["steps"]
        self.assertEqual(steps["root/q0"]["target"], "B.net_force")
        self.assertEqual(steps["root/q1"]["target"], "B.net_force")
        self.assertEqual(steps["root/q2"]["target"], "B.mass")
        force = steps["B.net_force"]
        self.assertEqual(force["definition"], "B.mass * B.acceleration")
        self.assertEqual(force["bindings"][0]["parameter"], "p")
        self.assertEqual(force["bindings"][0]["value"], "B")
        product = steps[force["body"]]
        self.assertEqual([steps[h["step"]]["target"] for h in product["holes"]], ["B.mass", "B.acceleration"])
        self.assertEqual([h["value"] for h in product["holes"]], [5, 3])
        self.assertEqual([product["before"], product["value"]], ["5 times 3", 15])
        self.assertEqual(sum("choice" in s for s in steps.values()), 3)
        first, second, third = explain(record).split("\n\n")
        self.assertEqual(first, """B.net_force = 15
  Because B.net_force = B.mass * B.acceleration.
    B.mass = 5 (given in the scene).
    B.acceleration = 3 (given in the scene).
  Therefore B.net_force = 5 times 3.
  The reader took “5 times 3” to mean “15”.""")
        self.assertIn("B.acceleration = 3", second)
        self.assertNotIn("acceleration", third)
        self.assertEqual(explain(record, why="B.mass"), third)
        self.assertEqual(explain(record, why="B.net_force"), first)
        with self.assertRaisesRegex(ValueError, "No recorded step"):
            explain(record, why="A.mass")

    def test_wrong_reader_answer_and_external_input_are_preserved_once(self):
        scene = {"B": dict(self.scene["B"], acceleration=INPUT)}
        program = compile_program(self.force, ["B.net_force", "B.net_force * 2"], {},
                                  scene=scene, present=True, record=True)
        prompts = []
        replies = iter(["16", "32"])
        values, events = execute(program, ask=lambda k: prompts.append(k) or 3,
                                 respond=lambda text, _: prompts.append(text) or next(replies))
        self.assertEqual(prompts, ['acceleration("B")', "5 times 3", "16 times 2"])
        self.assertEqual(values, ["16", "32"])
        record = build_record(events)
        self.assertEqual(record["verification"], "unchecked")
        self.assertEqual([s["reply"] for s in record["steps"].values() if "reply" in s], values)
        self.assertIn("B.acceleration = 3 (supplied as input)", explain(record))
        self.assertIn("“5 times 3” to mean “16”", explain(record))

    def test_same_force_with_derived_mass_keeps_its_own_explanation(self):
        source = self.force.replace("mass(p) = input()", """density(p) = input()
volume(p) = input()
mass(p) = p.density * p.volume""")
        scene = {"B": dict(self.scene["B"], density=1, volume=5, mass=DERIVED)}
        values, events = execute(compile_program(source, ["B.net_force"], {}, scene=scene, record=True))
        self.assertEqual(values, [15])
        record = build_record(events)
        self.assertNotIn('mass("B")', record["facts"])
        self.assertIn("B.mass = B.density * B.volume", explain(record))
        mass = explain(record, why="B.mass")
        self.assertIn("B.mass = 5", mass)
        self.assertIn("“1 times 5” to mean “5”", mass)
        self.assertNotIn("acceleration", mass)

    def test_symbol_and_repeated_wording(self):
        scene = {"B": dict(self.scene["B"], acceleration=None)}
        program = compile_program(self.force, ["B.net_force", "R(0)", "R(0)"], {},
                                  scene=scene, present=True, record=True)
        replies = iter(["5a_B", "zero", "nothing"])
        _, events = execute(program, respond=lambda *_: next(replies))
        record = build_record(events)
        first, second, third = explain(record).split("\n\n")
        self.assertIn("No value was supplied for B.acceleration", first)
        self.assertIn("“5 times B.acceleration” to mean “5a_B”", first)
        self.assertIn("“0” to mean “zero”", second)
        self.assertIn("“0” to mean “nothing”", third)

    def test_choice_can_leave_arguments_and_branches_suspended(self):
        program = compile_program(SOURCE, ["multiply(0, 1 / 0)"], dict(DEFAULTS, multiply="addition"),
                                  record=True)
        values, events = execute(program)
        self.assertEqual(values, [0])
        record = build_record(events)
        call = record["steps"]["root/q0"]
        self.assertEqual(call["choice"]["candidates"], ["direct", "addition"])
        self.assertNotIn("value", call["bindings"][1])
        branch = record["steps"][call["body"]]
        self.assertEqual(branch["branches"], ["then"])
        self.assertNotIn("step", branch["holes"][2])
        self.assertIn("chose addition over direct", explain(record))
        self.assertNotIn("divided by", explain(record))

    def test_branch_directive_is_a_choice_not_a_replacement(self):
        program = compile_program("f(x) = 7 if x else 1 / 0", ["f(False)"], {}, present=True, record=True)
        values, events = execute(program, respond=lambda *_: ":then")
        record = build_record(events)
        self.assertEqual(values, [7])
        decision = record["steps"]["root/q0/f[only]"]
        self.assertEqual(decision["reply"], ":then")
        self.assertEqual(decision["branches"], ["then"])
        self.assertIn("requested the then branch", explain(record))
        self.assertNotIn("to mean", explain(record))

    def test_dynamic_picker_and_parameter_reuse(self):
        source = (HERE / "by_definition.vd").read_text(encoding="utf-8")
        program = compile_program(source, ["factorial(3)"], {}, reader="by_definition.libsonnet", record=True)
        values, events = execute(program)
        self.assertEqual(values, [6])
        record = build_record(events)
        picks = [s["choice"] for s in record["steps"].values() if s.get("word") == "factorial"]
        self.assertEqual([p["selected"] for p in picks], ["positive"] * 3 + ["zero"])
        self.assertTrue(all(p["arguments_demanded_before_pick"] == [0] for p in picks))
        self.assertEqual(explain(record).count("chose positive over zero"), 3)
        program = compile_program("twice(x) = x + x", ["twice(2 * 3)"], {}, record=True)
        _, events = execute(program)
        record = build_record(events)
        uses = [s["argument"] for s in record["steps"].values() if s["kind"] == "parameter"]
        self.assertEqual(uses, ["root/q0/0", "root/q0/0"])
        self.assertEqual(explain(record).count("“2 times 3”"), 1)


class Comparison(unittest.TestCase):
    def test_particle_argument_selects_both_inputs(self):
        source = (HERE / "particles.vd").read_text(encoding="utf-8")
        questions = ['net_force("A")', 'net_force("B")', 'net_force("A")']
        program = compile_program(source, questions, {}, trace=True)
        facts = {'acceleration("A")': 3, 'mass("A")': 2, 'acceleration("B")': -2, 'mass("B")': 5}
        requests = []

        def ask(key):
            requests.append(key)
            return facts[key]

        results, events = execute(program, ask=ask)
        self.assertEqual(results, [6, -10, 6])
        self.assertEqual(requests, list(facts))
        self.assertEqual([e[1] for e in events if e[0] == "input"], requests)
        self.assertEqual([e[1] for e in events if e[0] == "read"], requests + requests[:2])
        self.assertEqual(execute(program, inputs=facts), (results, events))

    def test_input_identity_includes_every_argument(self):
        source = """
        mass(p) = input()
        acceleration(p, t) = input()
        net_force(p, t) := acceleration(p, t) times mass(p)
        """
        facts = {'mass("A")': 2, 'acceleration("A", 1)': 3, 'acceleration("A", 2)': 4}
        questions = ['net_force("A", 1)', 'net_force("A", 2)']
        self.assertEqual(execute(compile_program(source, questions, {}), inputs=facts)[0], [6, 8])
        with self.assertRaisesRegex(ValueError, "Input required for mass"):
            execute(compile_program(source, ['mass(1)'], {}), inputs={'mass("1")': 2})

    def test_inputs_follow_demand(self):
        source = (HERE / "inputs.vd").read_text(encoding="utf-8")
        program = compile_program(source, ["call product"], {}, trace=True)
        requests = []

        def ask(word):
            requests.append(word)
            return {"two": 2, "three": 3}[word]

        values, events = execute(program, ask=ask)
        self.assertEqual(values, [6])
        self.assertEqual(requests, ["two", "three"])
        self.assertEqual([e for e in events if e[0] == "input"],
                         [["input", "two", 2], ["input", "three", 3]])
        self.assertEqual(events[-1], ["return", "product[only]", 6])
        self.assertEqual(execute(program, inputs={"two": 2, "three": 3}), (values, events))
        self.assertEqual(execute(program, inputs={"two": 6, "three": 7})[0], [42])
        with self.assertRaisesRegex(ValueError, "Input required for three"):
            execute(program, inputs={"two": 2})

    def test_shared_input_and_untaken_branch(self):
        source = """
        unused = input()
        x = input()
        square = x times x
        selected() = square if True else unused
        """
        program = compile_program(source, ["selected()", "x"], {}, trace=True)
        requests = []
        values, events = execute(program, ask=lambda word: requests.append(word) or 5)
        self.assertEqual(values, [25, 5])
        self.assertEqual(requests, ["x"])
        self.assertEqual([e for e in events if e[0] == "input"], [["input", "x", 5]])

    def compare(self, source, pairs, policy=None):
        questions, expected = map(list, zip(*pairs))
        native, ref = run(source, questions, policy, "native")
        vd, actual = run(source, questions, policy)
        self.assertEqual(native, expected)
        self.assertEqual(vd, expected)
        self.assertTrue(ref)
        self.assertEqual(len(ref), len(actual))
        for i, (a, b) in enumerate(zip(ref, actual)):
            self.assertEqual(a, b, f"Event {i}")
        for mode in ["native", "vd"]:
            self.assertEqual(run(source, questions, policy, mode, trace=False), (expected, []))
        return actual

    def test_arithmetic(self):
        cases = events = 0
        for multiply in ("direct", "addition"):
            choices = dict(DEFAULTS, multiply=multiply)
            for pairs in [
                [(f"multiply({i},{j})", i*j) for i, j in product(range(11), repeat=2)],
                [(f"factorial({n})", factorial(n)) for n in range(13)],
            ]:
                events += len(self.compare(SOURCE, pairs, choices))
                cases += len(pairs)
            for triangle in ("recursive", "formula"):
                pairs = [(f"triangle({n})", n*(n+1)//2) for n in range(51)]
                events += len(self.compare(SOURCE, pairs, dict(choices, triangle=triangle)))
                cases += len(pairs)
        print(f"\nArithmetic: {cases} input/definition combinations, {events} matching events")

    def test_sharing_and_unused_arguments(self):
        source = """
        first(x, y) = x
        twice(x) = x + x
        mark(x) = x
        forever() = forever()
        """
        events = self.compare(source, [('first(twice(mark(7)), forever())', 14),
                                       ('first("yes", 1/0)', "yes")])
        self.assertEqual(events.count(["pick", "mark", "only"]), 1)
        self.assertFalse(any(e[0] == "pick" and e[1] == "forever" for e in events))
        self.assertFalse(any(e[0] == "need" and e[1] in ("q0/1", "q1/1") for e in events))

    def test_unselected_branch(self):
        events = self.compare(SOURCE, [("factorial(0)", 1)], DEFAULTS)
        self.assertIn(["need", "factorial[only]/1"], events)
        self.assertNotIn(["need", "factorial[only]/2"], events)
        self.assertFalse(any(e[:2] == ["pick", "multiply"] for e in events))

    def test_mutual_recursion_and_strings(self):
        source = """
        even(n) = True if n == 0 else odd(n - 1)
        odd(n) = False if n == 0 else even(n - 1)
        describe(n) = "even" if even(n) else "odd"
        """
        self.compare(source, [(f"describe({n})", ("even", "odd")[n % 2]) for n in range(20)])

    def test_equal_values_different_demands(self):
        question = ["multiply(0, 1 / 0)"]
        for mode in ["native", "vd"]:
            with self.assertRaisesRegex(RuntimeError, "(?i)division by zero"):
                run(SOURCE, question, DEFAULTS, mode)
            values, events = run(SOURCE, question, dict(DEFAULTS, multiply="addition"), mode)
            self.assertEqual(values, [0])
            self.assertNotIn(["need", "q0/1"], events)
        _, a = run(SOURCE, ["multiply(0, 9)"], DEFAULTS)
        _, b = run(SOURCE, ["multiply(0, 9)"], dict(DEFAULTS, multiply="addition"))
        self.assertIn(["need", "q0/1"], a)
        self.assertNotIn(["need", "q0/1"], b)

    def test_dynamic_picker_and_new_primitive(self):
        source = (HERE / "by_definition.vd").read_text(encoding="utf-8")
        results, events = run(source, ["factorial(5)"], reader="by_definition.libsonnet")
        self.assertEqual(results, [120])
        self.assertEqual([e[2] for e in events if e[:2] == ["pick", "factorial"]],
                         ["positive"] * 5 + ["zero"])
        self.assertTrue(any(e[-1] == "one less than □" for e in events))
        with self.assertRaisesRegex(RuntimeError, "Choose a definition"):
            run(source, ["factorial(5)"])
        with self.assertRaisesRegex(RuntimeError, "Unrecognised residue"):
            run('f(n) = R("one less than □", n)', ["f(3)"])

    def test_zero_holes_still_ask_the_reader(self):
        results, events = run('zero := 0', ['zero', 'R(0)', 'R("0")', '0', '"0"'])
        self.assertEqual(results, [0, 0, 0, 0, "0"])
        self.assertEqual(events, [
            ["pick", "zero", "only"],
            ["reduce", "zero[only]", "0"], ["return", "zero[only]", 0],
            ["reduce", "q1", "0"], ["return", "q1", 0],
            ["reduce", "q2", "0"], ["return", "q2", 0],
        ])

    def test_embedded_R_returns_the_response_once(self):
        # A different reader may keep the text or choose another interpretation.
        results, _ = execute("""
            local R = import 'R.libsonnet';
            local echo = { interpret(text, holes): text };
            local other = { interpret(text, holes): if text == '0' then 7 else error 'unexpected' };
            [R(0, reader=echo), R(0, reader=other) + 1, R('2') * 3,
             R('if □ then □ otherwise □', [true, 9, error 'unused'])]
        """)
        self.assertEqual(results, ["0", 8, 6, 9])

    def test_wording_and_expressions_coexist(self):
        source = (HERE / "words.vd").read_text(encoding="utf-8")
        results, events = run(source, ["product", "double(5)", "dozen()"])
        self.assertEqual(results, [6, 10, 12])
        self.assertEqual(events[1], ["reduce", "product[only]", "□ times □"])
        self.assertIn(["reduce", "two[only]", "2"], events)
        self.assertIn(["reduce", "three[only]", "3"], events)
        self.assertEqual(run(source, ["product"], trace=False), ([6], []))

    def test_wording_references_are_scoped_and_lazy(self):
        source = """
        result := if ok then twice otherwise unknown
        twice := two plus two
        ok() = True
        two := 2
        shadow(two) := two
        unknown := twosome
        """
        results, events = run(source, ["result", "shadow(11)"])
        self.assertEqual(results, [4, 11])
        self.assertNotIn(["pick", "unknown", "only"], events)
        with self.assertRaisesRegex(RuntimeError, "Unrecognised residue: twosome"):
            run(source, ["unknown"])

    def test_machine_instructions_compile_to_entries(self):
        pairs = [(f"pc0({x}, {y})", x+y) for x, y in product(range(5), repeat=2)]
        self.compare(entries(TRANSFER), pairs)
        # Transfer in the opposite direction, then test the final counter.
        check = [("dec", "x", 2, 1), ("inc", "y", 0), ("dec", "y", 4, 3),
                 ("inc", "x", 4), ("halt",)]
        self.compare(entries(check), [("pc0(0, 0)", 0), ("pc0(1, 0)", 1)])

    def test_reject_malformed_source(self):
        for source, question in [
            ("f(x) = x", "f(1,2)"),
            ("f(x) = y", "f(1)"),
            ("f(x) = x\nf(x) = 2", "f(1)"),
            ('f(x) = R("□ times □", x)', "f(1)"),
            ("f(x) = x", "f(1).foo"),
        ]:
            with self.assertRaises(ValueError):
                compile_program(source, [question], {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
