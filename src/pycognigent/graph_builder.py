"""Build a static graph from Python source without importing the target package."""

import ast
import os
import tokenize
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import networkx as nx

IGNORED = {".git", ".venv", "venv", "__pycache__", ".tox", ".nox", "node_modules"}


@dataclass
class RepositoryGraph:
    graph: nx.DiGraph = field(default_factory=nx.DiGraph)
    diagnostics: dict[str, str] = field(default_factory=dict)
    spans: dict[str, list[str]] = field(default_factory=dict)

    root: Path | None = None

    def locate(self, path: str, line: int) -> str | None:
        """Return the innermost indexed symbol for a 1-based repository-relative line."""
        for node in self.spans.get(path, ()):
            data = self.graph.nodes[node]
            if data["start"] <= line <= data["end"]:
                return node
        return None


@dataclass(frozen=True)
class Imported:
    dotted: str


class Definitions(ast.NodeVisitor):
    """First pass: register lexical scopes and collect simple bindings."""

    def __init__(self, index, path, module, lines):
        self.index = index
        self.path = path
        self.module = module
        self.scope = path
        self.nodes = {}
        self.parents = {}
        self.bindings = defaultdict(dict)
        self.receivers = {}
        self.add_node(path, "file", "", 1, lines)

    def add_node(self, node, kind, qualname, start, end):
        self.index.graph.add_node(
            node,
            kind=kind,
            path=self.path,
            qualname=qualname,
            start=start,
            end=end,
            imports=[],
            role_facts=[],
        )
        self.index.spans.setdefault(self.path, []).append(node)

    def bind(self, name, value):
        names = self.bindings[self.scope]
        names[name] = value if name not in names or names[name] == value else None

    def visit_Name(self, node):
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.bind(node.id, None)

    def visit_Import(self, node):
        self.index.graph.nodes[self.scope]["imports"].append(ast.unparse(node))
        for alias in node.names:
            name = alias.name.split(".")[0]
            self.bind(
                alias.asname or name, Imported(alias.name if alias.asname else name)
            )

    def visit_ImportFrom(self, node):
        self.index.graph.nodes[self.scope]["imports"].append(ast.unparse(node))
        package = self.module.split(".")
        if Path(self.path).name != "__init__.py":
            package.pop()
        if node.level > len(package):
            return
        prefix = package[: len(package) - node.level + 1] if node.level else []
        if node.module:
            prefix.append(node.module)
        for alias in node.names:
            self.bind(
                alias.asname or alias.name, Imported(".".join([*prefix, alias.name]))
            )

    def definition(self, node):
        graph = self.index.graph
        parent = self.scope
        qualname = ".".join(filter(None, [graph.nodes[parent]["qualname"], node.name]))
        key = f"{self.path}::{qualname}@{node.lineno}"
        is_class = isinstance(node, ast.ClassDef)
        start = min([node.lineno, *(d.lineno for d in node.decorator_list)])
        self.add_node(
            key, "class" if is_class else "function", qualname, start, node.end_lineno
        )
        signature = (
            ", ".join(ast.unparse(base) for base in node.bases)
            if is_class
            else ast.unparse(node.args)
        )
        graph.nodes[key].update(
            signature=signature, docstring=ast.get_docstring(node) or ""
        )
        graph.add_edge(
            parent, key, evidence=[{"kind": "CONTAINS", "line": node.lineno}]
        )
        self.parents[key] = parent
        self.nodes[node] = key
        self.bind(node.name, key)
        self.scope = key
        if not is_class:
            args = node.args
            positional = args.posonlyargs + args.args
            for arg in [*positional, *args.kwonlyargs, args.vararg, args.kwarg]:
                if arg:
                    self.bind(arg.arg, None)
            if (
                graph.nodes[parent]["kind"] == "class"
                and positional
                and positional[0].arg in {"self", "cls"}
                and not any(
                    ast.unparse(d).split(".")[-1] == "staticmethod"
                    for d in node.decorator_list
                )
            ):
                self.receivers[key] = positional[0].arg
        for statement in node.body:
            self.visit(statement)
        self.scope = parent

    visit_ClassDef = visit_AsyncFunctionDef = visit_FunctionDef = definition


