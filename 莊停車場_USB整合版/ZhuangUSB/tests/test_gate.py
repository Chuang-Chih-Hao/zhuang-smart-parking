"""在電腦執行，完全不連線到實體 ESP32。"""
import os
import sys
import time
import unittest
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from esp32 import main as m
from windows import parking_usb as pc


class Fixture:
    def __init__(self):
        self.pulses = []
        self.g = m.Gate(self.pulses.append)
        self.t = 0

    def step(self, a=0, b=0, free=4, dt=30, line=""):
        self.t += dt
        return self.g.update(self.t, bool(a), bool(b), free, line)

    def stable(self, a=0, b=0, free=4):
        self.step(a, b, free)
        self.step(a, b, free, 100)

    def start(self):
        self.stable()
        self.step(dt=310)
        self.step(dt=1010)
        assert self.g.state == "CLOSED"
        return self

    def wait(self):
        self.stable(1)
        assert self.g.state == "WAIT"
        return "#ZP1 AUTH " + self.g.ticket + " "

    def admit(self):
        cmd = self.wait() + "AMH8306"
        assert " OK " in self.step(1, line=cmd)
        return cmd

    def pass_in(self):
        self.admit()
        self.stable(0, 1)
        self.stable()
        self.step(dt=2000)
        assert self.g.state == "CLOSING"


