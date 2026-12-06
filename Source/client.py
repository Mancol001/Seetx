#!/usr/bin/env python3
"""Seetx client: configure and start VIRTUAL transmissions. Reception happens in SDR++."""
from __future__ import annotations

import argparse
import html
import logging
import math
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PyQt6.QtCore import QEvent, QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QAbstractItemView, QAbstractSpinBox, QApplication, QCheckBox,
                             QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout,
                             QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
                             QMainWindow, QPlainTextEdit, QProgressBar, QPushButton,
                             QScrollArea, QSpinBox, QStackedWidget, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

from core import audio_input, presets
from core.constants import BANDWIDTHS, CONTROL_PORT, MODES, OUTPUT_RATES, SDRPP_PORT
from core.iq_generator import INTERFERENCE_KINDS, morse_code
from core.transmitter import Transmitter, TxSettings
from network.client_connection import ClientConnection
from ui import theme
from ui.widgets import Card, Collapsible, FrequencyField, TxMonitor, WheelGuard

log = logging.getLogger("seetx.client")
SOURCE_CHOICES = (("Microphone / line input", "mic"), ("Audio file (WAV)", "wav"),
                  ("Test tone", "tone"), ("Morse code", "morse"), ("IQ file", "iqfile"))
SOURCE_KEYS = tuple(key for _label, key in SOURCE_CHOICES)
MODE_LABELS = {"AM": "AM", "NFM": "FM (narrow)", "WFM": "FM (wide, broadcast)", "USB": "USB",
               "LSB": "LSB", "CW": "CW (Morse)", "RAW": "Raw IQ"}


class Bridge(QObject):
    """Carries results from worker threads back to the GUI thread."""
    call = pyqtSignal(object)


def spin(low, high, value, suffix="", decimals=0, step=1.0) -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setRange(low, high)
    box.setDecimals(decimals)
    box.setSingleStep(step)
    box.setValue(value)
    box.setSuffix(suffix)
    box.setKeyboardTracking(False)
    return box


def combo(items) -> QComboBox:
    box = QComboBox()
    for label, data in items:
        box.addItem(label, data)
    return box


def hz_label(hz: float) -> str:
    return f"{hz / 1000:g} kHz" if hz >= 1000 else f"{hz:g} Hz"


