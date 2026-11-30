"""一次性静态检查：未使用导入（AST 实现，仅标准库）。"""

import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
files = sorted((ROOT / "doc_boundary").glob("*.py")) + sorted(
    (ROOT / "tests").glob("*.py")
)
problems = 0
for path in files:
    tree = ast.parse(path.read_text())
    imported = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                imported[alias.asname or alias.name] = node.lineno
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imported[(alias.asname or alias.name).split(".")[0]] = node.lineno
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    used |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    unused = {
        name: line
        for name, line in imported.items()
        if name not in used and name != "annotations"
    }
    # 白名单：
    # - 包 __init__ 的导入本身就是公开 API 重导出；
    # - 测试模块的 _bootstrap 仅为 sys.path 副作用导入（带 noqa 标记）。
    if path.name == "__init__.py":
        unused = {}
    else:
        unused = {
            name: line for name, line in unused.items() if name != "_bootstrap"
        }
    if unused:
        problems += 1
        print(path.relative_to(ROOT), unused)
print("AST_CHECK_DONE problems=", problems)
