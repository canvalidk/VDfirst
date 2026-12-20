"""Command-line interface and JSON workbench bridge adapter for Prototype v2.

Usage examples:
    python -m vd_compiler.cli audit vd_compiler/benchmarks/b1_springs.vd
    python -m vd_compiler.cli run vd_compiler/benchmarks/b6_photon.vd "uniform-motion(photon)" --explain --hypothesis
    python -m vd_compiler.cli present dict.vd "double(7)"
"""

from __future__ import annotations

import argparse
from fractions import Fraction
import json
from pathlib import Path
import sys
from typing import Any, Mapping, Optional, Sequence

from .audit import audit_sheet_blind_reprobe
from .effects import AutoHandler, EffectTag, PresentHandler
from .hypothesis import build_hypothesis_set
from .ir import compile_dictionary
from .oracles import default_oracle_registry
from .record import explain
from .static_audit import audit_compiled_dictionary
from .terms import Atom, display_term
from .vm import run_program
from .witness import WitnessRegistry


def _parse_scalar_arg(raw: str) -> Any:
    s = raw.strip()
    if s == "null" or s == "None":
        return None
    if s == "true":
        return True
    if s == "false":
        return False
    if "/" in s:
        parts = s.split("/", 1)
        try:
            return Fraction(int(parts[0]), int(parts[1]))
        except ValueError:
            pass
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return Fraction(s)
    except ValueError:
        pass
    if s.startswith("'") and s.endswith("'") and len(s) >= 2:
        return Atom(s[1:-1])
    return s


def run_workbench_request(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Pure JSON request/response bridge for ``VD-website`` / workbench_server integration.

    Accepts:
        {
          "source": "<.vd text>",
          "name": "optional-name",
          "questions": ["query1", ...],
          "choices": {"stem": "label"},
          "wall_answers": {"stimulus": value_or_null},
          "sheets": {"obj_id": "prose text"},
          "enable_oracles": true,
          "fork_symbolic_branches": false
        }
    Returns Layers 0, 1, 2, and 3 sheet-blind audit in one JSON-serializable envelope.
    """
    source = str(payload["source"])
    name = str(payload.get("name", "workbench"))
    questions = list(payload.get("questions", []))
    choices = dict(payload.get("choices", {}))
    raw_walls = dict(payload.get("wall_answers", {}))
    raw_sheets = dict(payload.get("sheets", {}))
    enable_oracles = bool(payload.get("enable_oracles", True))
    fork_branches = bool(payload.get("fork_symbolic_branches", False))

    compiled = compile_dictionary(source, name=name)
    layer0 = audit_compiled_dictionary(compiled)

    wreg: Optional[WitnessRegistry] = None
    if raw_sheets:
        wreg = WitnessRegistry()
        for oid, text in raw_sheets.items():
            wreg.allocate(str(oid), str(text))

    wall_answers = {
        k: (_parse_scalar_arg(v) if isinstance(v, str) else v)
        for k, v in raw_walls.items()
    }
    handler = AutoHandler(
        choices=choices,
        wall_answers=wall_answers,
        witness_registry=wreg,
        oracle_registry=default_oracle_registry() if enable_oracles else None,
        fork_symbolic_branches=fork_branches,
    )

    response: dict[str, Any] = {
        "dictionary_id": compiled.dictionary_id,
        "layer0_static_audit": layer0.to_dict(),
    }

    if questions:
        res = run_program(compiled, questions, handler=handler, verify=True)
        hsets = [
            build_hypothesis_set(res.record, question_index=i, witness_state=res.witness_state).to_dict()
            for i in range(len(res.record.questions))
        ]
        reprobe = audit_sheet_blind_reprobe(res.record)
        response["answers"] = [display_term(a) for a in res.answers]
        response["layer1_derivation"] = res.record.to_dict()
        response["layer1_explain"] = explain(res.record)
        response["layer2_hypothesis_sets"] = hsets
        response["layer3_sheet_blind_audit"] = reprobe.to_dict()

    return response


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="vd_compiler", description="VD Compiler Prototype v2 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_audit = sub.add_parser("audit", help="Run Layer 0 static hypergraph/law-house/mode audit")
    p_audit.add_argument("file", help="Path to .vd dictionary file")
    p_audit.add_argument("--json", action="store_true", dest="as_json")

    p_run = sub.add_parser("run", help="Compile, execute, and replay-verify queries against a .vd file")
    p_run.add_argument("file", help="Path to .vd dictionary file")
    p_run.add_argument("questions", nargs="+", help="One or more query expressions")
    p_run.add_argument("--choice", action="append", default=[], help="stem=label policy pick")
    p_run.add_argument("--wall", action="append", default=[], help="stimulus=value wall answer")
    p_run.add_argument("--explain", action="store_true", help="Print offline Layer 1 because-trace")
    p_run.add_argument("--hypothesis", action="store_true", help="Print Layer 2 HypothesisSet summary")
    p_run.add_argument("--fork", action="store_true", help="Fork scoped ConditionalBranch on symbolic guards")
    p_run.add_argument("--json", action="store_true", dest="as_json")

    p_pres = sub.add_parser("present", help="Interactive schema-6 human reader session")
    p_pres.add_argument("file", help="Path to .vd dictionary file")
    p_pres.add_argument("questions", nargs="+", help="One or more query expressions")
    p_pres.add_argument("--choice", action="append", default=[], help="stem=label policy pick")

    args = parser.parse_args(argv)
    path = Path(args.file)
    source = path.read_text(encoding="utf-8")

    if args.cmd == "audit":
        report = audit_compiled_dictionary(source, name=path.stem)
        if args.as_json:
            print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
        else:
            print(report.format_summary())
        return 0

    choices: dict[str, str] = {}
    for item in args.choice:
        k, v = item.split("=", 1)
        choices[k.strip()] = v.strip()

    if args.cmd == "run":
        walls: dict[str, Any] = {}
        for item in args.wall:
            k, v = item.split("=", 1)
            walls[k.strip()] = _parse_scalar_arg(v)
        handler = AutoHandler(
            choices=choices,
            wall_answers=walls,
            oracle_registry=default_oracle_registry(),
            fork_symbolic_branches=args.fork,
        )
        res = run_program(source, args.questions, handler=handler, name=path.stem, verify=True)
        if args.as_json:
            out = {
                "answers": [display_term(a) for a in res.answers],
                "record": res.record.to_dict(),
                "hypothesis_sets": [
                    build_hypothesis_set(res.record, question_index=i).to_dict()
                    for i in range(len(res.record.questions))
                ],
            }
            print(json.dumps(out, indent=2, ensure_ascii=False))
            return 0
        for q, ans in zip(args.questions, res.answers):
            print(f"{q} = {display_term(ans)}")
        if args.explain:
            print("\n" + explain(res.record))
        if args.hypothesis:
            for i in range(len(res.record.questions)):
                print("\n" + build_hypothesis_set(res.record, question_index=i).format_summary())
        return 0

    if args.cmd == "present":
        def prompt_human(stim: str, is_cond: bool, is_wall: bool) -> str:
            kind_lbl = "COND (:then / :else)" if is_cond else ("WALL" if is_wall else "READ")
            return input(f"[{kind_lbl}] {stim}\n  > ").strip()

        handler = PresentHandler(respond=prompt_human, choices=choices, braced=True)
        res = run_program(source, args.questions, handler=handler, name=path.stem, verify=True)
        print("\n" + explain(res.record))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