class MainWindow(QMainWindow):
    def __init__(self, host: str = "127.0.0.1", port: int = CONTROL_PORT,
                 password: str = ""):
        super().__init__()
        self.setWindowTitle("Seetx - virtual transceiver (no RF)")
        self.connection = ClientConnection()
        self.bridge = Bridge()
        self.bridge.call.connect(lambda fn: fn())
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="seetx-ctl")
        self.vfo_tx: Transmitter | None = None
        self.channels: list[Transmitter] = []  # transmitters held in the background
        self.starting = False
        self.monitor_device: audio_input.AudioMonitor | None = None
        self._latest_block = None
        self._poll_busy = False
        self._applying = False

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setCentralWidget(scroll)
        page = QWidget()
        scroll.setWidget(page)
        centred = QHBoxLayout(page)
        column_widget = QWidget()
        column_widget.setMaximumWidth(760)
        centred.addStretch()
        centred.addWidget(column_widget, 100)
        centred.addStretch()
        column = QVBoxLayout(column_widget)
        column.setSpacing(12)
        for section in (self._header(), self._connection_card(host, port, password), self._setup_card(),
                        self._source_card(), self._transmit_card(), self._on_air_card(),
                        self._help_card(), self._options_section(), self._environment_section(),
                        self._monitor_section()):
            column.addWidget(section)
        column.addStretch()
        self._wheel_guard = WheelGuard(self)
        for widget in (*page.findChildren(QComboBox), *page.findChildren(QAbstractSpinBox)):
            widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            widget.installEventFilter(self._wheel_guard)

        self.plot_timer = QTimer(self, interval=80, timeout=self._update_plots)
        self.plot_timer.start()
        self.poll_timer = QTimer(self, interval=1000, timeout=self._poll_status)
        self.poll_timer.start()
        self.source_box.setCurrentIndex(SOURCE_KEYS.index("tone"))
        self._mode_changed()
        self._frequency_hint(self.frequency.value())
        self._reload_presets()
        self._refresh_state()

    # ---------------------------------------------------------------- layout
    def _header(self) -> QWidget:
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        title = QLabel("Seetx")
        title.setObjectName("title")
        subtitle = QLabel("virtual transmitter - no real RF")
        subtitle.setObjectName("hint")
        self.on_air = QLabel()
        self.on_air.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.on_air.setMinimumSize(230, 34)
        row.addWidget(title)
        row.addWidget(subtitle)
        row.addStretch()
        row.addWidget(self.on_air)
        return box

    def _connection_card(self, host, port, password) -> QWidget:
        card = Card("Server")
        row = QHBoxLayout()
        self.host_edit = QLineEdit(host)
        self.port_edit = QSpinBox()
        self.port_edit.setRange(1, 65535)
        self.port_edit.setValue(port)
        self.port_edit.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.port_edit.setFixedWidth(70)
        self.connect_button = QPushButton("Connect", clicked=self.toggle_connection)
        row.addWidget(self.host_edit, 1)
        row.addWidget(self.port_edit)
        row.addWidget(self.connect_button)
        card.body.addLayout(row)
        self.password_edit = QLineEdit(password)
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.setPlaceholderText("Password (only if the server asks for one)")
        self.password_edit.returnPressed.connect(
            lambda: None if self.connection.connected else self.toggle_connection())
        card.body.addWidget(self.password_edit)
        status = QHBoxLayout()
        self.server_status = QLabel()
        self.sdrpp_status = QLabel()
        status.addWidget(self.server_status)
        status.addWidget(self.sdrpp_status)
        status.addStretch()
        card.body.addLayout(status)
        return card

    def _setup_card(self) -> QWidget:
        card = Card("Transmission setup")
        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        self.frequency = FrequencyField()
        self.frequency.changed.connect(self._frequency_changed)
        self.step_box = combo((f"step {hz_label(s)}", s) for s in
                              (10, 100, 1000, 5000, 12_500, 25_000, 100_000, 1_000_000))
        self.step_box.setCurrentIndex(4)
        self.step_box.currentIndexChanged.connect(
            lambda _i: self.frequency.setStep(self.step_box.currentData()))
        self.frequency.setStep(self.step_box.currentData())
        self.frequency_hint = QLabel()
        self.frequency_hint.setObjectName("hint")
        self.mode_box = combo((MODE_LABELS[m], m) for m in MODES)
        self.mode_box.setCurrentIndex(MODES.index("NFM"))
        self.mode_box.currentIndexChanged.connect(lambda _i: self._mode_changed())
        self.power_box = spin(-120, 0, -20, " dBFS", 1)
        self.power_box.valueChanged.connect(self._power_changed)
        grid.addWidget(QLabel("Frequency"), 0, 0)
        grid.addWidget(self.frequency, 0, 1)
        grid.addWidget(self.step_box, 0, 2)
        grid.addWidget(self.frequency_hint, 1, 1, 1, 2)
        grid.addWidget(QLabel("Signal type"), 2, 0)
        grid.addWidget(self.mode_box, 2, 1, 1, 2)
        grid.addWidget(QLabel("Power (simulated)"), 3, 0)
        grid.addWidget(self.power_box, 3, 1, 1, 2)
        card.body.addLayout(grid)

        row = QHBoxLayout()
        self.preset_box = QComboBox()
        row.addWidget(QLabel("Preset"))
        row.addWidget(self.preset_box, 1)
        row.addWidget(QPushButton("Load", clicked=self.load_preset))
        row.addWidget(QPushButton("Save", clicked=self.save_preset))
        row.addWidget(QPushButton("Delete", clicked=self.delete_preset))
        card.body.addLayout(row)
        return card

    def _source_card(self) -> QWidget:
        card = Card("Audio source")
        self.source_box = combo(SOURCE_CHOICES)
        card.body.addWidget(self.source_box)
        self.source_pages = QStackedWidget()
        card.body.addWidget(self.source_pages)
        pages = {}
        for key in SOURCE_KEYS:
            widget = QWidget()
            grid = QGridLayout(widget)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setColumnStretch(1, 1)
            pages[key] = grid
            self.source_pages.addWidget(widget)

        g = pages["mic"]
        self.mic_box = QComboBox()
        self.gain_box = spin(0, 20, 1, " x", 1, 0.1)
        g.addWidget(QLabel("Input device"), 0, 0)
        g.addWidget(self.mic_box, 0, 1)
        g.addWidget(QPushButton("Rescan", clicked=self._scan_mics), 0, 2)
        g.addWidget(QLabel("Mic gain"), 1, 0)
        g.addWidget(self.gain_box, 1, 1, 1, 2)
        self._scan_mics()

        g = pages["wav"]
        self.wav_edit = QLineEdit()
        self.wav_edit.setPlaceholderText("No file chosen")
        g.addWidget(QLabel("WAV file"), 0, 0)
        g.addWidget(self.wav_edit, 0, 1)
        g.addWidget(QPushButton("Browse...", clicked=lambda: self._browse(
            self.wav_edit, "WAV audio (*.wav)")), 0, 2)

        g = pages["tone"]
        self.tone_box = spin(50, 20_000, 1000, " Hz")
        self.tone2_box = spin(0, 20_000, 0, " Hz")
        self.tone2_box.setSpecialValueText("Off")
        g.addWidget(QLabel("Tone"), 0, 0)
        g.addWidget(self.tone_box, 0, 1)
        g.addWidget(QLabel("Second tone"), 1, 0)
        g.addWidget(self.tone2_box, 1, 1)

        g = pages["morse"]
        self.morse_edit = QPlainTextEdit("CQ CQ DE SEETX")
        self.morse_edit.setFixedHeight(52)
        self.wpm_box = spin(3, 60, 18, " WPM")
        self.pitch_box = spin(50, 20_000, 700, " Hz")
        self.pitch_box.setToolTip("Audio pitch when Morse is sent in AM, FM or SSB. Not used in CW.")
        self.morse_preview = QLabel()
        self.morse_preview.setObjectName("hint")
        self.morse_preview.setWordWrap(True)
        self.morse_edit.textChanged.connect(lambda: self.morse_preview.setText(
            morse_code(self.morse_edit.toPlainText())[:120]))
        self.morse_edit.textChanged.emit()
        g.addWidget(QLabel("Message"), 0, 0)
        g.addWidget(self.morse_edit, 0, 1)
        g.addWidget(self.morse_preview, 1, 1)
        g.addWidget(QLabel("Speed"), 2, 0)
        g.addWidget(self.wpm_box, 2, 1)
        g.addWidget(QLabel("Pitch"), 3, 0)
        g.addWidget(self.pitch_box, 3, 1)

        g = pages["iqfile"]
        self.iq_edit = QLineEdit()
        self.iq_edit.setPlaceholderText("No file chosen")
        self.iq_rate_box = spin(8000, 2_400_000, 48_000, " S/s", 0, 1000)
        g.addWidget(QLabel("IQ file"), 0, 0)
        g.addWidget(self.iq_edit, 0, 1)
        g.addWidget(QPushButton("Browse...", clicked=lambda: self._browse(
            self.iq_edit, "IQ (*.wav *.cf32 *.iq *.raw *.bin)")), 0, 2)
        g.addWidget(QLabel("Rate (non-WAV)"), 1, 0)
        g.addWidget(self.iq_rate_box, 1, 1, 1, 2)

        self.source_box.currentIndexChanged.connect(self._source_changed)
        options = QHBoxLayout()
        self.loop_check = QCheckBox("Loop while transmitting")
        self.loop_check.setChecked(True)
        self.monitor_check = QCheckBox("Play source audio on this computer")
        self.monitor_check.toggled.connect(self._toggle_monitor)
        options.addWidget(self.loop_check)
        options.addWidget(self.monitor_check)
        options.addStretch()
        card.body.addLayout(options)
        return card

    def _transmit_card(self) -> QWidget:
        card = Card("Transmit")
        self.tx_button = QPushButton("Start Transmission")
        self.tx_button.setObjectName("tx")
        self.tx_button.setCheckable(True)
        self.tx_button.clicked.connect(self.toggle_tx)
        card.body.addWidget(self.tx_button)
        row = QHBoxLayout()
        self.level_meter = QProgressBar()
        self.level_meter.setRange(-60, 0)
        self.level_meter.setValue(-60)
        self.level_meter.setTextVisible(False)
        self.level_meter.setFixedHeight(10)
        row.addWidget(QLabel("Input level"))
        row.addWidget(self.level_meter, 1)
        card.body.addLayout(row)
        self.hold_button = QPushButton("Keep this on air and set up another",
                                       clicked=self.hold_channel)
        card.body.addWidget(self.hold_button)
        return card

    def _on_air_card(self) -> QWidget:
        card = Card("On air now (your virtual transmitters)")
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Slot", "MHz", "Type", "Source", "Power", ""])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setFixedHeight(120)
        self.empty_label = QLabel("No stations transmitting.")
        self.empty_label.setObjectName("hint")
        card.body.addWidget(self.empty_label)
        card.body.addWidget(self.table)
        return card

    def _help_card(self) -> QWidget:
        card = Card("How to listen in SDR++")
        self.help_label = QLabel()
        self.help_label.setWordWrap(True)
        self.help_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card.body.addWidget(self.help_label)
        return card

    def _options_section(self) -> QWidget:
        section = Collapsible("More transmitter options")
        grid = QGridLayout(section.content)
        grid.setColumnStretch(1, 1)
        self.bandwidth_box = QComboBox()
        self.duration_box = spin(0, 86_400, 0, " s", 1)
        self.duration_box.setSpecialValueText("Until stopped")
        self.preemphasis_box = combo((("75 us", 75.0), ("50 us", 50.0), ("Off", 0.0)))
        for r, (label, widget) in enumerate((("Bandwidth", self.bandwidth_box),
                                             ("Duration", self.duration_box),
                                             ("Wide FM pre-emphasis", self.preemphasis_box))):
            grid.addWidget(QLabel(label), r, 0)
            grid.addWidget(widget, r, 1)
        return section

    def _environment_section(self) -> QWidget:
        section = Collapsible("Noise, interference and sample rate")
        grid = QGridLayout(section.content)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        self.rate_box = combo((f"{r / 1e6:g} MS/s", r) for r in OUTPUT_RATES)
        self.rate_box.setCurrentIndex(OUTPUT_RATES.index(1_000_000))
        self.rate_box.activated.connect(
            lambda _i: self._send("set_samplerate", samplerate=self.rate_box.currentData()))
        self.noise_box = spin(-160, 0, -70, " dBFS")
        self.atten_box = spin(0, 160, 0, " dB")
        self.offset_box = spin(-1_000_000, 1_000_000, 0, " Hz", 0, 100)
        for widget in (self.noise_box, self.atten_box, self.offset_box):
            widget.valueChanged.connect(self._environment_changed)
        for r, (label, widget) in enumerate((("Sample rate", self.rate_box),
                                             ("Noise floor", self.noise_box),
                                             ("Attenuation", self.atten_box),
                                             ("Freq. offset", self.offset_box))):
            grid.addWidget(QLabel(label), r, 0)
            grid.addWidget(widget, r, 1)
        self.qrm_kind = combo((k.title(), k) for k in INTERFERENCE_KINDS)
        self.qrm_level = spin(-120, 0, -45, " dBFS")
        self.qrm_offset = spin(-2_000_000, 2_000_000, 25_000, " Hz", 0, 1000)
        self.qrm_width = spin(100, 1_000_000, 10_000, " Hz", 0, 1000)
        for r, (label, widget) in enumerate((("Interference", self.qrm_kind),
                                             ("Level", self.qrm_level),
                                             ("From frequency", self.qrm_offset),
                                             ("Width", self.qrm_width))):
            grid.addWidget(QLabel(label), r, 2)
            grid.addWidget(widget, r, 3)
        row = QHBoxLayout()
        self.qrm_add = QPushButton("Add interference", clicked=self.add_interference)
        self.qrm_clear = QPushButton("Clear all", clicked=lambda: self._send("clear_interferers"))
        self.qrm_count = QLabel("0 active")
        row.addStretch()
        row.addWidget(self.qrm_count)
        row.addWidget(self.qrm_add)
        row.addWidget(self.qrm_clear)
        grid.addLayout(row, 4, 0, 1, 4)
        self.env_widgets = (self.rate_box, self.noise_box, self.atten_box, self.offset_box,
                            self.qrm_add, self.qrm_clear)
        return section

    def _monitor_section(self) -> QWidget:
        self.monitor_section = Collapsible("Show what is being sent")
        layout = QVBoxLayout(self.monitor_section.content)
        self.monitor_plot = TxMonitor()
        self.monitor_plot.setFixedHeight(170)
        layout.addWidget(self.monitor_plot)
        return self.monitor_section

    # ---------------------------------------------------------------- helpers
    def _background(self, work, done=None):
        """Run blocking work off the GUI thread; done(result, error) runs on it."""
        def task():
            try:
                result, error = work(), None
            except Exception as exc:
                result, error = None, exc
            self.bridge.call.emit(lambda: self._complete(done, result, error))
        self.pool.submit(task)

    def _complete(self, done, result, error):
        if done:
            done(result, error)
        elif error:
            self._error(error)
        self._refresh_state()

    def _error(self, error):
        log.warning("%s", error)
        self.statusBar().showMessage(str(error), 8000)

    def _send(self, command, **arguments):
        if self.connection.connected:
            self._background(lambda: self.connection.request(command, **arguments))

    def _browse(self, target: QLineEdit, pattern: str):
        path, _ = QFileDialog.getOpenFileName(self, "Choose file", target.text(), pattern)
        if path:
            target.setText(path)

    def _scan_mics(self):
        self.mic_box.clear()
        self.mic_box.addItem("System default", None)
        for index, name in audio_input.list_audio_devices("input"):
            self.mic_box.addItem(name, index)

    def current_mode(self) -> str:
        return self.mode_box.currentData()

    def current_source(self) -> str:
        return self.source_box.currentData()

    def _source_changed(self, index: int):
        self.source_pages.setCurrentIndex(index)
        self.loop_check.setVisible(SOURCE_KEYS[index] in ("wav", "morse", "iqfile"))

    def _select_source(self, key: str):
        self.source_box.setCurrentIndex(SOURCE_KEYS.index(key))
        self._source_changed(SOURCE_KEYS.index(key))

    def _mode_changed(self):
        mode = self.current_mode()
        self.bandwidth_box.clear()
        if mode == "RAW":
            self.bandwidth_box.addItem("From IQ rate", None)
        else:
            for bw in BANDWIDTHS[mode]:
                self.bandwidth_box.addItem(hz_label(bw), float(bw))
        self.bandwidth_box.setEnabled(mode != "RAW")
        self.preemphasis_box.setEnabled(mode == "WFM")
        if mode == "RAW":
            allowed = ("iqfile",)
        elif mode == "CW":
            allowed = ("morse", "tone")
        else:
            allowed = ("mic", "wav", "tone", "morse")
        for i, key in enumerate(SOURCE_KEYS):
            self.source_box.model().item(i).setEnabled(key in allowed)
        source = self.current_source()
        self._select_source(source if source in allowed else allowed[0])

    def settings(self) -> TxSettings:
        mode, source = self.current_mode(), self.current_source()
        iq_rate = self.iq_rate_box.value()
        bandwidth = self.bandwidth_box.currentData()
        return TxSettings(
            frequency=self.frequency.value(), mode=mode,
            bandwidth=float(bandwidth if bandwidth is not None else iq_rate),
            power_dbfs=self.power_box.value(), duration=self.duration_box.value(),
            source=source,
            # TxSettings has one tone_hz: the Morse page and the Tone page each supply it.
            tone_hz=(self.pitch_box if source == "morse" else self.tone_box).value(),
            tone2_hz=self.tone2_box.value(),
            morse_text=self.morse_edit.toPlainText(), wpm=self.wpm_box.value(),
            wav_path=self.wav_edit.text(), iq_path=self.iq_edit.text(), iq_rate=iq_rate,
            loop=self.loop_check.isChecked(), mic_device=self.mic_box.currentData(),
            mic_gain=self.gain_box.value(), preemphasis_us=self.preemphasis_box.currentData())

    def apply_settings(self, s: TxSettings):
        if s.mode not in MODES or s.source not in SOURCE_KEYS:
            raise ValueError("Preset has an unknown mode or source")
        self.mode_box.setCurrentIndex(MODES.index(s.mode))
        self._mode_changed()
        self._select_source(s.source)
        index = self.bandwidth_box.findData(s.bandwidth)
        if index >= 0:
            self.bandwidth_box.setCurrentIndex(index)
        self.frequency.setValue(s.frequency)
        tone_widget = self.pitch_box if s.source == "morse" else self.tone_box
        for widget, value in ((self.power_box, s.power_dbfs), (self.duration_box, s.duration),
                              (tone_widget, s.tone_hz), (self.tone2_box, s.tone2_hz),
                              (self.wpm_box, s.wpm), (self.iq_rate_box, s.iq_rate),
                              (self.gain_box, s.mic_gain)):
            widget.setValue(value)
        self.morse_edit.setPlainText(s.morse_text)
        self.wav_edit.setText(s.wav_path)
        self.iq_edit.setText(s.iq_path)
        self.loop_check.setChecked(s.loop)
        for box, value in ((self.mic_box, s.mic_device), (self.preemphasis_box, s.preemphasis_us)):
            box.setCurrentIndex(max(box.findData(value), 0))

    # ---------------------------------------------------------------- presets
    def _reload_presets(self, select: Path | None = None):
        self.preset_box.clear()
        for name, path, builtin in presets.list_presets():
            self.preset_box.addItem(name if builtin else f"{name} (mine)", (path, builtin))
            if path == select:
                self.preset_box.setCurrentIndex(self.preset_box.count() - 1)

    def load_preset(self):
        if self.preset_box.currentData():
            try:
                self.apply_settings(presets.load_preset(self.preset_box.currentData()[0]))
            except (OSError, ValueError) as exc:
                self._error(exc)

    def save_preset(self):
        name, ok = QInputDialog.getText(self, "Save profile", "Profile name:")
        if ok:
            try:
                self._reload_presets(presets.save_preset(name, self.settings()))
            except (OSError, ValueError) as exc:
                self._error(exc)

    def delete_preset(self):
        data = self.preset_box.currentData()
        if not data or data[1]:
            self._error("Built-in presets cannot be deleted")
            return
        try:
            data[0].unlink()
        except OSError as exc:
            self._error(exc)
        self._reload_presets()

    # ---------------------------------------------------------------- server
    def toggle_connection(self):
        if self.connection.connected:
            self._stop_all()
            self.connection.close()
            self._refresh_state()
            return
        host, port = self.host_edit.text().strip(), self.port_edit.value()
        password = self.password_edit.text()
        self.connect_button.setEnabled(False)

        def work():
            self.connection.connect(host, port, password)
            return self.connection.request("status")

        def done(status, error):
            self.connect_button.setEnabled(True)
            if error:
                self._error(f"Cannot connect: {error}")
                return
            self._applying = True  # show the server's values without sending them back
            self.noise_box.setValue(status["noise_dbfs"])
            self.atten_box.setValue(status["attenuation_db"])
            self.offset_box.setValue(status["offset_hz"])
            self.rate_box.setCurrentIndex(self.rate_box.findData(int(status["samplerate"])))
            self._applying = False
            self.statusBar().showMessage(
                f"Connected. In SDR++ choose source 'SDR++ Server', port "
                f"{self.connection.info.get('sdrpp_port')}")
            self._show_status(status)

        self._background(work, done)

    def _poll_status(self):
        if not self.connection.connected or self._poll_busy:
            return
        self._poll_busy = True

        def done(status, error):
            self._poll_busy = False
            if error:
                self._error(error)
                if not self.connection.connected:
                    self._stop_all()
            else:
                self._show_status(status)

        self._background(lambda: self.connection.request("status"), done)

    def _show_status(self, status):
        count, playing = status["receivers"], status["receivers_playing"]
        if playing:
            text, colour = f"{playing} of {count} SDR++ receiving", theme.GREEN
            if count == 1:
                text = f"SDR++ receiving at {status['center_hz'] / 1e6:.6f} MHz"
        elif count:
            text, colour = f"{count} SDR++ connected, stopped", theme.AMBER
        else:
            text, colour = "SDR++ not connected", theme.DIM
        self.sdrpp_status.setText(f"<span style='color:{colour}'>● {text}</span>")
        self.qrm_count.setText(f"{len(status['interferers'])} active")

    def _environment_changed(self, _value=None):
        if not self._applying:
            self._send("set_environment", noise_dbfs=self.noise_box.value(),
                       attenuation_db=self.atten_box.value(), offset_hz=self.offset_box.value())

    def add_interference(self):
        self._send("add_interferer", kind=self.qrm_kind.currentData(),
                   frequency=self.frequency.value() + self.qrm_offset.value(),
                   power_dbfs=self.qrm_level.value(), bandwidth=self.qrm_width.value())

    # ---------------------------------------------------------------- transmit
    def toggle_tx(self):
        if self.vfo_tx:
            self.vfo_tx.stop()
        elif not self.starting:
            self.start_tx()
        self._refresh_state()

    def start_tx(self):
        if not self.connection.connected:
            self._error("Connect to the Seetx server first")
            self._refresh_state()
            return
        try:
            settings = self.settings()
            settings.validate()
        except ValueError as exc:
            self._error(exc)
            self._refresh_state()
            return
        self.starting = True

        def build():  # may load a large file or open the microphone
            return Transmitter(
                self.connection, settings,
                on_block=self._block_from_thread,
                on_finished=lambda tx, err: self.bridge.call.emit(
                    lambda: self._finished(tx, err)),
                monitor=self.monitor_device)

        def done(tx, error):
            self.starting = False
            if error:
                self._error(f"Cannot transmit: {error}")
                return
            self.vfo_tx = tx
            tx.start()

        self._background(build, done)

    def hold_channel(self):
        if self.vfo_tx:
            self.vfo_tx.monitor = None
            self.channels.append(self.vfo_tx)
            self.vfo_tx = None
            self.monitor_plot.clear()
            self._refresh_state()

    def _finished(self, tx, error):
        if tx is self.vfo_tx:
            self.vfo_tx = None
            self.monitor_plot.clear()
        elif tx in self.channels:
            self.channels.remove(tx)
        if error:
            self._error(f"Transmission stopped: {error}")
        self._refresh_state()

    def _stop_all(self):
        for tx in [self.vfo_tx, *self.channels]:
            if tx:
                tx.stop()

    def _frequency_hint(self, hz: float):
        self.frequency_hint.setText(f"Tune SDR++ to {hz / 1e6:.6f} MHz to hear it.")

    def _frequency_changed(self, hz: float):
        self._frequency_hint(hz)
        if self.vfo_tx:
            tx = self.vfo_tx
            self._background(lambda: tx.update(frequency=hz))
            self._refresh_state()

    def _power_changed(self, value: float):
        if self.vfo_tx:
            tx = self.vfo_tx
            self._background(lambda: tx.update(power_dbfs=value))

    def _toggle_monitor(self, enabled: bool):
        if enabled and self.monitor_device is None:
            try:
                self.monitor_device = audio_input.AudioMonitor()
            except Exception as exc:
                self._error(f"Cannot play audio: {exc}")
                self.monitor_check.setChecked(False)
                return
        device = self.monitor_device if enabled else None
        if self.vfo_tx:
            self.vfo_tx.monitor = device

    # ---------------------------------------------------------------- display
    def _block_from_thread(self, tx, audio, iq, rate, _sent):
        if tx is self.vfo_tx:
            self._latest_block = (audio, iq, rate)

    def _update_plots(self):
        block, self._latest_block = self._latest_block, None
        if block and self.vfo_tx:
            peak = float(abs(block[0]).max()) if len(block[0]) else 0.0
            self.level_meter.setValue(max(-60, min(0, round(20 * math.log10(peak + 1e-9)))))
            if self.monitor_section.is_open():
                self.monitor_plot.show_block(*block)
        elif not self.vfo_tx:
            self.level_meter.setValue(-60)

    def _refresh_state(self):
        connected = self.connection.connected
        self.connect_button.setText("Disconnect" if connected else "Connect")
        colour, text = (theme.GREEN, "Connected") if connected else (theme.RED, "Offline")
        self.server_status.setText(f"<span style='color:{colour}'>● {text}</span>")
        if not connected:
            self.sdrpp_status.setText("")
        self._update_help()
        for widget in self.env_widgets:
            widget.setEnabled(connected)
        active = self.vfo_tx is not None
        self.tx_button.setChecked(active)
        self.tx_button.setText("Stop Transmission" if active else "Start Transmission")
        self.tx_button.setEnabled(connected and not self.starting)
        self.hold_button.setEnabled(active)
        count = len(self.channels) + int(active)
        if count:
            self.on_air.setText(f"VIRTUAL TX ACTIVE\n{count} signal{'s' * (count > 1)} - no RF")
            self.on_air.setStyleSheet(f"background:{theme.RED}; color:white; font-weight:bold;"
                                      "border-radius:3px;")
        else:
            self.on_air.setText("STANDBY\nvirtual only")
            self.on_air.setStyleSheet(f"background:{theme.FIELD}; color:{theme.DIM};"
                                      f"border:1px solid {theme.BORDER}; border-radius:3px;")
        self._fill_table()

    def _update_help(self):
        port = self.connection.info.get("sdrpp_port", SDRPP_PORT)
        host = self.host_edit.text().strip()
        host = "localhost" if host in ("127.0.0.1", "") else host
        text = (f"1. In SDR++, open Source and choose <b>SDR++ Server</b>.<br>"
                f"2. Host <b>{html.escape(host)}</b>, port <b>{port}</b>, then Connect.<br>"
                "3. Optional: set Sample type to Float32.<br>"
                "4. Press Play and tune near your transmit frequency.<br>"
                "5. Come back here and press <b>Start Transmission</b>.")
        if self.help_label.text() != text:
            self.help_label.setText(text)

    def _fill_table(self):
        rows = ([("VFO", self.vfo_tx)] if self.vfo_tx else []) + \
            [(f"CH {i}", tx) for i, tx in enumerate(self.channels, 1)]
        key = [(slot, id(tx), tx.settings.frequency, tx.settings.power_dbfs) for slot, tx in rows]
        if key == getattr(self, "_table_key", None):
            return  # rebuilding would swallow clicks on the Stop buttons
        self._table_key = key
        self.table.setRowCount(len(rows))
        self.table.setVisible(bool(rows))
        self.empty_label.setVisible(not rows)
        for r, (slot, tx) in enumerate(rows):
            s = tx.settings
            for c, text in enumerate((slot, f"{s.frequency / 1e6:.6f}", s.mode, s.source,
                                      f"{s.power_dbfs:.1f} dBFS")):
                self.table.setItem(r, c, QTableWidgetItem(text))
            self.table.setCellWidget(r, 5, QPushButton(
                "Stop", clicked=lambda _=False, t=tx: t.stop()))

    def closeEvent(self, event):
        self.plot_timer.stop()
        self.poll_timer.stop()
        running = [t for t in (self.vfo_tx, *self.channels) if t]
        self._stop_all()
        for tx in running:
            tx.join(timeout=2)
        self.connection.close()
        self.pool.shutdown(wait=False, cancel_futures=True)
        if self.monitor_device:
            self.monitor_device.close()
        super().closeEvent(event)


def main() -> int:
    parser = argparse.ArgumentParser(description="Seetx virtual transmitter (no real RF)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=CONTROL_PORT)
    parser.add_argument("--password", default=os.environ.get("SEETX_PASSWORD", ""))
    args, qt_args = parser.parse_known_args()
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    app = QApplication([sys.argv[0], *qt_args])
    app.setStyle("Fusion")
    app.setStyleSheet(theme.STYLE)
    window = MainWindow(args.host, args.port, args.password)
    available = app.primaryScreen().availableGeometry()
    window.resize(min(800, available.width()), min(900, available.height() - 40))
    window.show()
    QTimer.singleShot(0, window.toggle_connection)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
