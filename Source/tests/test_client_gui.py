"""Drives the real client window (offscreen) against a real server."""
import os
import time

import numpy as np
import pytest
from scipy.io import wavfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402

import client as seetx_client  # noqa: E402
import server as seetx_server  # noqa: E402
from core import presets  # noqa: E402
from core.transmitter import TxSettings, build_chain  # noqa: E402

app = QApplication.instance() or QApplication([])


def wait(condition, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def setup():
    srv = seetx_server.SeetxServer(control_port=0, sdrpp_port=0, samplerate=250_000)
    srv.start()
    window = seetx_client.MainWindow(port=srv.control.port)
    window.toggle_connection()
    assert wait(lambda: window.connection.connected and window.tx_button.isEnabled())
    yield srv, window
    window.close()
    srv.stop()


def test_tx_on_hold_tune_off(setup):
    srv, w = setup
    w.tx_button.click()
    assert wait(lambda: srv.mixer.transmitters and w.vfo_tx)
    assert "ACTIVE" in w.on_air.text()
    w.frequency.setValue(146_000_000)
    assert wait(lambda: srv.mixer.status()["transmitters"][0]["frequency"] == 146e6)
    w.hold_button.click()
    w.frequency.setValue(147_000_000)
    w.tx_button.click()
    assert wait(lambda: len(srv.mixer.transmitters) == 2)
    assert w.table.rowCount() == 2
    assert sorted(t["frequency"] for t in srv.mixer.status()["transmitters"]) == [146e6, 147e6]
    w.tx_button.click()
    assert wait(lambda: len(srv.mixer.transmitters) == 1 and w.table.rowCount() == 1)
    w.table.cellWidget(0, 5).click()
    assert wait(lambda: not srv.mixer.transmitters and "STANDBY" in w.on_air.text())


def test_duration_ends_by_itself(setup):
    srv, w = setup
    w.duration_box.setValue(0.4)
    w.tx_button.click()
    assert wait(lambda: srv.mixer.transmitters)
    assert wait(lambda: not srv.mixer.transmitters and w.vfo_tx is None)


def test_environment_controls_reach_server(setup):
    srv, w = setup
    w.noise_box.setValue(-50)
    w.rate_box.setCurrentIndex(2)
    w.rate_box.activated.emit(2)
    w.qrm_add.click()
    assert wait(lambda: srv.mixer.noise_dbfs == -50 and srv.mixer.output_rate == 1e6
                and len(srv.mixer.interferers) == 1)


def test_all_presets_load_and_build(setup, tmp_path):
    _, w = setup
    builtins = [p for p in presets.list_presets(tmp_path) if p[2]]
    assert len(builtins) >= 7
    for _name, path, _b in builtins:
        settings = presets.load_preset(path)
        w.apply_settings(settings)
        got = w.settings()
        assert (got.mode, got.source, got.frequency, got.bandwidth) == \
            (settings.mode, settings.source, settings.frequency, settings.bandwidth)
        build_chain(got)
    saved = presets.save_preset("my test", w.settings(), tmp_path)
    assert presets.load_preset(saved) == w.settings()
    with pytest.raises(ValueError):
        presets.save_preset("../..", w.settings(), tmp_path)


def test_wav_and_iq_file_sources(tmp_path):
    wav = tmp_path / "a.wav"
    wavfile.write(wav, 8000, (np.sin(np.arange(8000) * 0.5) * 20000).astype(np.int16))
    source, mod = build_chain(TxSettings(source="wav", wav_path=str(wav), loop=False))
    assert len(source.read(100_000)) == 48_000 and len(source.read(10)) == 0
    iq = tmp_path / "a.cf32"
    np.ones(4800, np.complex64).tofile(iq)
    source, mod = build_chain(TxSettings(mode="RAW", source="iqfile", iq_path=str(iq),
                                         iq_rate=96_000.0))
    assert mod.channel_rate == 96_000 and len(mod.process(source.read(960))) == 960
    iqwav = tmp_path / "iq.wav"
    wavfile.write(iqwav, 192_000, np.zeros((1000, 2), np.float32))
    assert build_chain(TxSettings(mode="RAW", source="iqfile",
                                  iq_path=str(iqwav)))[1].channel_rate == 192_000


def test_server_loss_stops_the_transmission(setup):
    srv, w = setup
    w.tx_button.click()
    assert wait(lambda: srv.mixer.transmitters and w.vfo_tx)
    srv.stop()
    assert wait(lambda: w.vfo_tx is None and not w.connection.connected, 10)
    assert "STANDBY" in w.on_air.text()


def test_password_box():
    srv = seetx_server.SeetxServer(control_port=0, sdrpp_port=0, password="open sesame 1")
    srv.start()
    window = seetx_client.MainWindow(port=srv.control.port)
    try:
        window.toggle_connection()
        assert wait(lambda: "password" in window.statusBar().currentMessage()
                    and window.connect_button.isEnabled())
        assert not window.connection.connected
        window.password_edit.setText("open sesame 1")
        window.toggle_connection()
        assert wait(lambda: window.connection.connected and window.tx_button.isEnabled())
    finally:
        window.close()
        srv.stop()
