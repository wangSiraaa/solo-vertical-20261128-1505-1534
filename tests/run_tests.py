"""零依赖测试运行器：实现本仓库测试用到的 pytest 子集。

支持：
  - 模块级 test_* 函数；
  - 同名 fixture：conftest.py 与测试模块中返回值的 fixture 函数，
    按参数名注入；
  - pytest.raises(Exc) 上下文；
  - 简单的 assert 语句与 == / in / is 比较。

用法：python3 tests/run_tests.py
"""

from __future__ import annotations

import contextlib
import importlib.util
import inspect
import os
import sys
import traceback
from pathlib import Path


class _Raises:
    def __init__(self, expected):
        self.expected = expected
        self.value = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            raise AssertionError(f"未抛出预期异常 {self.expected.__name__}")
        if not issubclass(exc_type, self.expected):
            return False
        self.value = exc
        return True


class _PytestShim:
    raises = _Raises
    fixture = lambda func=None, *args, **kwargs: func if func is not None else (lambda f: f)


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _collect_fixtures(modules):
    fixtures = {}
    for module in modules:
        for attr_name, value in vars(module).items():
            if callable(value) and not attr_name.startswith("_"):
                sig = inspect.signature(value)
                if attr_name not in fixtures and all(
                    p.default is not inspect.Parameter.empty or True
                    for p in sig.parameters.values()
                ):
                    # 与测试函数区分：fixture 名不出现在 test_ 前缀里，
                    # 且在 conftest 中定义，或被测试函数以参数引用。
                    if module.__name__ == "conftest":
                        fixtures[attr_name] = value
    return fixtures


def _resolve(name, fixtures, cache):
    if name in cache:
        return cache[name]
    if name not in fixtures:
        raise KeyError(name)
    func = fixtures[name]
    kwargs = {
        param: _resolve(param, fixtures, cache)
        for param in inspect.signature(func).parameters
    }
    cache[name] = func(**kwargs)
    return cache[name]


def main() -> int:
    root = Path(__file__).resolve().parent
    sys.path.insert(0, str(root.parent))
    sys.modules.setdefault("pytest", _PytestShim)

    conftest = _load_module("conftest", root / "conftest.py")
    test_modules = [
        _load_module(path.stem, path)
        for path in sorted(root.glob("test_*.py"))
    ]
    fixtures = _collect_fixtures([conftest] + test_modules)

    passed = failed = 0
    failures = []
    for module in test_modules:
        for attr_name, value in sorted(vars(module).items()):
            if not attr_name.startswith("test_") or not callable(value):
                continue
            cache = {}
            try:
                kwargs = {
                    param: _resolve(param, fixtures, cache)
                    for param in inspect.signature(value).parameters
                }
                value(**kwargs)
                passed += 1
                print(f"PASS {module.__name__}.{attr_name}")
            except Exception:  # noqa: BLE001
                failed += 1
                failures.append((module.__name__, attr_name, traceback.format_exc()))
                print(f"FAIL {module.__name__}.{attr_name}")

    for module_name, test_name, tb in failures:
        print("\n" + "=" * 72)
        print(f"FAIL {module_name}.{test_name}")
        print(tb)
    print("\n" + "-" * 72)
    print(f"{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
