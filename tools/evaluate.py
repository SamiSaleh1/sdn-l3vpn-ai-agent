"""Measure the agent: create each prepared failure, ask each model, and save the answers.

Usage: python tools/evaluate.py                                      (everything)
       python tools/evaluate.py --failures healthy,wrong-as --models claude-haiku-5-5
       python tools/evaluate.py --report                             (only show the results)

Nothing is ever applied by the agent here. The results are in the folder evaluation/, and the
same command continues a measurement that was stopped. The lab, the controller and the keys must
be ready, as for tools/failures.py and agent/diagnose.py.
"""
import argparse
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from failures import FAILURES, LabError, break_vpn, repair_vpn  # noqa: E402
from mcp import Client  # noqa: E402

from agent.connection import server_parameters  # noqa: E402
from agent.diagnose import Log, diagnose  # noqa: E402
from agent.models import MODELS  # noqa: E402
from controller.gnmi import RouterError  # noqa: E402

FOLDER = ROOT / "evaluation"
QUESTION = "Why can't site A reach site B in VPN cust-a?"
SETTLE_SECONDS = 30  # the protocols finish their reaction before the first question


def judge(name: str, proposal: dict | None) -> str:
    """Compare a proposal with the expected one. The text of the answer is not judged here."""
    expected = FAILURES[name].expected()
    if not proposal:
        return "missing" if expected else "correct"
    if not expected:
        return "unwanted"
    changes_service = any(change["now"] != change["new"] for change in proposal["service-changes"])
    same = _changes(proposal["router-changes"]) == _changes(expected)
    return "correct" if same and not changes_service else "wrong"


def _changes(routers: dict[str, list[dict]]) -> set[tuple[str, str, str]]:
    """The old value is left out: a router can write it in another way."""
    return {(pe, change["path"], str(change["new"])) for pe, changes in routers.items() for change in changes}


def ask(model: str, folder: Path, max_cost: float) -> tuple[dict, str]:
    log = Log(folder / "logs", model)

    async def start() -> dict:
        async with Client(server_parameters()) as tools:
            return await diagnose(QUESTION, model, tools, log, max_cost)

    return asyncio.run(start()), log.path.name


def load(folder: Path) -> list[dict]:
    file = folder / "results.jsonl"
    return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()] if file.exists() else []


def spent(results: list[dict], model: str) -> float:
    """Cost of all the models of the same company: they use the same credit."""
    company = MODELS[model].company
    return sum(result["cost"] for result in results if MODELS[result["model"]].company == company)


def measure(names: list[str], models: list[str], repeat: int, budget: float, folder: Path) -> bool:
    """Return True if every answer was obtained."""
    folder.mkdir(parents=True, exist_ok=True)
    results = load(folder)
    done = {(result["failure"], result["model"], result["repeat"]) for result in results}
    active, complete = list(models), True
    for position, name in enumerate(names):
        # Another model starts each time, so that no model always reads the routers first.
        order = models[position % len(models) :] + models[: position % len(models)]
        todo = [(n, model) for n in range(1, repeat + 1) for model in order if (name, model, n) not in done]
        if not any(model in active for _, model in todo):
            complete &= not todo
            continue
        print(f"\n{name}: creating the failure...", flush=True)
        try:
            repair_vpn()
            break_vpn(name)
        except (LabError, RouterError, OSError, subprocess.CalledProcessError) as err:
            print(f"  SKIPPED: {err}", flush=True)
            complete = False
            continue
        time.sleep(SETTLE_SECONDS)
        for number, model in todo:
            if model in active and spent(results, model) >= budget:
                print(f"  {model}: stopped, US${budget:.2f} are spent for this company", flush=True)
                active.remove(model)
            if model not in active:
                complete = False
                continue
            summary, log = ask(model, folder, max_cost=0.30)
            if summary["unavailable"]:
                print(f"  {model}: stopped. {summary['problem']}", flush=True)
                active.remove(model)
                complete = False
                continue
            result = {"failure": name, "repeat": number, "judgement": judge(name, summary["proposal"])}
            results.append(result | summary | {"log": log})
            with (folder / "results.jsonl").open("a", encoding="utf-8") as file:
                file.write(json.dumps(results[-1], ensure_ascii=False) + "\n")
            print(
                f"  {model:20}proposal {result['judgement']:10}{summary['seconds']:5.1f} s  "
                f"${summary['cost']:.4f}  {summary['problem']}", flush=True,
            )  # fmt: skip
    try:
        repair_vpn()
    except (LabError, RouterError, OSError, subprocess.CalledProcessError) as err:
        print(f"The last repair failed: {err}")
    return complete


def report(results: list[dict]) -> str:
    """Two tables in Markdown: one line per model, then one line per failure."""
    models = [model for model in MODELS if any(result["model"] == model for result in results)]
    lines = [
        "| Model | Answers | Correct proposals | Mean time | Mean cost | Total cost |",
        "|---|---|---|---|---|---|",
    ]
    for model in models:
        own = [result for result in results if result["model"] == model]
        good, cost = sum(_good(result) for result in own), sum(result["cost"] for result in own)
        seconds = sum(result["seconds"] for result in own) / len(own)
        lines.append(
            f"| {model} | {len(own)} | {good} ({good / len(own):.0%}) | {seconds:.1f} s "
            f"| ${cost / len(own):.4f} | ${cost:.4f} |"
        )
    lines += ["", f"| Failure | {' | '.join(models)} |", "|---" * (len(models) + 1) + "|"]
    for name in FAILURES:
        cells = [
            ", ".join(
                result["judgement"] if not result["problem"] else "no conclusion"
                for result in results
                if (result["failure"], result["model"]) == (name, model)
            )
            for model in models
        ]
        if any(cells):
            lines.append(f"| {name} | {' | '.join(cells)} |")
    return "\n".join(lines)


def _good(result: dict) -> bool:
    return result["judgement"] == "correct" and not result["problem"]


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Measure the agent on the prepared failures.")
    parser.add_argument("--failures", default=",".join(FAILURES))
    parser.add_argument("--models", default=",".join(MODELS))
    parser.add_argument("--repeat", type=int, default=1, help="answers of each model for each failure")
    parser.add_argument("--budget", type=float, default=3.0, help="limit for each company, in US dollars")
    parser.add_argument("--folder", type=Path, default=FOLDER)
    parser.add_argument("--report", action="store_true", help="only show the results")
    options = parser.parse_args(arguments)
    names, models = options.failures.split(","), options.models.split(",")
    if unknown := (set(names) - set(FAILURES)) | (set(models) - set(MODELS)):
        parser.error(f"unknown: {', '.join(sorted(unknown))}")
    complete = options.report or measure(names, models, options.repeat, options.budget, options.folder)
    print(f"\n{report(load(options.folder))}")
    if not complete:
        print("\nSome answers are missing. Run the same command again to ask only for them.")
    return 0 if complete else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
