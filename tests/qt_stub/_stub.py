"""STUB do Qt para testes SEM PySide6 (este ambiente não tem Qt).

O que ele garante: toda a interface pode ser IMPORTADA, CONSTRUÍDA e ter seus manipuladores executados com dados reais; sinais disparam
de verdade; setters devolvem None (pega o erro de usar o retorno de um setter); getters de texto/valor devolvem o que foi definido.
O que NÃO garante: que os nomes/assinaturas da API do Qt estejam certos (qualquer nome é aceito). Isso só o autoteste com Qt real prova
(python main.py --selftest, no Windows)."""
from __future__ import annotations

import inspect
import sys
import types


class StubValue:
    def __init__(self, name: str = "stub") -> None:
        self._n = name

    def __repr__(self) -> str:
        return f"<{self._n}>"

    def __call__(self, *a, **k):
        return StubValue(self._n + "()")

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return StubValue(f"{self._n}.{name}")

    def _bin(self, o=None):
        return StubValue(self._n)

    __add__ = __radd__ = __sub__ = __rsub__ = __mul__ = __rmul__ = __truediv__ = __rtruediv__ = __floordiv__ = __rfloordiv__ = _bin
    __mod__ = __pow__ = __or__ = __ror__ = __and__ = __rand__ = __xor__ = __lshift__ = __rshift__ = _bin

    def __neg__(self):
        return self

    def __invert__(self):
        return self

    def __eq__(self, o):
        return isinstance(o, StubValue) and o._n == self._n

    def __hash__(self):
        return hash(self._n)

    def __lt__(self, o):
        return False

    __le__ = __gt__ = __ge__ = __lt__

    def __bool__(self):
        return True

    def __int__(self):
        return 1

    def __float__(self):
        return 1.0

    def __index__(self):
        return 1

    def __iter__(self):
        return iter(())

    def __len__(self):
        return 0

    def __getitem__(self, k):
        return StubValue(self._n + "[]")

    def __format__(self, spec):
        try:
            return format(1.0, spec)
        except (ValueError, TypeError):
            return repr(self)


