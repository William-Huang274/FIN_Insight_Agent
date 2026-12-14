"""Check a local source checkout without external services or paid calls."""

import argparse
import ast
import json
import os
import subprocess
import sys
from pathlib import Path


def declarations(source):
    """Compare Python tool interfaces, without importing a provider or executing project code."""
    tree = ast.parse(source)
    constants = {n.targets[0].id: n.value.value for n in tree.body if isinstance(n, ast.Assign)
                 and isinstance(n.targets[0], ast.Name) and isinstance(n.value, ast.Constant)}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for deco in node.decorator_list:
            target = deco.func if isinstance(deco, ast.Call) else deco
            kind = getattr(target, "id", getattr(target, "attr", ""))
            if kind not in ("tool", "when_available"):
                continue
            name = None
            if isinstance(deco, ast.Call):
                name = next((k.value for k in deco.keywords if k.arg == "name"), None)
                if name is None and kind == "tool" and deco.args:
                    name = deco.args[0]
            wire = getattr(name, "value", constants.get(getattr(name, "id", ""), node.name))
            yield node, deco, wire


def tools_in(source):
    return {(node.name, ast.dump(node.args), ast.dump(deco), wire)
            for node, deco, wire in declarations(source)}


def inventory(root, measurement=None):
    """List declarations separately, even when different roles expose the same name."""
    measured = {}
    if measurement:
        from coverage import CoverageData
        data = CoverageData(basename=str(measurement))
        data.read()
        measured = {Path(name).resolve(): set(data.lines(name) or ()) for name in data.measured_files()}
        if not any(root in p.parents for p in measured):
            raise ValueError("Coverage data must come from this checkout")
    groups = {}
    for path in (root / "tests/contracts").glob("*.json"):
        for group in json.loads(path.read_text(encoding="utf-8")):
            for entry in group.get("tools", []):
                groups.setdefault(entry, []).append(group["capability"])
    for folder in ("src", "apps"):
        for path in sorted((root / folder).rglob("*.py")):
            source = path.read_bytes()
            if b"tool" not in source and b"when_available" not in source:
                continue
            module = path.relative_to(root).as_posix()
            for node, deco, wire in declarations(source):
                key = module + "::" + node.name
                # Exclude registration and docstrings. One executed line is not a correctness test.
                body = node.body[1:] if ast.get_docstring(node) is not None else node.body
                lines = measured.get(path, set())
                hit = any(n.lineno <= i <= n.end_lineno for n in body for i in lines)
                yield dict(module=module, line=node.lineno, symbol=node.name, name=wire,
                           registered=groups.get(key, []), executed=hit if measurement else None)
            if b"StructuredTool" in source:
                for node in ast.walk(ast.parse(source)):
                    if isinstance(node, ast.Call) and ast.unparse(node.func) in (
                            "StructuredTool", "StructuredTool.from_function"):
                        name = next((ast.unparse(k.value) for k in node.keywords if k.arg == "name"), "")
                        yield dict(module=module, line=node.lineno, factory=name)


