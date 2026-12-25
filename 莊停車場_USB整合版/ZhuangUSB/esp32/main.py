"""莊停車場 | ESP32 MicroPython。以 USB 主控台收授權，不重設 UART 或腳位。"""
import os
import sys
import time

SENSOR_PINS = (32, 33, 25, 26)
GREEN_PINS = (19, 22, 13, 17)
RED_PINS = (21, 23, 16, 4)
ENTRY, EXIT, SERVO = 27, 14, 18
CLOSE_US, OPEN_US = 1000, 2000
CLEAR_DELAY_MS, CLOSING_MS = 2000, 1000
STABLE_MS, AUTH_MS = 90, 20000
WHITELIST = ("AMH8306", "AVN3851", "BDX7640", "BKT5729", "CSP2195")

try:
    diff = time.ticks_diff
except AttributeError:  # 電腦端模擬測試
    def diff(now, then):
        return now - then


class Filter:
    def __init__(self):
        self.raw = self.value = self.since = None

    def update(self, raw, now):
        if self.raw != raw:
            self.raw, self.since = raw, now
        if diff(now, self.since) >= STABLE_MS:
            self.value = raw
        return self.value


class Gate:
    def __init__(self, pulse):
        self.pulse = pulse
        self.state, self.direction, self.ticket = "INIT", "-", "-"
        self.clear = self.started = None
        self.passed = False
        self.a, self.b, self.spaces = Filter(), Filter(), Filter()
        self.boot = "".join("%02x" % b for b in os.urandom(6))
        self.count = 0
        self.managed = globals().get('USB_MANAGED', False)
        self.allowed = () if self.managed else WHITELIST
        self.staging = None
        self.version = self.ride = ''
        self.remote = self.request_close = False

    def sync_list(self, parts):
        # 逐筆接收、完整核對筆數後才換表。同步中不放行。
        if len(parts) != 3 or parts[0] != '#ZP1':
            return None
        cmd, arg = parts[1:]
        if cmd == 'BEGIN' and len(arg) == 24 and all(c in '0123456789abcdef' for c in arg):
            self.staging = []
            self.version = arg
            self.allowed = ()
        elif cmd == 'ADD' and self.staging is not None:
            if (len(arg) == 7 and all('A' <= c <= 'Z' for c in arg[:3])
                    and all('0' <= c <= '9' for c in arg[3:]) and len(self.staging)<100
                    and arg not in self.staging and arg != 'MNX9378'):
                self.staging.append(arg)
            else:
                self.staging = None
        elif cmd == 'COMMIT' and self.staging is not None:
            if arg == str(len(self.staging)):
                self.allowed = tuple(self.staging)
                self.staging = None
                return '#ZP1 LIST ' + self.version
            self.staging = None

    def move(self, now, opening):
        self.pulse(OPEN_US if opening else CLOSE_US)
        self.state = "OPEN" if opening else "CLOSING"
        self.started, self.clear, self.ticket = now, None, "-"

    def block(self, reason):
        self.state, self.ticket, self.clear = reason, "-", None

    def clear_for(self, now, empty, delay):
        if not empty:
            self.clear = None
        elif self.clear is None:
            self.clear = now
        return self.clear is not None and diff(now, self.clear) >= delay

    def update(self, now, entry, exit_car, free, line=""):
        # entry、exit_car 是遮擋狀態。開閘需穩定觸發，取消授權及關閘中斷即時處理。
        a = self.a.update(entry, now)
        b = self.b.update(exit_car, now)
        stable_free = self.spaces.update(free, now)
        empty = (not entry and not exit_car and a is False and b is False
                 and diff(now, self.a.since) >= STABLE_MS
                 and diff(now, self.b.since) >= STABLE_MS)
        parts = line.split()
        if self.managed and len(parts)==3 and parts[1] in ('BEGIN','ADD','COMMIT'):
            reply = self.sync_list(parts)
        else:
            reply = None
        auth = len(parts) == 4 and parts[:2] == ["#ZP1", "AUTH"]
        if auth and len(parts[2]) <= 24:
            reply = "#ZP1 NO " + parts[2]

        if self.state == "INIT":
            if self.clear_for(now, empty, 300):
                self.move(now, False)

        elif self.state == "CLOSING":
            if entry or exit_car:
                # 延續原本的關閘中斷保護。不是新通行，清空後再關。
                self.move(now, True)
                self.state = "HOLD"
            elif diff(now, self.started) >= CLOSING_MS:
                self.state, self.direction, self.passed = "CLOSED", "-", False
                self.remote = self.request_close = False
                self.ride = ''

        elif self.state == "OPEN" or self.state == "HOLD":
            if self.state == "OPEN":
                if (self.direction == "IN" and b) or (self.direction == "OUT" and a):
                    self.passed = True
            if (self.remote and self.state == 'OPEN' and self.passed and empty
                    and parts == ['#ZP1','CLOSE',self.ride]):
                self.request_close = True
                reply = '#ZP1 ACCEPT ' + self.ride
            if not empty:
                self.request_close = False
            delay = 12000 if self.remote and not self.request_close and self.state == 'OPEN' else CLEAR_DELAY_MS
            if self.clear_for(now, empty and (self.passed or self.state == "HOLD"), delay):
                self.move(now, False)

        elif self.state in ("CONFLICT", "EXPIRED", "CANCEL"):
            if self.clear_for(now, empty, 400):
                self.state, self.clear = "CLOSED", None

        elif entry and exit_car:
            self.block("CONFLICT")

        elif self.state == "WAIT":
            if exit_car or not entry:
                self.block("CONFLICT" if exit_car else "CANCEL")
            elif free == 0:
                self.block("FULL")
            elif diff(now, self.started) >= AUTH_MS:
                self.block("EXPIRED")
            elif (auth and parts[2] == self.ticket and parts[3] in self.allowed
                  and a and b is False and stable_free and free):
                self.remote = self.managed
                self.ride = self.ticket
                self.direction, self.passed = "IN", False
                self.move(now, True)
                reply = "#ZP1 OK " + parts[2] + " " + parts[3]

        elif self.state == "FULL" and (exit_car or not entry):
            self.block("CONFLICT" if exit_car else "CANCEL")

        elif self.state in ("CLOSED", "FULL"):
            if a and entry and b is False and not exit_car:
                if free == 0:
                    self.block("FULL")
                elif stable_free and stable_free == free:
                    self.count += 1
                    self.ticket = self.boot + ("%08x" % self.count)
                    self.state, self.started = "WAIT", now
            elif b and exit_car and a is False and not entry:
                self.direction, self.passed = "OUT", False
                self.move(now, True)
        return reply

    def status(self, occupancy, entry, exit_car):
        return "#ZP1 STATE %s %s %s %d %s %d %d %d" % (
            self.state, self.direction, self.ticket, 4 - sum(occupancy),
            "".join("1" if s else "0" for s in occupancy),
            int(entry), int(exit_car), int(self.passed))


