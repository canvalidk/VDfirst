"""The two hanging springs, with real objects, worked through an ObjectTrace.

    ceiling -- spring s1 -- block A -- spring s2 -- block B

The dictionary and the kinds are prototype 2's springs example
(``vd_compiler/benchmarks/b1_springs.vd``), split into its two parts and
otherwise unchanged. Every answer is scripted; nothing is computed or checked.

A slip is made in one product, the result is issued, the slip is set aside and
the result issued again. The first result keeps what it rested on.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import random
from typing import Collection, Mapping, Optional

from demand import Responder
from hypothesis_set import build_hypothesis_set
from object_trace import ObjectTrace
from vd_compiler.theory import Theory


SPRINGS = Path(__file__).parent / "vd_compiler" / "benchmarks" / "b1_springs.vd"
QUESTION = "inertial-acceleration(body-A)"
READER = Responder("person", "reader")

# The label of the entry to use where several fit, by the demand.
CHOICES = {"A.inertial-acceleration": "corner", "A.net-force": "force-sum"}

ANSWERS = {
    "supplied list of active interactions on {MaterialObject(A)}": "[A:spring:s1,R:spring:s2,A:gravity:A]",
    "supplied haze vector on {MaterialObject(A)}": "0 N",
    "supplied inertial mass of {MaterialObject(A)}": "2 kg",
    "supplied gravitational mass of A": "2 kg",
    "supplied stiffness of s1": "20 N/m",
    "supplied stiffness of s2": "10 N/m",
    "supplied displacement of s1 from relaxed length": "-1 m",
    "supplied displacement of s2 from relaxed length": "-1/2 m",
    "supplied gravitational field strength of Earth": "49/5 m/s^2",
    "{20 N/m} times {-1 m}": "-20 N",
    "the negative of {-20 N}": "20 N",
    "{10 N/m} times {-1/2 m}": "-5 N",
    "the negative of {-5 N}": "5 N",
    "the negative of {5 N}": "-5 N",
    "{2 kg} times {49/5 m/s^2}": "98/5 N",
    "the negative of {98/5 N}": "-98/5 N",
    "the zero vector": "0 N",
    "{{-98/5 N}} plus {0 N}": "-98/5 N",
    "{-5 N} plus {-98/5 N}": "-123/5 N",
    "{{20 N}} plus {-123/5 N}": "-23/5 N",
    "{0 N} plus {-23/5 N}": "-23/5 N",
    "{-23/5 N} divided by {2 kg}": "-23/10 m/s^2",
}
# The slip: the first product loses its sign, and what follows from that.
SLIPPED = {
    **ANSWERS,
    "{20 N/m} times {-1 m}": "20 N",
    "the negative of {20 N}": "-20 N",
    "{{-20 N}} plus {-123/5 N}": "-223/5 N",
    "{0 N} plus {-223/5 N}": "-223/5 N",
    "{-223/5 N} divided by {2 kg}": "-223/10 m/s^2",
}


def build_theory() -> Theory:
    return Theory.from_vd(SPRINGS.read_text(encoding="utf-8"), "two hanging springs")


def work(
    trace: ObjectTrace,
    answers: Mapping[str, str],
    *,
    choices: Optional[Mapping[str, int]] = None,
    supplied: Optional[Mapping[str, str]] = None,
    leave: Collection[str] = (),
    order: Optional[random.Random] = None,
    by: Optional[Responder] = None,
    limit: int = 500,
) -> ObjectTrace:
    """Do from a script whatever can be done, until nothing in it is left to do.

    ``answers`` go by wording, ``choices`` by demand, ``supplied`` by the call
    that leaves something out. Headwords in ``leave`` are left unexpanded and
    all others opened. With ``order`` the next thing to do is picked at random.
    """
    choices, supplied = choices or {}, supplied or {}
    for _ in range(limit):
        ready = []
        for place in trace.places().values():
            if place.kind == "choice":
                if place.chosen is None and place.text in choices:
                    ready.append((trace.choose, (place.place, choices[place.text])))
                continue
            for part in place.closed:
                if part.text in supplied:
                    ready.append((trace.supply, (place.place, supplied[part.text], part.name)))
                else:
                    act = trace.leave if part.text in leave else trace.open
                    ready.append((act, (place.place, part.name)))
            if place.ready and not place.stopped and not place.answers and place.text in answers:
                ready.append((trace.answer, (place.place, answers[place.text])))
        if not ready:
            return trace
        act, arguments = ready[0] if order is None else order.choice(ready)
        act(*arguments, by=by)
    raise RuntimeError(f"still not finished after {limit} acts: {trace.text}")


def chosen_entries(theory: Theory) -> dict[str, int]:
    """``CHOICES`` by entry number."""
    return {
        demand: entry.index
        for demand, label in CHOICES.items()
        for entry in theory.compiled.entries_by_stem[demand.split(".", 1)[1]] if entry.label == label
    }


def build_demo() -> ObjectTrace:
    theory = build_theory()
    choices = chosen_entries(theory)
    trace = work(ObjectTrace(theory, QUESTION, by=READER), SLIPPED, choices=choices, by=READER)
    trace.issue(by=READER)
    slip = next(n for n, act in trace.standing().items()
                if act.kind == "answer" and act.text == "20 N")
    trace.reopen(slip, by=READER)
    work(trace, ANSWERS, choices=choices, by=READER)
    trace.issue(by=READER)
    return trace


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="print the saved trace")
    parser.add_argument("--steps", action="store_true", help="print every recorded step")
    args = parser.parse_args()
    trace = build_demo()
    if args.json:
        print(json.dumps(trace.to_dict(), ensure_ascii=False, indent=2))
        return
    result = trace.prediction_set()
    print("Two hanging springs, with real objects. Every answer is scripted and unchecked.\n")
    print(f"question  {trace.question}")
    for issued in result.issued:
        print(f"{issued.id}        {issued.result}   rests on {len(issued.prediction_ids)} steps")
    if args.steps:
        print()
        for claim in result.predictions:
            print(f"{claim.id} [{claim.kind}] {claim.statement}")
    print()
    print(build_hypothesis_set(result).render())
    print("\nWorked out once and used at more than one place:")
    for value in result.shared:
        print(f"    {value.value}   at {len(value.used_at)} places   ({value.place})")


if __name__ == "__main__":
    main()