def contracts(root, base=None):
    registered, checks = set(), []
    for path in sorted((root / "tests/contracts").glob("*.json")):
        groups = json.loads(path.read_text(encoding="utf-8"))
        if not groups:
            raise ValueError(f"Empty contract file: {path}")
        for group in groups:
            if any(not group.get(k) for k in ("capability", "invariant", "sources", "checks")):
                raise ValueError(f"Incomplete contract: {path}")
            for name in group["sources"]:
                if not name.startswith(("src/", "apps/")) or not (root / name).is_file():
                    raise ValueError(f"Missing source: {name}")
            for tool in group.get("tools", []):
                module, symbol = tool.split("::")
                if module not in group["sources"] or symbol not in {
                    t[0] for t in tools_in((root / module).read_bytes())
                }:
                    raise ValueError(f"Missing registered tool: {tool}")
                registered.add((module, symbol))
            for check in group["checks"]:
                if not check.startswith("tests/") or not (root / check.split("::")[0]).is_file():
                    raise ValueError(f"Missing regression check: {check}")
                checks.append(check)
            print(f"{group['capability']}  {group['invariant']}", flush=True)
    if not checks:
        raise ValueError("No tool or data contract checks registered")
    if base:
        def git(*args):
            return subprocess.check_output(["git", *args], cwd=root)
        rev = git("rev-parse", "--verify", "--end-of-options", base + "^{commit}").decode().strip()
        paths = git("diff", "--no-renames", "--diff-filter=AM", "--name-only", "-z", rev,
                    "--", "src/", "apps/")
        paths += git("ls-files", "--others", "--exclude-standard", "-z", "--", "src/", "apps/")
        for name in sorted(set(paths.decode().split("\0"))):
            if not name.endswith(".py"):
                continue
            current = tools_in((root / name).read_bytes())
            if current:
                previous = git("show", f"{rev}:{name}") if git("ls-tree", rev, "--", name) else b""
                for symbol, *_ in current - tools_in(previous):
                    if (name, symbol) not in registered:
                        raise ValueError(f"Register changed tool and its delivery checks: {name}::{symbol}")
    return list(dict.fromkeys(checks))


def verify_contracts(root, base):
    import pytest

    class Results:
        def __init__(self):
            self.passed, self.skipped = set(), set()

        def pytest_runtest_logreport(self, report):
            if report.skipped or hasattr(report, "wasxfail"):
                self.skipped.add(report.nodeid)
            if report.when == "call" and report.passed:
                self.passed.add(report.nodeid)

    checks = contracts(root, base)
    results = Results()
    rc = pytest.main(["-q", "--tb=short", "-p", "no:cacheprovider", *checks], plugins=[results])
    if rc:
        return int(rc)
    for target in checks:
        if not any(node == target or node.startswith((target + "::", target + "[")) for node in results.passed):
            raise RuntimeError(f"Registered check did not pass: {target}")
    if results.skipped:
        raise RuntimeError(f"Skipped or expected failures in required checks: {sorted(results.skipped)}")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", action="store_true", help="Print tool declarations and dynamic factories as JSON.")
    parser.add_argument("--measurement", type=Path, help="Optional coverage.py data from this same checkout.")
    parser.add_argument("--contracts", action="store_true", help="Run this checkout's registered offline checks.")
    parser.add_argument("--base", help="Also check changed Python @tool interfaces since this Git revision.")
    parser.add_argument("--output-directory", type=Path, help="Export a synthetic sample into a new directory.")
    args = parser.parse_args()
    if args.inventory:
        if args.contracts or args.base or args.output_directory:
            parser.error("Run inventory separately")
        print(json.dumps(list(inventory(Path(__file__).resolve().parents[2], args.measurement)), indent=2))
        return
    if args.measurement:
        parser.error("--measurement requires --inventory")
    if args.base and not args.contracts:
        parser.error("--base requires --contracts")
    if args.contracts:
        if args.output_directory:
            parser.error("Run report export separately from contract checks")
        root = Path(__file__).resolve().parents[2]
        os.chdir(root)
        raise SystemExit(verify_contracts(root, args.base))
    from fastapi.testclient import TestClient
    from apps.workbench.backend.app import create_unconfigured_app

    with TestClient(create_unconfigured_app()) as client:
        health = client.get("/api/health")
        health.raise_for_status()
        if health.json().get("status") != "ok":
            raise RuntimeError("Workbench health check failed")
        if client.get("/api/readiness").status_code != 503:
            raise RuntimeError("An unconfigured checkout must report its missing services")
    if args.output_directory:
        subprocess.run([sys.executable, "-m", "scripts.dev.export_synthetic_report",
                        "--output-directory", str(args.output_directory)], check=True)
    print("Workbench HTTP smoke check passed.")


if __name__ == "__main__":
    main()
