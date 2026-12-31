import os
import json
import threading

class BeepBeepConfig:
    def __init__(self):
        self.plugin_dir = os.path.dirname(__file__)
        self.config_file = "beepbeep_config.json"
        self.lock = threading.Lock()
        self.config = {}
        self.load_config()

    def load_config(self):
        path = os.path.join(self.plugin_dir, self.config_file)
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                # Two options became one. The notice needed both, so having
                # either of them off means it stays off.
                if data.pop("cooldown_overlay", True) is False:
                    data["cooldown_timer"] = False
                with self.lock:
                    self.config.update(data)
                    
            except (OSError, ValueError, TypeError, AttributeError, RecursionError):
                pass

    def save_config(self):
        """Write to a temp file, then swap it in. A crash mid-write used to
        leave a broken file that load_config ignored, resetting every setting."""
        path = os.path.join(self.plugin_dir, self.config_file)
        tmp = path + ".tmp"
        try:
            with self.lock:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.config, f, indent=2)
                os.replace(tmp, path)
        except (OSError, TypeError, ValueError):
            pass

    def get_config(self, attr: str, default=None):
        with self.lock:
            return self.config.get(attr, default)

    def set_config(self, attr: str, value):
        with self.lock:
            self.config[attr] = value

config = BeepBeepConfig()

