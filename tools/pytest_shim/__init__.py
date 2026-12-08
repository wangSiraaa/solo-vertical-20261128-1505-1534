"""A tiny, dependency-free subset of pytest used when pytest is unavailable.

It implements just enough of the API the exercise's tests use:
``pytest.fixture`` (with function-scoped, request-by-name injection),
``pytest.raises``, and ``pytest.mark``-free collection of ``test_*`` functions.

Run with ``python -m tools.pytest_shim tests``.
"""

from __future__ import annotations

import contextlib
import importlib.util
import inspect
import sys
import traceback
from pathlib import Path

_FIXTURES: dict[str, object] = {}


def fixture(func=None, **kwargs):
    def register(f):
        _FIXTURES[f.__name__] = f
        return f

    if func is not None:
        return register(func)
    return register


class _Raises:
    def __init__(self, exc, match=None):
        self.exc = exc
        self.match = match
        self.value = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            raise AssertionError(f"DID NOT RAISE {self.exc}")
        if not issubclass(exc_type, self.exc):
            return False
        self.value = exc
        if self.match is not None and self.match not in str(exc):
            raise AssertionError(
                f"exception {exc!r} does not match {self.match!r}"
            )
        return True


def raises(exc, match=None):
    return _Raises(exc, match)


class mark:  # noqa: N801 - mirror pytest's lowercase namespace
    @staticmethod
    def parametrize(*a, **k):  # pragma: no cover - not needed here
        def deco(f):
            return f

        return deco


def _load_module(path: Path):
    name = path.stem
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _resolve(name, cache, stack):
    if name in cache:
        return cache[name]
    if name in stack:
        raise RuntimeError(f"recursive fixture {name}")
    if name not in _FIXTURES:
        raise LookupError(f"unknown fixture {name}")
    fn = _FIXTURES[name]
    stack.add(name)
    kwargs = {
        p: _resolve(p, cache, stack)
        for p in inspect.signature(fn).parameters
    }
    value = fn(**kwargs)
    stack.discard(name)
    cache[name] = value
    return value


def run(paths: list[str]) -> int:
    # Make the project importable.
    root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(root))
    test_files: list[Path] = []
    for p in paths:
        pp = Path(p)
        if pp.is_dir():
            test_files.extend(sorted(pp.glob("test_*.py")))
        else:
            test_files.append(pp)

    total = failed = 0
    failures = []
    for tf in test_files:
        module = _load_module(tf.resolve())
        for name, obj in sorted(vars(module).items()):
            if not name.startswith("test_") or not callable(obj):
                continue
            total += 1
            cache: dict[str, object] = {}
            try:
                params = inspect.signature(obj).parameters
                kwargs = {
                    p: _resolve(p, cache, set()) for p in params
                }
                obj(**kwargs)
                print(f"PASS {tf.name}::{name}")
            except Exception:
                failed += 1
                failures.append((tf.name, name, traceback.format_exc()))
                print(f"FAIL {tf.name}::{name}")

    print(f"\n{total - failed} passed, {failed} failed, {total} total")
    for fname, name, tb in failures:
        print(f"\n=== {fname}::{name} ===")
        print(tb)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    args = sys.argv[1:] or ["tests"]
    raise SystemExit(run(args))