class Relationships(ast.NodeVisitor):
    """Second pass: resolve direct calls and attach line-level evidence."""

    def __init__(self, defs, exports):
        self.defs = defs
        self.graph = defs.index.graph
        self.exports = exports
        self.scope = defs.path
        self.handlers = []

    def record(self, target, kind, line, **details):
        if not target:
            return
        if not self.graph.has_edge(self.scope, target):
            self.graph.add_edge(self.scope, target, evidence=[])
        self.graph[self.scope][target]["evidence"].append(
            dict(kind=kind, line=line, **details)
        )

    def receiver_attribute(self, node):
        return (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == self.defs.receivers.get(self.scope)
        )

    def resolve(self, expr):
        parts = []
        while isinstance(expr, ast.Attribute):
            parts.append(expr.attr)
            expr = expr.value
        if not isinstance(expr, ast.Name):
            return None
        scope = self.scope
        if expr.id == self.defs.receivers.get(scope):
            target = self.defs.parents[scope]
        else:
            while expr.id not in self.defs.bindings[scope]:
                scope = self.defs.parents.get(scope)
                while scope and self.graph.nodes[scope]["kind"] == "class":
                    scope = self.defs.parents[scope]
                if scope is None:
                    return None
            target = self.defs.bindings[scope][expr.id]
        if isinstance(target, Imported):
            return self.exports.get(".".join([target.dotted, *reversed(parts)]))
        for part in reversed(parts):
            if target is None or self.graph.nodes[target]["kind"] != "class":
                return None
            target = self.defs.bindings[target].get(part)
            if isinstance(target, Imported):
                target = self.exports.get(target.dotted)
        return target

    def definition(self, node):
        parent, handlers = self.scope, self.handlers
        bases = [(base, self.resolve(base)) for base in getattr(node, "bases", ())]
        self.scope = self.defs.nodes[node]
        self.handlers = []
        for base, target in bases:
            if target and self.graph.nodes[target]["kind"] == "class":
                self.record(target, "INHERITS", base.lineno)
        for statement in node.body:
            self.visit(statement)
        self.scope, self.handlers = parent, handlers

    visit_ClassDef = visit_AsyncFunctionDef = visit_FunctionDef = definition

    def visit_Try(self, node):
        for handler in node.handlers:
            exception = ast.unparse(handler.type) if handler.type else "any exception"
            self.graph.nodes[self.scope]["role_facts"].append(f"handles {exception}")
        previous = self.handlers
        self.handlers = [*node.handlers, *previous]
        for statement in node.body:
            self.visit(statement)
        self.handlers = previous
        for statement in [*node.handlers, *node.orelse, *node.finalbody]:
            self.visit(statement)

    visit_TryStar = visit_Try

    def visit_Call(self, node):
        if isinstance(node.func, (ast.Name, ast.Attribute)):
            self.graph.nodes[self.scope]["role_facts"].append(
                f"calls {ast.unparse(node.func)}"
            )
        target = self.resolve(node.func)
        if target:
            self.record(target, "CALLS", node.lineno)
            for handler in self.handlers:
                name = ast.unparse(handler.type) if handler.type else "*"
                self.record(
                    target,
                    "HANDLES_EXCEPTION",
                    node.lineno,
                    handler_line=handler.lineno,
                    exception=name,
                )
        if target and self.receiver_attribute(node.func):
            for argument in [*node.args, *node.keywords]:
                self.visit(argument)
        else:
            self.generic_visit(node)

    def visit_Raise(self, node):
        exc = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
        if isinstance(exc, (ast.Name, ast.Attribute)):
            name = ast.unparse(exc)
            self.graph.nodes[self.scope]["role_facts"].append(f"raises {name}")
            for handler in self.handlers:
                types = (
                    handler.type.elts
                    if isinstance(handler.type, ast.Tuple)
                    else [handler.type]
                )
                if any(t is None or ast.unparse(t) == name for t in types):
                    self.record(
                        self.scope,
                        "HANDLES_EXCEPTION",
                        node.lineno,
                        handler_line=handler.lineno,
                        exception=name,
                    )
                    break
        self.generic_visit(node)

    def visit_Attribute(self, node):
        if self.receiver_attribute(node):
            kind = "READS_STATE" if isinstance(node.ctx, ast.Load) else "MUTATES_STATE"
            self.graph.nodes[self.scope]["role_facts"].append(
                f"{kind.lower()} {node.attr}"
            )
            self.record(
                self.defs.parents[self.scope], kind, node.lineno, attribute=node.attr
            )
        self.generic_visit(node)


def build_graph(root: str | Path) -> RepositoryGraph:
    root = Path(root)
    if not root.is_dir():
        raise NotADirectoryError(root)
    index = RepositoryGraph(root=root.resolve())
    modules = []
    exports = {}
    for directory, folders, files in os.walk(root):
        folders[:] = sorted(
            d for d in folders if d not in IGNORED and not d.startswith(".")
        )
        for filename in sorted(files):
            path = Path(directory, filename)
            if path.suffix != ".py" or path.is_symlink() or not path.is_file():
                continue
            relative = path.relative_to(root)
            key = relative.as_posix()
            try:
                with tokenize.open(path) as stream:
                    source = stream.read()
                tree = ast.parse(source, filename=key)
            except (
                OSError,
                UnicodeError,
                SyntaxError,
                ValueError,
                RecursionError,
            ) as exc:
                index.diagnostics[key] = str(exc)
                continue
            parts = list(relative.with_suffix("").parts)
            if parts[0] == "src":
                parts.pop(0)
            if parts and parts[-1] == "__init__":
                parts.pop()
            module = ".".join(parts)
            defs = Definitions(index, key, module, len(source.splitlines()))
            index.graph.nodes[key]["docstring"] = ast.get_docstring(tree) or ""
            defs.visit(tree)
            for symbol in defs.nodes.values():
                name = ".".join(
                    filter(None, [module, index.graph.nodes[symbol]["qualname"]])
                )
                exports[name] = symbol if name not in exports else None
            modules.append((defs, tree))

            # Break equal-span ties in favor of definitions over the enclosing file.
            def span_order(symbol):
                data = index.graph.nodes[symbol]
                return (data["end"] - data["start"], data["kind"] == "file", symbol)

            index.spans[key].sort(key=span_order)
    for defs, tree in modules:
        Relationships(defs, exports).visit(tree)
    return index
