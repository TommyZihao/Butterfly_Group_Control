"""On-disk record of one workbench run: event log, gateway lines, the commands sent, the mission flown.

Nothing is written until the first entry arrives. Then one folder, named by its start time, holds
  events.jsonl            the “运行日志” page, one JSON object per line
  wire.jsonl              every gateway line received (except ACK), plus one "ctl" line per tick for each
                          controlled butterfly: the sticks about to be sent and what the guidance knows
  mission_NN_HHMMSS.json  the mission as it was when a takeoff was ordered

Recording is for looking at afterwards; it must never get in the way of control. The first write failure
turns it off and is reported through `notify`. The wire file stops at `limit` bytes.
"""
import json
import time
from pathlib import Path

WIRE_LIMIT = 500_000_000   # bytes: roughly half a day of one flying butterfly, so an open window cannot fill the disk


class SessionRecorder:
    def __init__(self, folder, limit=WIRE_LIMIT, notify=None):
        self.folder = Path(folder)
        self.limit = limit
        self.notify = notify
        self.session = None      # the folder of this run, once it exists
        self.off = False         # recording ended (failure or close()): nothing more is written
        self._events = self._wire = None
        self._wire_bytes = 0
        self._wire_full = False
        self._missions = 0

    def _report(self, text):
        if self.notify:
            try:
                self.notify(text)
            except Exception:
                pass

    def _files(self):
        """The two open files (events, wire), or None while recording is off."""
        if self.off:
            return None
        if self._events is None:
            try:
                stamp = time.strftime('record_%Y%m%d_%H%M%S')
                session, attempt = self.folder / stamp, 0
                while True:                      # two runs started in the same second get separate folders
                    try:
                        session.mkdir(parents=True)
                        break
                    except FileExistsError:
                        attempt += 1
                        if attempt > 99:
                            raise
                        session = self.folder / f'{stamp}_{attempt}'
                self.session = session
                self._events = (session / 'events.jsonl').open('a', encoding='utf-8', buffering=1)
                self._wire = (session / 'wire.jsonl').open('a', encoding='utf-8', buffering=1)
            except OSError as exc:
                self.off = True
                self._report(f'自动记录已停止（无法建立记录文件：{exc}）；控制不受影响')
                return None
        return self._events, self._wire

    def _off(self, exc):
        if not self.off:
            self.off = True
            self._report(f'自动记录已停止（写入记录失败：{exc}）；控制不受影响')

    def event(self, entry):
        files = self._files()
        if not files:
            return
        try:
            files[0].write(json.dumps(entry, ensure_ascii=False, default=str) + '\n')
        except (OSError, ValueError) as exc:
            self._off(exc)

    def wire(self, entry):
        files = self._files()
        if not files or self._wire_full:
            return
        try:
            line = json.dumps(entry, ensure_ascii=False, default=str) + '\n'
            files[1].write(line)
            self._wire_bytes += len(line)
            if self._wire_bytes >= self.limit:
                self._wire_full = True
                self._report(f'串口记录文件已到 {self.limit} 字节上限，本次运行不再记录串口收发和控制指令；事件日志继续记录')
        except (OSError, ValueError) as exc:
            self._off(exc)

    def mission(self, value):
        files = self._files()
        if not files:
            return
        try:
            self._missions += 1
            name = f'mission_{self._missions:02d}_{time.strftime("%H%M%S")}.json'
            (self.session / name).write_text(json.dumps(value, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
        except (OSError, ValueError) as exc:
            self._off(exc)

    def close(self):
        for stream in (self._events, self._wire):
            if stream and not stream.closed:
                try:
                    stream.close()
                except OSError:
                    pass
        self.off = True