class _Meta(type):
    def __getattr__(cls, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return StubValue(f"{cls.__name__}.{name}")


class SignalInstance:
    def __init__(self) -> None:
        self._slots: list = []

    def connect(self, fn, *a, **k) -> None:
        self._slots.append(fn)

    def disconnect(self, *a) -> None:
        self._slots.clear()

    def emit(self, *args) -> None:
        for fn in list(self._slots):
            n = len(args)
            while True:
                try:
                    fn(*args[:n])
                    break
                except TypeError as exc:
                    if n == 0 or "positional argument" not in str(exc):
                        raise
                    n -= 1


class Signal:
    def __init__(self, *types) -> None:
        self.name = ""

    def __set_name__(self, owner, name) -> None:
        self.name = name

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        return obj.__dict__.setdefault("_sig", {}).setdefault(self.name, SignalInstance())


def Slot(*a, **k):
    return lambda fn: fn


def Property(tp, getter, setter=None, *a, **k):
    return property(getter, setter)


SIGNALS = {"clicked", "toggled", "valueChanged", "textChanged", "currentIndexChanged", "timeout", "itemDoubleClicked", "itemSelectionChanged",
           "customContextMenuRequested", "buttonClicked", "editingFinished", "keySequenceChanged", "activated", "triggered", "stateChanged",
           "cellDoubleClicked", "currentRowChanged", "sliderMoved", "finished", "textEdited", "returnPressed", "currentChanged", "itemChanged",
           "positionChanged", "playbackStateChanged", "selectionChanged"}
NONE_PREFIX = ("set", "hide", "show", "clear", "update", "repaint", "resize", "move", "raise", "lower", "start", "stop", "append", "insert", "remove",
               "connect", "deleteLater", "adjust", "fill", "draw", "translate", "scale", "restore", "pause", "play", "blockSignals", "installEventFilter",
               "addWidget", "addLayout", "addStretch", "addSpacing", "addItem", "addItems", "addTab", "addButton", "addRow", "addWidget", "setItemWidget",
               "setCellWidget", "setRowCount", "scrollTo", "selectRow", "resizeRowsToContents", "expandAll", "accept", "reject", "ignore", "save_", "begin", "end")
KEEP_VALUE = ("addMenu", "addAction", "addSeparator", "takeAt", "takeItem", "item", "addTab_")
GETTER_DEFAULT = {"text": "", "toPlainText": "", "currentText": "", "placeholderText": "", "windowTitle": "", "toolTip": "", "objectName": "", "value": 0,
                  "isChecked": False, "isEnabled": True, "isVisible": True, "currentIndex": 0, "count": 0, "currentRow": 0, "rowCount": 0, "isNull": False}


class QObjectStub(metaclass=_Meta):
    def __init__(self, *a, **k) -> None:
        self.__dict__["_st"] = {"items": [], "idx": 0}

    def __getattr__(self, name):
        if name.startswith("_"):                       # atributos privados são SEMPRE do código do aplicativo, nunca da API do Qt
            raise AttributeError(name)
        st = self.__dict__.setdefault("_st", {"items": [], "idx": 0})
        if name in SIGNALS:
            return self.__dict__.setdefault("_sig", {}).setdefault(name, SignalInstance())
        # ---- estado mínimo
        if name == "setText" or name == "setPlainText":
            return lambda v="", *a: st.__setitem__("text", v)
        if name == "setValue":
            return lambda v=0, *a: st.__setitem__("value", v)
        if name in ("setChecked", "setEnabled", "setVisible"):
            key = {"setChecked": "isChecked", "setEnabled": "isEnabled", "setVisible": "isVisible"}[name]
            return lambda v=True, *a: st.__setitem__(key, bool(v))
        if name == "setCurrentIndex":
            return lambda i=0, *a: st.__setitem__("idx", int(i))
        if name in ("addItem", "addItems"):
            def add(*a):
                if name == "addItems":
                    st["items"] += [(t, None) for t in a[0]]
                else:
                    st["items"].append((a[-2] if len(a) >= 3 else a[0], a[-1] if len(a) >= 2 else None))
            return add
        if name == "clear":
            return lambda *a: (st["items"].clear(), st.__setitem__("idx", 0))
        if name == "findData":
            return lambda d, *a: next((i for i, (_t, dt) in enumerate(st["items"]) if dt == d), -1)
        if name == "count" and st["items"]:
            return lambda: len(st["items"])
        if name == "currentIndex":
            return lambda: st["idx"]
        if name == "currentData":
            return lambda *a: st["items"][st["idx"]][1] if st["items"] and 0 <= st["idx"] < len(st["items"]) else None
        if name == "currentText":
            return lambda: st["items"][st["idx"]][0] if st["items"] and 0 <= st["idx"] < len(st["items"]) else st.get("text", "")
        if name == "isChecked":
            return lambda: st.get("isChecked", False)
        if name == "text":
            return lambda *a: st.get("text", "")
        if name == "value":
            return lambda: st.get("value", 0)
        if name in GETTER_DEFAULT and name not in st:
            return lambda *a, d=GETTER_DEFAULT[name]: d
        if name == "isEnabled" or name == "isVisible":
            return lambda: st.get(name, True)
        if name in KEEP_VALUE:
            return lambda *a, **k: StubValue(name)
        if name.startswith(NONE_PREFIX):
            return lambda *a, **k: None
        return lambda *a, **k: StubValue(name)


class StubModule(types.ModuleType):
    """Módulo cujo qualquer atributo é uma classe-stub (criada sob demanda)."""

    def __init__(self, name: str, extra: dict | None = None) -> None:
        super().__init__(name)
        self._extra = extra or {}
        self._cache: dict = {}

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        if name in self._extra:
            return self._extra[name]
        if name not in self._cache:
            self._cache[name] = type(name, (QObjectStub,), {})
        return self._cache[name]


def install() -> None:
    # classes com comportamento próprio
    class QTimer(QObjectStub):
        @staticmethod
        def singleShot(ms, fn):
            fn()

    class QFileDialog(QObjectStub):
        getOpenFileNames = staticmethod(lambda *a, **k: ([], ""))
        getOpenFileName = staticmethod(lambda *a, **k: ("", ""))
        getSaveFileName = staticmethod(lambda *a, **k: ("", ""))
        getExistingDirectory = staticmethod(lambda *a, **k: "")

    class QMessageBox(QObjectStub):
        Yes, No = StubValue("QMessageBox.Yes"), StubValue("QMessageBox.No")
        question = staticmethod(lambda *a, **k: StubValue("QMessageBox.No"))
        information = warning = critical = staticmethod(lambda *a, **k: None)

    class QApplication(QObjectStub):
        setOverrideCursor = restoreOverrideCursor = staticmethod(lambda *a, **k: None)
        instance = staticmethod(lambda: None)

    core = StubModule("PySide6.QtCore", {"Signal": Signal, "Slot": Slot, "Property": Property, "QTimer": QTimer})
    gui = StubModule("PySide6.QtGui")
    widgets = StubModule("PySide6.QtWidgets", {"QFileDialog": QFileDialog, "QMessageBox": QMessageBox, "QApplication": QApplication})
    mm = StubModule("PySide6.QtMultimedia")
    test = StubModule("PySide6.QtTest")
    pkg = types.ModuleType("PySide6")
    pkg.__path__ = []
    pkg.__stub__ = True
    pkg.__version__ = 'stub'
    for name, mod in (("PySide6", pkg), ("PySide6.QtCore", core), ("PySide6.QtGui", gui), ("PySide6.QtWidgets", widgets),
                      ("PySide6.QtMultimedia", mm), ("PySide6.QtTest", test)):
        sys.modules[name] = mod
    pkg.QtCore, pkg.QtGui, pkg.QtWidgets, pkg.QtMultimedia, pkg.QtTest = core, gui, widgets, mm, test
