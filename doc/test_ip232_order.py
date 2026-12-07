import unittest
from wifitcpser import Throttle, IP232
class Sink:
    def __init__(self): self.wire = bytearray()
    def sendall(self, data): self.wire.extend(data)
class Ordering(unittest.TestCase):
    def test_payload_control_result(self):
        t=Throttle(0); t.batch=2; sink=Sink()
        t.queue.extend(b'A\xffBC'); t.controls.append((4,b'\xff\x00'))
        t.queue.extend(b'NO CARRIER'); t.pump(sink,IP232.encode)
        self.assertEqual(sink.wire,b'A\xff\xffBC\xff\x00NO CARRIER')
    def test_multiple_controls(self):
        t=Throttle(0); sink=Sink(); t.controls.append((0,b'\xff\x01'))
        t.queue.extend(b'X'); t.controls.append((1,b'\xff\x00'))
        t.pump(sink,IP232.encode); self.assertEqual(sink.wire,b'\xff\x01X\xff\x00')
    def test_split_escape(self):
        p=IP232(); self.assertEqual(list(p.feed(b'\xff')),[])
        self.assertEqual(list(p.feed(b'\x01')), [True])
if __name__=='__main__': unittest.main()
