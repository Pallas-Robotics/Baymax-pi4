"""Notice a lost route to Gemini within seconds, for the eyes.

A dropped network leaves the Gemini Live websocket silently stalled for 20-60 s
or more before it reports an error. Every 3 s this opens (and immediately
closes) a TCP connection to the Gemini API host, ~0.5 KB and no audio or
credentials. After failing continuously for `offline_after` seconds (so 6-9 s
after the drop) it reports 'network_lost', and 'network_ok' as soon as a check
succeeds again.

While Ember's own Wi-Fi setup hotspot is open and Gemini can't be reached, it also
reports 'wifi_setup' at the first check, and 'wifi_setup_done' once either changes:
the person has to join the hotspot, so the eyes show a Wi-Fi sign instead of the
spinner or X. Every version of the hotspot puts SETUP_ADDRESS on the robot; binding
a socket to it succeeds only while it is there. Nothing is sent, and no root is needed.
"""
import socket
import threading
import time

GEMINI_HOST = "generativelanguage.googleapis.com"
SETUP_ADDRESS = "192.168.4.1"


def setup_hotspot_open(address=SETUP_ADDRESS):
    """Whether this robot's Wi-Fi setup hotspot is running."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind((address, 0))
        return True
    except OSError:
        return False


class NetworkWatch:
    def __init__(self, report, host=GEMINI_HOST, port=443, offline_after=5.0, interval=3.0,
                 timeout=2.0, connect=socket.create_connection, clock=time.monotonic,
                 hotspot=setup_hotspot_open):
        self.report, self.host, self.port = report, host, port
        self.offline_after, self.interval, self.timeout = offline_after, interval, timeout
        self.connect, self.clock, self.hotspot = connect, clock, hotspot
        self.setting_up = False
        self.failing_since = None
        self.offline = False
        self.stopping = threading.Event()
        self.thread = None

    def reachable(self):
        try:
            self.connect((self.host, self.port), timeout=self.timeout).close()
            return True
        except OSError:
            return False

    def needs_setup(self):
        return self.hotspot() and not self.reachable()

    def _setup(self, needed):
        if needed != self.setting_up:
            self.setting_up = needed
            print("[EYES] Wi-Fi setup hotspot is open; showing the Wi-Fi sign." if needed else
                  "[EYES] Wi-Fi setup is over.", flush=True)
            self.report("wifi_setup" if needed else "wifi_setup_done")

    def check(self):
        reachable = self.reachable()
        self._setup(not reachable and self.hotspot())
        if reachable:
            self.failing_since = None
            if self.offline:
                self.offline = False
                print("[EYES] Network back.", flush=True)
                self.report("network_ok")
            return
        now = self.clock()
        if self.failing_since is None:
            self.failing_since = now
        if not self.offline and now - self.failing_since >= self.offline_after:
            self.offline = True
            print(f"[EYES] Cannot reach Gemini for {self.offline_after:g}s; showing confused.", flush=True)
            self.report("network_lost")

    def run(self):
        while not self.stopping.is_set():
            try:
                self.check()
            except Exception:
                pass  # Diagnostics must never stop the eyes or the conversation.
            self.stopping.wait(self.interval)

    def start(self):
        self.thread = threading.Thread(target=self.run, name="ember-network-watch", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