class GateTests(unittest.TestCase):
    def test_pins_and_list(self):
        self.assertEqual((m.ENTRY,m.EXIT,m.SERVO), (27,14,18))
        self.assertEqual(m.SENSOR_PINS,(32,33,25,26))
        self.assertEqual(m.GREEN_PINS,(19,22,13,17))
        self.assertEqual(m.RED_PINS,(21,23,16,4))
        self.assertEqual((m.CLOSE_US,m.OPEN_US),(1000,2000))
        self.assertEqual(set(m.WHITELIST), pc.WHITELIST)
        self.assertEqual(pc.WHITELIST,set("AMH8306 AVN3851 BDX7640 BKT5729 CSP2195".split()))

    def test_start_blocked(self):
        f = Fixture()
        f.stable(1)
        f.step(1,dt=45000)
        self.assertEqual(f.pulses, [])

    def test_five_and_repeat(self):
        for plate in pc.WHITELIST:
            f = Fixture().start()
            line = f.wait() + plate
            self.assertIn(" OK ", f.step(1,line=line))
            self.assertIn(" NO ", f.step(1,line=line))
            self.assertEqual(f.pulses,[1000,2000])
            f.stable()
            f.step(dt=65000)
            self.assertEqual(f.g.state,"OPEN")

    def test_rejected_and_invalid(self):
        f = Fixture().start()
        prefix = f.wait()
        for bad in ["", "AMH-8306", "AMH83060", "MNX9378", "XYZ1234", "ABC1234", "AMH8306 X"]:
            self.assertFalse(pc.allowed(bad))
            f.step(1,line=prefix+bad)
        f.step(1,line="OPEN")
        self.assertEqual(f.pulses,[1000])

    def test_full_before_and_during(self):
        f = Fixture().start()
        f.stable(1,0,0)
        self.assertEqual(f.g.state, "FULL")
        f.stable(1,0,1)
        self.assertEqual(f.g.state, "WAIT")
        f.step(1,0,0,line="#ZP1 AUTH "+f.g.ticket+" AMH8306")
        self.assertEqual(f.g.state, "FULL")
        self.assertEqual(f.pulses, [1000])

    def test_conflict(self):
        f = Fixture().start()
        f.stable(1,1)
        f.stable(0,1)
        self.assertEqual(f.g.state, "CONFLICT")
        f.stable()
        f.step(dt=500)
        self.assertEqual(f.g.state, "CLOSED")
        cmd = f.wait()+"AMH8306"
        f.step(1,1,line=cmd)
        self.assertEqual(f.pulses,[1000])

    def test_timeout(self):
        f = Fixture().start()
        cmd = f.wait()+"CSP2195"
        f.step(1,dt=m.AUTH_MS,line=cmd)
        self.assertEqual(f.g.state,"EXPIRED")
        self.assertEqual(f.pulses,[1000])

    def test_cancel_old_token(self):
        f = Fixture().start()
        old = f.wait()+"CSP2195"
        f.step(line=old)
        f.stable()
        f.step(dt=500)
        f.wait()
        self.assertIn(" NO ", f.step(1,line=old))
        self.assertEqual(f.pulses,[1000])

    def test_exit_when_full(self):
        f = Fixture().start()
        f.stable(0,1,0)
        self.assertEqual(f.g.direction,"OUT")
        f.stable(1,0,0)
        f.stable()
        f.step(dt=1999)
        self.assertEqual(f.g.state,"OPEN")
        f.step(dt=1)
        f.step(dt=1000)
        self.assertEqual(f.g.state,"CLOSED")
        self.assertEqual(f.pulses,[1000,2000,1000])

    def test_noise_and_clear_restart(self):
        f = Fixture().start()
        f.step(0,1)
        f.step()
        f.admit()
        f.step(0,1)
        f.stable()
        f.step(dt=3000)
        self.assertFalse(f.g.passed)
        f.stable(0,1)
        f.step(0,1,dt=5000)
        f.stable()
        f.step(dt=1900)
        f.step(1)
        f.stable()
        f.step(dt=1999)
        self.assertEqual(f.g.state,"OPEN")
        f.step(dt=1)
        self.assertEqual(f.g.state,"CLOSING")

    def test_reopen(self):
        f = Fixture().start()
        f.pass_in()
        f.step(1)
        self.assertEqual(f.g.state,"HOLD")
        f.stable()
        f.step(dt=2000)
        f.step(dt=1000)
        self.assertEqual(f.pulses,[1000,2000,1000,2000,1000])
        self.assertEqual(f.g.state,"CLOSED")

    def test_framing(self):
        rx = m.Receiver()
        lines = [rx.feed(c, i) for i,c in enumerate("x"*100+"\r\n#ZP1 AUTH abc AMH8306\r\n")]
        self.assertEqual(list(filter(bool,lines)), ["#ZP1 AUTH abc AMH8306"])
        rx.feed("a",200)
        rx.feed("b",1100)
        self.assertEqual(rx.feed("\n",1101),"b")

    def test_no_unauthorized_write(self):
        link = pc.Link(None)
        for plate in (None, "MNX9378", "AMH83060", "ABC1234"):
            self.assertFalse(link.authorize("abc",plate)[0])

    @unittest.skipUnless(os.name=="posix","Unix虛擬序列埠測試")
    def test_usb(self):
        import pty, select
        master, slave = pty.openpty()
        self.addCleanup(os.close,master)
        self.addCleanup(os.close,slave)
        with pc.open_port(os.ttyname(slave)) as port:
            f = Fixture().start()
            f.wait()
            link = pc.Link(port)
            raw = f.g.status([False]*4, True, False).encode()+b"\r\n"
            os.write(master,b"boot\r\n"+raw[:12])
            time.sleep(.02)
            link.poll()
            self.assertIsNone(link.ticket())
            os.write(master,raw[12:])
            time.sleep(.02)
            link.poll()
            self.assertEqual(link.ticket(),f.g.ticket)
            def board():
                if not select.select([master],[],[],1)[0]:
                    return
                rx = m.Receiver()
                for c in os.read(master,100).decode():
                    line = rx.feed(c,100)
                    if line:
                        response = f.step(1,line=line)
                        os.write(master,(response+"\r\n").encode())
            t = threading.Thread(target=board)
            t.start()
            ok,_ = link.authorize(link.ticket(),"AVN3851")
            t.join()
            self.assertTrue(ok)
            self.assertEqual(f.pulses,[1000,2000])


if __name__ == "__main__":
    unittest.main(verbosity=2)
