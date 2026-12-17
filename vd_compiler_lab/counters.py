"""Translate a two-counter machine into ordinary entries. No machine runtime."""


def entries(instructions):
    """Targets are zero-based. A 'dec' gives the zero target first."""
    def jump(target, x="x", y="y"):
        if type(target) is not int or not 0 <= target < len(instructions):
            raise ValueError("Invalid jump target")
        return f"pc{target}({x}, {y})"

    lines = []
    for i, instruction in enumerate(instructions):
        match instruction:
            case ("inc", ("x" | "y") as c, target):
                body = jump(target, **{c: f"{c} + 1"})
            case ("dec", ("x" | "y") as c, zero, positive):
                step = jump(positive, **{c: f"{c} - 1"})
                body = f"{jump(zero)} if {c} == 0 else {step}"
            case ("halt",):
                body = "x"
            case _:
                raise ValueError(f"Invalid instruction {i}")
        lines.append(f"pc{i}(x, y) = {body}")
    return "\n".join(lines)


TRANSFER = [("dec", "y", 2, 1), ("inc", "x", 0), ("halt",)]


if __name__ == "__main__":
    print(entries(TRANSFER))
