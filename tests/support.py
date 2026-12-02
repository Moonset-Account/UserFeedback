"""Shared synthetic builders for the stack-map test suite.

Everything here is local synthetic data: a small single-inheritance type
tree that includes both reference subtypes and the exception hierarchy used
by the exception-range tests.
"""

from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from stackmap.model import (  # noqa: E402
    ExceptionRange,
    Instruction as Ins,
    LocalDecl,
    Program,
)
from stackmap.types import INT, RefType, Type, TypeHierarchy  # noqa: E402

#: Synthetic single-inheritance tree (JVM-style internal names).
PARENTS = {
    "java/lang/Object": None,
    "java/lang/Throwable": "java/lang/Object",
    "java/lang/Exception": "java/lang/Throwable",
    "java/io/IOException": "java/lang/Exception",
    "java/io/FileNotFoundException": "java/io/IOException",
    "java/lang/RuntimeException": "java/lang/Exception",
    "java/util/AbstractList": "java/lang/Object",
    "java/util/ArrayList": "java/util/AbstractList",
    "java/util/LinkedList": "java/util/AbstractList",
    "com/example/Widget": "java/lang/Object",
    "com/example/Button": "com/example/Widget",
}

TREE = TypeHierarchy(PARENTS)

OBJECT = RefType("java/lang/Object")
THROWABLE = RefType("java/lang/Throwable")
EXCEPTION = RefType("java/lang/Exception")
IOEX = RefType("java/io/IOException")
FNFE = RefType("java/io/FileNotFoundException")
RUNTIME = RefType("java/lang/RuntimeException")
ABSTRACT_LIST = RefType("java/util/AbstractList")
ARRAY_LIST = RefType("java/util/ArrayList")
LINKED_LIST = RefType("java/util/LinkedList")
WIDGET = RefType("com/example/Widget")
BUTTON = RefType("com/example/Button")


def tree(parents=None, *, strict=True):
    return TypeHierarchy(dict(PARENTS if parents is None else parents), strict_tree=strict)


# -- instruction shorthands -------------------------------------------------

def iconst(value: int) -> Ins:
    return Ins("iconst", value=value)


def iadd() -> Ins:
    return Ins("iadd")


def isub() -> Ins:
    return Ins("isub")


def imul() -> Ins:
    return Ins("imul")


def ineg() -> Ins:
    return Ins("ineg")


def iload(slot: int) -> Ins:
    return Ins("iload", slot=slot)


def istore(slot: int) -> Ins:
    return Ins("istore", slot=slot)


def aload(slot: int) -> Ins:
    return Ins("aload", slot=slot)


def astore(slot: int) -> Ins:
    return Ins("astore", slot=slot)


def newref(name: str | RefType) -> Ins:
    t = name if isinstance(name, RefType) else RefType(name)
    return Ins("new", type=t)


def goto(label: str) -> Ins:
    return Ins("goto", target=label)


def ifop(op: str, target: str) -> Ins:
    return Ins(op, target=target)


def ifeq(target: str) -> Ins:
    return Ins("ifeq", target=target)


def ifne(target: str) -> Ins:
    return Ins("ifne", target=target)


def if_icmpeq(target: str) -> Ins:
    return Ins("if_icmpeq", target=target)


def if_icmpge(target: str) -> Ins:
    return Ins("if_icmpge", target=target)


def if_icmplt(target: str) -> Ins:
    return Ins("if_icmplt", target=target)


def call(args=(), result=None, throws=None, callee: str = "fn") -> Ins:
    arg_types = tuple(a if isinstance(a, Type) else RefType(a) for a in args)
    res = result if result is None or isinstance(result, Type) else RefType(result)
    thr = None if throws is None else (throws if isinstance(throws, Type) else RefType(throws))
    return Ins("call", callee=callee, args=arg_types, result=res, throws=thr)


def ret() -> Ins:
    return Ins("return")


def ireturn() -> Ins:
    return Ins("ireturn")


def areturn() -> Ins:
    return Ins("areturn")


def labeled(ins: Ins, label: str) -> Ins:
    import dataclasses
    return dataclasses.replace(ins, label=label)


# -- program builders -------------------------------------------------------

def make_program(blocks, *, locals=None, hierarchy=None, handlers=(),
                 entry=None, return_type=None) -> Program:
    return Program.from_blocks(
        blocks,
        locals=locals if locals is not None else [],
        hierarchy=hierarchy if hierarchy is not None else TREE,
        handlers=list(handlers),
        entry=entry,
        return_type=return_type,
    )


def range_(start, end, handler, catch=None, order=0) -> ExceptionRange:
    ct = None if catch is None else (catch if hasattr(catch, "name") else RefType(catch))
    return ExceptionRange(start=start, end=end, handler=handler, catch_type=ct, order=order)


def local_int(index=0, *, initial=False) -> LocalDecl:
    return LocalDecl(index=index, type=INT, initial=initial)


def local_ref(index: int, declared: str | RefType, *, initial=False) -> LocalDecl:
    t = declared if isinstance(declared, RefType) else RefType(declared)
    return LocalDecl(index=index, type=t, initial=initial)


# -- frame assertion helpers ----------------------------------------------

def stack_names(frame) -> list[str]:
    return [str(t) for t in frame.stack]


def local_specs(frame) -> list[tuple[str, str | None]]:
    return [
        (ls.status, str(ls.type) if ls.type is not None else None)
        for ls in frame.locals
    ]