class Receiver:
    """限長、限時，保留分段訊息。從不等待整行或執行輸入字串。"""
    def __init__(self):
        self.buf, self.drop, self.last = "", False, None

    def feed(self, c, now):
        if self.last is not None and diff(now, self.last) > 500:
            self.buf, self.drop = "", False
        self.last = now
        if c in ("\r", "\n"):
            line = "" if self.drop else self.buf
            self.buf, self.drop = "", False
            return line
        if len(self.buf) >= 72 or not (" " <= c <= "~"):
            self.drop = True
        if not self.drop:
            self.buf += c
        return ""


def main():
    from machine import Pin, PWM
    try:
        import select
    except ImportError:
        import uselect as select
    poll = select.poll()
    poll.register(sys.stdin, select.POLLIN)
    rx = Receiver()
    spaces = [Pin(p, Pin.IN) for p in SENSOR_PINS]
    greens = [Pin(p, Pin.OUT, value=0) for p in GREEN_PINS]
    reds = [Pin(p, Pin.OUT, value=0) for p in RED_PINS]
    sensor_a, sensor_b = Pin(ENTRY, Pin.IN), Pin(EXIT, Pin.IN)
    servo = PWM(Pin(SERVO), freq=50)
    servo.duty_u16(0)
    last, sent = None, time.ticks_ms()
    try:
        gate = Gate(lambda us: servo.duty_ns(us * 1000))
        while True:
            now = time.ticks_ms()
            line = ""
            for _ in range(80):
                events = poll.poll(0)
                if not events or not (events[0][1] & select.POLLIN):
                    break
                char = sys.stdin.read(1)
                if not char:
                    break
                line = rx.feed(char, now)
                if line:
                    break
            occupied = tuple(s.value() == 0 for s in spaces)
            for i in range(4):
                greens[i].value(int(not occupied[i]))
                reds[i].value(int(occupied[i]))
            a, b = sensor_a.value() == 0, sensor_b.value() == 0
            now = time.ticks_ms()
            reply = gate.update(now, a, b, 4 - sum(occupied), line)
            if reply:
                print(reply)
            status = gate.status(occupied, a, b)
            if status != last or diff(now, sent) >= 400:
                print(status)
                last, sent = status, now
            time.sleep_ms(30)
    except KeyboardInterrupt:
        pass
    finally:
        servo.deinit()
        for led in greens + reds:
            led.off()


if __name__ == "__main__":
    main()
