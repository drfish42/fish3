"""Optional, session-scoped MA3 display and application refresh features."""
from datetime import date, datetime, time
import os
from pathlib import Path
import stat
import subprocess


class DailyRefresh:
    def __init__(self, state, at):
        self.path = state / "v4-refresh-date"
        self.at = time.fromisoformat(at)
        self.previous = None
        self.pending = None

    def observe(self, now):
        boundary = datetime.combine(now.date(), self.at)
        previous, self.previous = self.previous, now
        if previous is not None and previous < boundary <= now and (now.date() - previous.date()).days <= 1:
            self.pending = now.date()
        if self.pending != now.date() or now < boundary:
            return False
        try:
            old = date.fromisoformat(self.path.read_text(encoding="ascii").strip())
        except FileNotFoundError:
            return True
        except (OSError, ValueError):
            return False
        return old < now.date()

    def request(self, app, command, env):
        # A durable preclaim avoids duplicates across a manually repeated date,
        # DST fold, relaunch, power cut, or an uncertain helper outcome.
        try:
            old = self.path.read_text(encoding="ascii")
        except FileNotFoundError:
            old = None
        temp = self.path.with_suffix(".tmp")
        with temp.open("w", encoding="ascii") as stream:
            stream.write(self.pending.isoformat() + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, self.path)
        fd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        if app.poll() is not None:
            return False
        try:
            result = subprocess.run(command, env=env, timeout=5, check=False,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            return False
        if result.returncode in (2, 9, 11):
            if old is None:
                self.path.unlink()
            else:
                temp.write_text(old, encoding="ascii")
                os.replace(temp, self.path)
        return result.returncode == 0


def start_mask(lib, options, config):
    try:
        cmd = [str(lib / "display-mask"), options["display_mask"],
               *[str(options.get("display_mask_" + key, default))
                 for key, default in (("size", 100), ("x", 50), ("y", 50))],
               "--auto-target"]
        if options.get("display_mask_artwork"):
            asset = config / options["display_mask_artwork"]
            try:
                info = asset.lstat()
                if stat.S_ISREG(info.st_mode) and 0 < info.st_size <= 16 * 1024 * 1024:
                    cmd += ["--artwork", str(asset)]
            except OSError:
                pass
        return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
    except (OSError, subprocess.SubprocessError):
        return None
