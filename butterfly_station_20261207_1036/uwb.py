"""Bounded, read-only UWB receive history; independent of flight control."""
from collections import deque
from protocol import parse_range


class UwbMonitor:
    def __init__(self, capacity=1000):
        self.capacity = capacity
        self.records = deque(maxlen=capacity)
        self.latest = {}
        self.sequence = 0

    def receive(self, payload, source, address, stamp, wall, rssi=None):
        binary = payload if isinstance(payload, bytes) else None
        text = payload.decode('utf-8', 'replace').strip() if binary is not None else payload.strip()
        reading = parse_range(text)
        record = dict(seq=self.sequence + 1, time=wall, stamp=stamp, source=source,
                      address=address, rssi=rssi, text=text,
                      hex=binary.hex() if binary is not None else '',
                      tag=None, anchor=None, metres=None, cycle=None)
        if reading:
            tag, anchor, distance, cycle = reading
            record.update(tag=tag, anchor=anchor, metres=distance, cycle=cycle)
            key = (tag, anchor, source)
            old = self.latest.get(key)
            duplicate = old and (old['metres'], old['cycle']) == (distance, cycle)
            record['kind'] = '重复测距' if duplicate else '测距'
            if not duplicate:
                self.latest[key] = record
                if len(self.latest) > self.capacity:
                    del self.latest[min(self.latest, key=lambda k: self.latest[k]['seq'])]
        else:
            record['kind'] = '格式错误' if text.startswith('+RANGE:') else 'USB 输出' if source == 'USB 直连' else '未识别载荷'
        self.sequence += 1
        self.records.append(record)
        return record

    @staticmethod
    def matches(record, tag=None, anchor=None, source='全部来源'):
        return ((tag is None or record['tag'] == tag)
                and (anchor is None or record['anchor'] == anchor)
                and (source == '全部来源' or record['source'] == source))

    def filtered(self, tag=None, anchor=None, source='全部来源', latest=False):
        rows = self.latest.values() if latest else self.records
        return sorted((r for r in rows if self.matches(r, tag, anchor, source)),
                      key=lambda r: (r['tag'], r['anchor'], r['source']) if latest else r['seq'])
