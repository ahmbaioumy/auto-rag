"""Plain text of what was read out of macros: steps, queries, holes, files, calls."""
from __future__ import annotations

from autorag.engine.rule_vba import VBAResult

_HOLE = {"cell": "value of a cell", "parameter": "value given by the caller", "function": "result of a function or calculation",
         "variable": "value only known while the macro runs", "secret": "secret, removed"}


def _steps(steps) -> list[str]:
    """Long runs of plain work (values set, cells written) are one line; reading, sending and branching stay."""
    shown: list[str] = []
    run: list[tuple[int, str]] = []

    def close() -> None:
        if len(run) > 4:
            written = sum(text.startswith("writes cell") for _, text in run)
            names = sorted({text[5:] for _, text in run if text.startswith("sets ")})
            parts = ([f"writes cells {written} times"] if written else []) + (["sets " + ", ".join(names)] if names else [])
            shown.append(f"    lines {run[0][0]}-{run[-1][0]}: " + "; ".join(parts))
        else:
            shown.extend(f"    line {line}: {text}" for line, text in run)
        run.clear()

    previous = None
    for step in steps:
        if step == previous:
            continue
        previous = step
        line, text = step
        if text.startswith(("sets ", "writes cell")):
            run.append(step)
        else:
            close()
            shown.append(f"    line {line}: {text}")
    close()
    return shown


def render(result: VBAResult) -> str:
    lines: list[str] = []
    for procedure in result.procedures:
        lines.append(f"PROCEDURE {procedure.name}  ({procedure.module}, lines {procedure.start_line}-{procedure.end_line})")
        if procedure.parameters:
            lines.append("  given by the caller: " + ", ".join(item[0] for item in procedure.typed_parameters))
        lines.append("  Steps:")
        lines.extend(_steps(procedure.steps))
        for title, values in (("Sheets", procedure.sheets), ("Named ranges", procedure.named_ranges),
                              ("Files", procedure.files), ("Calls", procedure.calls)):
            if values:
                lines.append(f"  {title}: " + ", ".join(values))
        lines.append("")
    lines.append("QUERIES")
    for number, query in enumerate(result.queries, 1):
        state = "read completely" if query.state == "resolved" else "NOT complete"
        lines.append(f"  {number}. {state}  [{query.procedure}, {query.locator}]")
        lines.append("     " + query.text.replace("\r\n", " / "))
        for hole in query.holes:
            lines.append(f"     missing: {hole.name} - {_HOLE[hole.kind]} ({hole.locator})")
        for alternative in query.alternatives:
            lines.append(f"     or ({alternative.condition}): " + alternative.text.replace("\r\n", " / "))
    if not result.queries:
        lines.append("  none")
    lines.append("")
    lines.append(f"Secrets removed: {result.removed_secret_count}")
    lines.append("Not read: " + (", ".join(result.limitations) if result.limitations else "nothing"))
    return "\n".join(lines) + "\n"
