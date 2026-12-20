"""Linter por AST (substitui o pyflakes, que não está disponível): acha NOMES INDEFINIDOS e imports de nomes que não existem nos módulos do próprio projeto.
Usado nos arquivos da interface, que não podem ser executados com Qt real neste ambiente."""
from __future__ import annotations

import ast
import builtins
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILTINS = set(dir(builtins)) | {"__file__", "__name__", "__doc__"}


def module_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in tree.body:
        for sub in ast.walk(node) if isinstance(node, (ast.If, ast.Try, ast.With)) else [node]:
            if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(sub.name)
            elif isinstance(sub, ast.Import):
                names.update((a.asname or a.name).split(".")[0] for a in sub.names)
            elif isinstance(sub, ast.ImportFrom):
                names.update(a.asname or a.name for a in sub.names)
            elif isinstance(sub, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                for t in (sub.targets if isinstance(sub, ast.Assign) else [sub.target]):
                    for n in ast.walk(t):
                        if isinstance(n, ast.Name):
                            names.add(n.id)
            elif isinstance(sub, (ast.For, ast.With)):
                for n in ast.walk(sub):
                    if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                        names.add(n.id)
    return names


class Scope(ast.NodeVisitor):
    def __init__(self, glob: set[str], problems: list, path: str) -> None:
        self.stack: list[set[str]] = [glob]
        self.problems, self.path = problems, path

    def _locals(self, fn) -> set[str]:
        loc: set[str] = set()
        a = fn.args
        for arg in a.posonlyargs + a.args + a.kwonlyargs + ([a.vararg] if a.vararg else []) + ([a.kwarg] if a.kwarg else []):
            loc.add(arg.arg)
        for n in ast.walk(fn):
            if n is fn:
                continue
            if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
                loc.add(n.id)
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                loc.add(n.name)
            elif isinstance(n, ast.ExceptHandler) and n.name:
                loc.add(n.name)
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                loc.update((al.asname or al.name).split(".")[0] for al in n.names)
            elif isinstance(n, (ast.Global, ast.Nonlocal)):
                loc.update(n.names)
            elif isinstance(n, ast.arg):
                loc.add(n.arg)
        return loc

    def visit_FunctionDef(self, node):
        for d in node.decorator_list:
            self.visit(d)
        for dflt in node.args.defaults + [d for d in node.args.kw_defaults if d]:
            self.visit(dflt)
        self.stack.append(self._locals(node))
        for stmt in node.body:
            self.visit(stmt)
        self.stack.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Lambda(self, node):
        self.stack.append({a.arg for a in node.args.args + node.args.kwonlyargs + node.args.posonlyargs} |
                          ({node.args.vararg.arg} if node.args.vararg else set()) | ({node.args.kwarg.arg} if node.args.kwarg else set()))
        self.visit(node.body)
        self.stack.pop()

    def _comp(self, node):
        loc = set()
        for g in node.generators:
            for n in ast.walk(g.target):
                if isinstance(n, ast.Name):
                    loc.add(n.id)
        self.stack.append(loc)
        self.generic_visit(node)
        self.stack.pop()

    visit_ListComp = visit_SetComp = visit_GeneratorExp = visit_DictComp = _comp

    def visit_ClassDef(self, node):
        for b in node.bases:
            self.visit(b)
        loc = set()
        for n in node.body:
            for sub in ast.walk(n) if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) else [n]:
                if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                    loc.add(sub.id)
                elif isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    loc.add(sub.name)
        self.stack.append(loc)
        for stmt in node.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # métodos NÃO enxergam o escopo da classe (só global/locais): removemos o escopo da classe durante o corpo
                cls_scope = self.stack.pop()
                self.visit(stmt)
                self.stack.append(cls_scope)
            else:
                self.visit(stmt)
        self.stack.pop()

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load):
            if node.id not in BUILTINS and not any(node.id in s for s in self.stack):
                self.problems.append(f"{self.path}:{node.lineno}: nome indefinido '{node.id}'")


def check_file(path: Path) -> list[str]:
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src, str(path))
    problems: list[str] = []
    Scope(module_names(tree), problems, str(path.relative_to(ROOT))).visit(tree)
    # imports de nomes do próprio projeto precisam existir
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0 and node.module.split(".")[0] in {p.name for p in ROOT.iterdir() if p.is_dir()}:
            target = ROOT.joinpath(*node.module.split("."))
            f = target.with_suffix(".py") if target.with_suffix(".py").exists() else target / "__init__.py"
            if f.exists():
                names = module_names(ast.parse(f.read_text(encoding="utf-8")))
                for a in node.names:
                    if a.name != "*" and a.name not in names and not (target.is_dir() and (target / (a.name + ".py")).exists()):
                        problems.append(f"{path.relative_to(ROOT)}:{node.lineno}: '{a.name}' não existe em {node.module}")
    return problems


def run(dirs=("ui", "timeline", "app", "editor", "media", "analysis", "ai", "audio", "render", "preview", "history", "hardware", "projects", "cache"), extra=("main.py",)) -> list[str]:
    out: list[str] = []
    files = [p for d in dirs for p in sorted((ROOT / d).glob("*.py"))] + [ROOT / e for e in extra if (ROOT / e).exists()]
    for f in files:
        try:
            out += check_file(f)
        except SyntaxError as exc:
            out.append(f"{f}: erro de sintaxe: {exc}")
    return out


if __name__ == "__main__":
    probs = run()
    print("\n".join(probs) if probs else "lint: nenhum problema")
    sys.exit(1 if probs else 0)
