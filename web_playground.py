from flask import Flask, render_template
import logging
import sys
import threading
import can
import cantools

logger = logging.getLogger(__name__)

# Create the Flask app
app = Flask(__name__)

DBC_FILE = 'your_dbc_file.dbc'
CAN_CHANNEL = 'can0'
CAN_BUSTYPE = 'socketcan'

# This dictionary will hold the most recent values of each signal
signal_values = {}

# Set when the reader thread dies so requests can report the failure
reader_error = None


def decode_signals(db, message):
    """Decode a CAN message into a dict of display-ready signal values."""
    data = db.decode_message(message.arbitration_id, message.data)

    decoded = {}
    for signal_name, signal_value in data.items():
        signal = db.get_signal_by_name(signal_name)
        if signal.is_multiplexer:
            try:
                decoded[signal_name] = signal.choices[signal_value]
            except (KeyError, TypeError):
                logger.warning(
                    "No choice defined for signal %s value %r", signal_name, signal_value
                )
                decoded[signal_name] = signal_value
        else:
            decoded[signal_name] = round(signal_value, 3)
    return decoded


def update_signal_values(bus, db):
    global reader_error

    # Specify the message IDs you're interested in
    interested_ids = {0x123, 0x456, 0x789}

    try:
        while True:
            try:
                message = bus.recv(1.0)  # Timeout after 1 second if no message is received
            except can.CanError:
                # Bus level failures are fatal: the bus will not recover on its own
                logger.exception("CAN bus read failed")
                raise

            if message is None or message.arbitration_id not in interested_ids:
                continue

            try:
                decoded = decode_signals(db, message)
            except (cantools.database.DecodeError, KeyError, ValueError):
                # A single malformed/unknown frame must not kill the reader
                logger.exception(
                    "Failed to decode CAN message 0x%X", message.arbitration_id
                )
                continue

            signal_values.update(decoded)
    except BaseException as exc:
        reader_error = exc
        logger.critical("CAN reader thread stopped: %s", exc)
        raise


@app.route('/')
def index():
    if reader_error is not None:
        # Surface the background failure instead of serving stale values
        return f"CAN reader unavailable: {reader_error}", 503

    # Render the index.html template, passing in the signal values
    return render_template('index.html', signal_values=signal_values)


def main():
    logging.basicConfig(
        level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s'
    )

    # Connect to the CAN bus
    try:
        bus = can.interface.Bus(channel=CAN_CHANNEL, bustype=CAN_BUSTYPE)
    except (can.CanError, OSError):
        logger.exception("Could not open CAN interface %s", CAN_CHANNEL)
        return 1

    # Load the DBC file
    try:
        db = cantools.db.load_file(DBC_FILE)
    except (OSError, cantools.database.UnsupportedDatabaseFormatError):
        logger.exception("Could not load DBC file %s", DBC_FILE)
        bus.shutdown()
        return 1

    # Start a background thread to update the signal values
    threading.Thread(
        target=update_signal_values, args=(bus, db), daemon=True
    ).start()

    try:
        # Start the Flask server
        app.run(host='0.0.0.0')
    finally:
        bus.shutdown()

    return 0


if __name__ == '__main__':
    sys.exit(main())
