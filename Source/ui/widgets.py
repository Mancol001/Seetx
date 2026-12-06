"""Custom widgets: frequency field, page sections and the transmit monitor."""
from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import QEvent, QLocale, QObject, Qt, pyqtSignal
from PyQt6.QtWidgets import (QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QToolButton,
                             QVBoxLayout, QWidget)

from core.constants import COVERAGE_MAX_HZ, COVERAGE_MIN_HZ

from . import theme


class _MHzSpinBox(QDoubleSpinBox):
    """MHz entry that accepts both 7.250 and 7,250."""

    def __init__(self):
        super().__init__()
        self.setLocale(QLocale.c())

    def validate(self, text, pos):
        state, _text, pos = super().validate(text.replace(",", "."), pos)
        return state, text, pos

    def valueFromText(self, text):
        return super().valueFromText(text.replace(",", "."))


class FrequencyField(QWidget):
    """Large, typeable frequency box. The public interface works in Hz."""

    changed = pyqtSignal(float)

    def __init__(self, value: float = 145_500_000.0):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.box = _MHzSpinBox()
        self.box.setObjectName("frequency")
        self.box.setDecimals(6)
        self.box.setRange(COVERAGE_MIN_HZ / 1e6, COVERAGE_MAX_HZ / 1e6)
        self.box.setSuffix(" MHz")
        self.box.setKeyboardTracking(False)
        self.box.setValue(value / 1e6)
        self.box.valueChanged.connect(lambda _v: self.changed.emit(self.value()))
        layout.addWidget(self.box)

    def value(self) -> float:
        return float(round(self.box.value() * 1e6))

    def setValue(self, hz: float) -> None:
        self.box.setValue(hz / 1e6)

    def setStep(self, hz: float) -> None:
        self.box.setSingleStep(hz / 1e6)


class Card(QFrame):
    """A titled panel; add content to .body."""

    def __init__(self, title: str):
        super().__init__()
        self.setObjectName("card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(14, 12, 14, 12)
        self.body.setSpacing(8)
        heading = QLabel(title)
        heading.setObjectName("heading")
        self.body.addWidget(heading)


class Collapsible(QFrame):
    """A closed-by-default section for settings most people never need."""

    def __init__(self, title: str):
        super().__init__()
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        self.toggle = QToolButton()
        self.toggle.setObjectName("section")
        self.toggle.setText(title)
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.content = QWidget()
        self.content.setVisible(False)
        self.toggle.toggled.connect(self._toggled)
        layout.addWidget(self.toggle)
        layout.addWidget(self.content)

    def _toggled(self, open_: bool) -> None:
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if open_ else Qt.ArrowType.RightArrow)
        self.content.setVisible(open_)

    def is_open(self) -> bool:
        return self.toggle.isChecked()


class WheelGuard(QObject):
    """Stops page scrolling from silently changing a value under the mouse."""

    def eventFilter(self, widget, event):
        if event.type() == QEvent.Type.Wheel and not widget.hasFocus():
            event.ignore()
            return True
        return False


class TxMonitor(QWidget):
    """Shows what is being SENT (audio and its modulated baseband). Not a receiver."""

    def __init__(self):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        pg.setConfigOptions(antialias=False)
        self.wave = pg.PlotWidget(background=theme.FIELD)
        self.spectrum = pg.PlotWidget(background=theme.FIELD)
        for plot, title in ((self.wave, "TX source"), (self.spectrum, "TX baseband (dBFS)")):
            plot.setTitle(title, color=theme.DIM, size="9pt")
            plot.setMouseEnabled(False, False)
            plot.setMenuEnabled(False)
            plot.hideButtons()
            plot.showGrid(x=True, y=True, alpha=0.2)
            layout.addWidget(plot)
        self.wave.setYRange(-1.05, 1.05)
        self.wave.setLabel("bottom", "ms")
        self.spectrum.setYRange(-100, 0)
        self.spectrum.setLabel("bottom", "kHz from carrier")
        self._wave = self.wave.plot(pen=pg.mkPen(theme.GREEN))
        self._spec = self.spectrum.plot(pen=pg.mkPen(theme.ACCENT))

    def show_block(self, audio: np.ndarray, iq: np.ndarray, rate: float) -> None:
        a = np.real(audio)
        self._wave.setData(np.linspace(0, 20, len(a)), a)
        window = np.hanning(len(iq))
        spec = np.fft.fftshift(np.fft.fft(iq * window)) / max(window.sum(), 1)
        freqs = np.fft.fftshift(np.fft.fftfreq(len(iq), 1 / rate)) / 1000
        self._spec.setData(freqs, 20 * np.log10(np.abs(spec) + 1e-6))

    def clear(self) -> None:
        self._wave.setData([], [])
        self._spec.setData([], [])
