import pytest

import web_playground


class StopLoop(BaseException):
    """Breaks out of the infinite receive loop without being swallowed by it."""


class FakeMessage:
    def __init__(self, arbitration_id, data=b"\x00"):
        self.arbitration_id = arbitration_id
        self.data = data


class FakeBus:
    def __init__(self, messages):
        self.messages = list(messages)
        self.timeouts = []

    def recv(self, timeout=None):
        self.timeouts.append(timeout)
        if not self.messages:
            raise StopLoop
        return self.messages.pop(0)


class FakeSignal:
    def __init__(self, is_multiplexer=False, choices=None):
        self.is_multiplexer = is_multiplexer
        self.choices = choices or {}


class FakeDatabase:
    def __init__(self, decoded, signals=None):
        self.decoded = decoded
        self.signals = signals or {}
        self.decode_calls = []

    def decode_message(self, arbitration_id, data):
        self.decode_calls.append((arbitration_id, data))
        return dict(self.decoded[arbitration_id])

    def get_signal_by_name(self, name):
        return self.signals.get(name, FakeSignal())


def run_loop(bus, db):
    with pytest.raises(StopLoop):
        web_playground.update_signal_values(bus, db)


@pytest.fixture(autouse=True)
def clear_signal_values():
    web_playground.signal_values.clear()
    yield
    web_playground.signal_values.clear()


@pytest.fixture
def client():
    web_playground.app.config["TESTING"] = True
    return web_playground.app.test_client()


def test_numeric_signals_are_rounded_and_stored():
    db = FakeDatabase({0x123: {"Voltage": 3.14159265, "Current": 1.0}})
    run_loop(FakeBus([FakeMessage(0x123)]), db)

    assert web_playground.signal_values == {"Voltage": 3.142, "Current": 1.0}


def test_multiplexer_signals_are_mapped_to_choices():
    db = FakeDatabase(
        {0x456: {"Mode": 2}},
        signals={"Mode": FakeSignal(is_multiplexer=True, choices={2: "Charging"})},
    )
    run_loop(FakeBus([FakeMessage(0x456)]), db)

    assert web_playground.signal_values == {"Mode": "Charging"}


def test_messages_with_uninterested_ids_are_not_decoded():
    db = FakeDatabase({0x123: {"Voltage": 1.0}})
    run_loop(FakeBus([FakeMessage(0x999)]), db)

    assert db.decode_calls == []
    assert web_playground.signal_values == {}


def test_receive_timeout_is_ignored():
    db = FakeDatabase({})
    bus = FakeBus([None])
    run_loop(bus, db)

    assert bus.timeouts == [1.0, 1.0]
    assert web_playground.signal_values == {}


def test_later_messages_overwrite_earlier_values():
    db = FakeDatabase({0x123: {"Voltage": 1.0}, 0x789: {"Voltage": 2.0}})
    run_loop(FakeBus([FakeMessage(0x123), FakeMessage(0x789)]), db)

    assert web_playground.signal_values == {"Voltage": 2.0}


def test_decode_errors_do_not_stop_the_loop(capsys):
    class ExplodingDatabase(FakeDatabase):
        def decode_message(self, arbitration_id, data):
            raise ValueError("bad frame")

    db = ExplodingDatabase({0x123: {}})
    run_loop(FakeBus([FakeMessage(0x123), FakeMessage(0x123)]), db)

    assert "bad frame" in capsys.readouterr().out
    assert web_playground.signal_values == {}


def test_index_renders_current_signal_values(client):
    web_playground.signal_values.update({"Voltage": 3.142, "Mode": "Charging"})

    response = client.get("/")

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert "Voltage" in body and "3.142" in body
    assert "Mode" in body and "Charging" in body


def test_index_renders_empty_table_without_signals(client):
    response = client.get("/")

    assert response.status_code == 200
    assert "<td>" not in response.get_data(as_text=True)
