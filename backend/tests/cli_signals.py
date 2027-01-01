"""Signal isolation for real worker entry points run in the test process."""

import signal


def run_cli(main, *args, **kwargs):
    previous = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        return main(*args, **kwargs)
    finally:
        for sig, handler in previous.items():
            if signal.getsignal(sig) != handler:
                signal.signal(sig, handler)
