import unittest, argparse, socket, time
from wifitcpser import WiFiModem, Throttle, IP232

def modem(profile='generic', **kw):
    args=dict(profile=profile,s=None,timeout=1,telnet='off',trace=None,n=[],ssid='HOME')
    args.update(kw)
    return WiFiModem(argparse.Namespace(**args))

class Profiles(unittest.TestCase):
    def test_defaults(self):
        for name,rx,tx,baud,loss,s10,eol in [('generic',8192,8192,1200,'drain',14,b'\r\n'),('zimodem',4095,4096,1200,'drain',None,b'\r\n'),('ultimate64',512,2048,38400,'eof',14,b'\r')]:
            m=modem(name)
            self.assertEqual((m.rx_buffer,m.tx_buffer,m.baud,m.carrier_loss,m.s_registers.get(10),m.line_end),(rx,tx,baud,loss,s10,eol))
    def test_override_reset(self):
        m=modem('ultimate64',s=0,s10=7,eol='crlf',rx_buffer=100,tx_buffer=200,carrier_loss='drain')
        m.s_registers[10]=2; m.reset_settings()
        self.assertEqual((m.baud,m.rx_buffer,m.tx_buffer,m.carrier_loss,m.s_registers[10],m.line_end),(0,100,200,'drain',7,b'\r\n'))
    def test_drain(self):
        m=modem(s10=0); m.throttle.queue.extend(b'abc'); m.start_carrier_loss()
        self.assertIsNone(m.carrier_loss_deadline)
        m.throttle.queue.clear(); m.check_carrier_loss(time.monotonic())
        self.assertIsNone(m.eof_at); self.assertIn(b'NO CARRIER',m.throttle.queue)
    def test_eof_order(self):
        m=modem('ultimate64',dcd='call'); a,b=socket.socketpair()
        try:
            m.remote=a; m.client=b; m.dcd=True; m.throttle.queue.extend(b'abc'); m.xon=False
            from wifitcpser import FCT_NORMAL
            m.flow=FCT_NORMAL; m.start_carrier_loss()
            self.assertEqual(m.throttle.controls,[(3,b'\xff\x00')]); self.assertTrue(m.throttle.queue.startswith(b'abc'))
        finally: a.close(); b.close()
    def test_partial(self):
        class Sink:
            def __init__(self): self.data=bytearray(); self.calls=0
            def send(self,b):
                self.calls+=1
                if self.calls%2==0: raise BlockingIOError()
                self.data.extend(b[:1]); return 1
        t=Throttle(0); t.queue.extend(b'A\xffB'); t.controls.append((3,b'\xff\x00')); t.queue.extend(b'C'); sink=Sink()
        for _ in range(20): t.pump(sink,IP232.encode)
        self.assertEqual(sink.data,b'A\xff\xffB\xff\x00C')
    def test_backpressure(self):
        a,b=socket.socketpair()
        try:
            a.setblocking(False); a.setsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF,1024)
            t=Throttle(0); t.queue.extend(b'x'*100000); t.pump(a)
            self.assertTrue(t.queue or t.wire)
        finally: a.close(); b.close()
if __name__=='__main__': unittest.main()
