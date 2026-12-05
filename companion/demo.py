import math
import threading
import time


class DemoConnection:
    def __init__(self, telemetry):
        self.telemetry = telemetry
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self.run, name="p1s-demo", daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.thread.join(timeout=5)

    def run(self):
        self.telemetry.connection(True)
        # Each six-minute cycle traverses prepare, run, pause and finish.
        started = time.monotonic()
        identity = str(time.time_ns())
        while not self.stop_event.is_set():
            elapsed = time.monotonic() - started
            cycle, phase = divmod(int(elapsed), 360)
            percent = min(100, max(0, (phase - 12) / 3.2))
            state = "PREPARE" if phase < 12 else "FINISH" if phase >= 332 else "PAUSE" if 155 <= phase < 170 else "RUNNING"
            self.telemetry.ingest({"print": {
                "gcode_state": state, "subtask_name": "Organizer modulare · DEMO",
                "task_id": f"demo-{identity}-{cycle}", "subtask_id": "1", "mc_percent": round(percent),
                "mc_remaining_time": max(0, round((332 - phase) / 60)),
                "nozzle_temper": round(219.5 + math.sin(elapsed / 11) * 1.8, 1), "nozzle_target_temper": 220,
                "bed_temper": round(54.8 + math.sin(elapsed / 23) * 0.6, 1), "bed_target_temper": 55,
                "layer_num": round(percent * 2.4), "total_layer_num": 240, "cooling_fan_speed": "12",
                "wifi_signal": "-48dBm", "print_error": 0, "hms": [],
            }})
            self.stop_event.wait(2)
