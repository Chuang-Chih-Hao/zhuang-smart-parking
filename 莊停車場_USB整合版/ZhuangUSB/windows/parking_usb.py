"""莊停車場 Windows 端，從 camera_plate_test.py 延伸。"""
import argparse
import time
from concurrent.futures import ThreadPoolExecutor
import serial
from serial.tools import list_ports

import cv2
import pytesseract
import re
from pathlib import Path
from datetime import datetime

# =====================================
# 1. 基本設定
# =====================================

CAMERA_INDEX = 1

pytesseract.pytesseract.tesseract_cmd = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe"
)

SAVE_DIR = Path(__file__).resolve().parents[3] / '偵測'


# =====================================
# 2. 車牌白名單
# =====================================

WHITELIST = {
    "AMH8306",
    "AVN3851",
    "BDX7640",
    "BKT5729",
    "CSP2195"
}

# 3 個英文字母 + 4 個數字
PLATE_PATTERN = re.compile(r"^[A-Z]{3}[0-9]{4}$")

# =====================================
# 3. 儲存圖片（支援中文路徑）
# =====================================

def save_image(path, image):

    success, encoded = cv2.imencode(
        ".jpg",
        image,
        [cv2.IMWRITE_JPEG_QUALITY, 95]
    )

    if success:
        encoded.tofile(str(path))
        return True

    return False


# =====================================
# 4. 灰階 OCR 自動辨識
# =====================================

def recognize_plate(frame):

    gray = cv2.cvtColor(
        frame,
        cv2.COLOR_BGR2GRAY
    )

    # 高解析度的橫幅車牌圖先以兩個尺寸取得一致結果，避免再放大造成誤讀。
    # 一般攝影機畫面沿用原流程。
    if gray.shape[1] >= 1600 and gray.shape[1] >= 2 * gray.shape[0]:
        return retry_gray(gray)

    # 放大影像
    scale = 2

    enlarged = cv2.resize(
        gray,
        None,
        fx=scale,
        fy=scale,
        interpolation=cv2.INTER_CUBIC
    )

    # 降低雜訊
    enlarged = cv2.bilateralFilter(
        enlarged,
        7,
        50,
        50
    )

    # 增加邊界
    border = 40

    enlarged = cv2.copyMakeBorder(
        enlarged,
        border,
        border,
        border,
        border,
        cv2.BORDER_CONSTANT,
        value=255
    )

    candidates = []

    # 嘗試不同 OCR 排版模式
    for psm in [11, 6, 7]:

        config = (
            f"--oem 3 --psm {psm} "
            "-c tessedit_char_whitelist="
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-"
        )

        data = pytesseract.image_to_data(
            enlarged,
            lang="eng",
            config=config,
            timeout=4,
            output_type=pytesseract.Output.DICT
        )

        groups = {}

        for i, word in enumerate(data["text"]):

            word = re.sub(
                r"[^A-Z0-9]",
                "",
                word.upper()
            )

            if not word:
                continue

            key = (
                data["block_num"][i],
                data["par_num"][i],
                data["line_num"][i]
            )

            if key not in groups:
                groups[key] = []

            try:
                confidence = float(data["conf"][i])
            except ValueError:
                confidence = 0

            groups[key].append({
                "text": word,
                "left": data["left"][i],
                "top": data["top"][i],
                "width": data["width"][i],
                "height": data["height"][i],
                "confidence": max(0, confidence)
            })

        for items in groups.values():

            items.sort(
                key=lambda item: item["left"]
            )

            combined = "".join(
                item["text"] for item in items
            )

            # 必須剛好七碼
            if not PLATE_PATTERN.fullmatch(combined):
                continue

            # 計算文字範圍
            x1 = min(
                item["left"] for item in items
            )

            y1 = min(
                item["top"] for item in items
            )

            x2 = max(
                item["left"] + item["width"]
                for item in items
            )

            y2 = max(
                item["top"] + item["height"]
                for item in items
            )

            confidence_values = [
                item["confidence"] for item in items
            ]

            confidence = (
                sum(confidence_values) /
                len(confidence_values)
            )

            # 換算回原始照片座標
            x = max(0, int((x1 - border) / scale))
            y = max(0, int((y1 - border) / scale))

            w = int((x2 - x1) / scale)
            h = int((y2 - y1) / scale)

            candidates.append({
                "plate": combined,
                "confidence": confidence,
                "box": (x, y, w, h)
            })

    if not candidates:
        return retry_gray(gray)
    if len({c["plate"] for c in candidates}) != 1:
        # 同一張圖發現不同七碼時不代選車牌。
        return None

    # 選擇 OCR 信心分數最高的結果
    candidates.sort(
        key=lambda item: item["confidence"],
        reverse=True
    )

    best = candidates[0]
    # 全高文字框可能包含外框且漏掉右側字元。只在車號一致時替換座標。
    if best["box"][3] >= gray.shape[0] * .94 or best["confidence"] == 0:
        check = retry_gray(gray)
        if check:
            if check["plate"] != best["plate"]:
                return None
            return check
    return best


# =====================================
# 5. 自動擴大車牌框選範圍
# =====================================

def expand_box(box, image_shape):

    x, y, w, h = box

    height, width = image_shape[:2]

    # 文字周圍留白
    pad_x = max(15, int(w * 0.12))
    pad_y = max(12, int(h * 0.55))

    left = max(0, x - pad_x)
    top = max(0, y - pad_y)

    right = min(width, x + w + pad_x)
    bottom = min(height, y + h + pad_y)

    return left, top, right, bottom



# 原流程無結果或需要核對框線時，使用同一張照片的兩個尺寸。
def retry_gray(gray):
    height, width = gray.shape
    results = []
    for target in (640, 960):
        h = round(height * target / width)
        small = cv2.resize(gray, (target, h), interpolation=cv2.INTER_AREA)
        small = cv2.bilateralFilter(small, 7, 50, 50)
        x0, y0 = int(target * .02), int(h * .14)
        roi = small[y0:int(h * .92), x0:target-x0]
        roi = cv2.copyMakeBorder(roi, 24, 24, 24, 24, cv2.BORDER_CONSTANT, value=255)
        data = pytesseract.image_to_data(
            roi, lang="eng", timeout=3, output_type=pytesseract.Output.DICT,
            config="--oem 3 --psm 7 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-")
        idx = [i for i, s in enumerate(data["text"]) if s.strip()]
        plate = "".join(data["text"][i].strip() for i in idx).replace("-", "")
        if not PLATE_PATTERN.fullmatch(plate):
            return None
        l = min(data["left"][i] for i in idx)
        t = min(data["top"][i] for i in idx)
        r = max(data["left"][i] + data["width"][i] for i in idx)
        b = max(data["top"][i] + data["height"][i] for i in idx)
        box = (max(0, round((l - 24 + x0) * width / target)),
               max(0, round((t - 24 + y0) * height / h)),
               round((r - l) * width / target), round((b - t) * height / h))
        conf = sum(float(data["conf"][i]) for i in idx) / len(idx)
        results.append(dict(plate=plate, confidence=conf, box=box))
    if results[0]["plate"] == results[1]["plate"]:
        return max(results, key=lambda d: d["confidence"])
    return None


def save_capture(frame, folder=SAVE_DIR):
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")

    def save(kind, img):
        path = folder / f"{kind}_{stamp}.jpg"
        if not save_image(path, img):
            raise OSError(f"照片存檔失敗 {path}")

    save("original", frame)
    boxed = frame.copy()
    try:
        d = recognize_plate(frame)
        if d:
            left, top, right, bottom = expand_box(d["box"], frame.shape)
            crop = frame[top:bottom, left:right]
            if not crop.size:
                return None
            cv2.rectangle(boxed, (left, top), (right, bottom), (0, 255, 0), 3)
            cv2.putText(boxed, display_plate(d["plate"]), (left, max(25, top - 10)),
                        cv2.FONT_HERSHEY_SIMPLEX, .9, (0, 255, 0), 2)
            save("crop", crop)
        return d
    finally:
        save("boxed", boxed)


def display_plate(p):
    return p[:3] + "-" + p[3:] if p else "無法辨識"


def allowed(p):
    return bool(p and PLATE_PATTERN.fullmatch(p) and p in WHITELIST)


def result(p, ok, reason):
    print("\n" + "=" * 42)
    print("          莊停車場車牌辨識")
    print("=" * 42)
    print("辨識的車牌號碼：", display_plate(p))
    print("白名單比對：" + ("通過" if allowed(p) else "不通過"))
    print("是否可以進入：" + ("可以進入" if ok and allowed(p) else "不可以進入"))
    print("判斷原因：" + reason)
    print("=" * 42)


STATES = {"INIT": "等待車道清空", "CLOSED": "待命", "WAIT": "等待入口辨識",
          "CANCEL": "入口已離開，等待清空", "FULL": "已滿位", "CONFLICT": "進出衝突",
          "EXPIRED": "授權逾時，請清空車道後再試", "OPEN": "已發開啟指令",
          "CLOSING": "正在關閘", "HOLD": "關閘遇阻，已重新升起"}


class Link:
    def __init__(self, port):
        self.port = port
        self.buffer = b""
        self.status = None
        self.last = 0
        self.reply = None

    def poll(self):
        chunk = self.port.read(min(self.port.in_waiting, 8192))
        self.buffer += chunk
        self.parse_lines()

    def parse_lines(self):
        lines = self.buffer.split(b"\n")
        self.buffer = lines.pop()
        if len(self.buffer) > 256:
            self.buffer = b""
        for raw in lines:
            try:
                v = raw.decode("ascii").split()
            except UnicodeDecodeError:
                continue
            if v[:2] == ["#ZP1", "STATE"] and len(v) == 10:
                state, direction, token, free, spots, a, b, passed = v[2:]
                if (state not in STATES or direction not in ("-", "IN", "OUT")
                        or not re.fullmatch("[01]{4}", spots)
                        or free != str(spots.count("0"))
                        or not re.fullmatch("[01]{3}", a + b + passed)):
                    continue
                if state == "WAIT" and (not re.fullmatch("[0-9a-f]{20}", token)
                                        or free == "0" or a != "1" or b != "0"):
                    continue
                current = tuple(v[2:])
                if current != self.status:
                    place = " ".join(f"P{i+1}{'有車' if s=='1' else '空閒'}"
                                     for i, s in enumerate(spots))
                    print(f"{place}｜剩餘 {free}/4｜入口 {a} 出口 {b}｜{direction} {STATES[state]}")
                self.last, self.status = time.monotonic(), current
            elif (v[:2] == ["#ZP1", "OK"] and len(v) == 4) or (
                    v[:2] == ["#ZP1", "NO"] and len(v) == 3):
                self.reply = v[1:]

    def online(self):
        return self.status is not None and time.monotonic() - self.last < 1.6

    def ticket(self):
        if self.online() and self.status[0] == "WAIT":
            return self.status[2]
        return None

    def authorize(self, token, p):
        if not allowed(p):
            return False, "未列入白名單" if p else "車牌辨識失敗"
        self.poll()
        if not token or self.ticket() != token:
            return False, "入口請求已變更、逾時或連線中斷"
        self.reply = None
        packet = f"#ZP1 AUTH {token} {p}\r\n".encode("ascii")
        if self.port.write(packet) != len(packet):
            return False, "授權傳送不完整，請確認閘門狀態"
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            self.poll()
            if self.reply == ["OK", token, p]:
                return True, "ESP32已接收授權並送出開閘訊號，請確認柵欄已升起"
            if self.reply == ["NO", token]:
                return False, "ESP32拒絕授權，請確認車道及剩餘車位"
            time.sleep(.01)
        return False, "未收到確認，閘門狀態未知，請勿通行或重送"


def open_port(name):
    port = serial.Serial(port=None, baudrate=115200, timeout=0, write_timeout=.5)
    port.port = name
    port.dtr = False
    port.rts = False
    port.open()
    port.reset_input_buffer()
    return port


def run(port, auto, link=None):
    if link is None:
        link = Link(port)
    start = time.monotonic()
    while not link.online():
        link.poll()
        if time.monotonic() - start > 8:
            raise RuntimeError("收不到莊停車場狀態，請確認COM、main.py與ESP32啟動狀態")
        time.sleep(.03)
    cap = cv2.VideoCapture(CAMERA_INDEX, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap.release()
        cap = cv2.VideoCapture(CAMERA_INDEX)
    job = taken = token = None
    changed = time.monotonic()
    previous = None
    try:
        if not cap.isOpened():
            raise RuntimeError("無法開啟 Logitech Index 1")
        print("自動模式，每次入口請求只拍一張" if auto else "手動模式，入口待驗時按 S 拍一張")
        print("按 Q 結束。照片儲存位置", SAVE_DIR)
        with ThreadPoolExecutor(max_workers=1) as pool:
            while True:
                link.poll()
                if not link.online():
                    raise RuntimeError("ESP32狀態中斷，停止授權，請確認現場")
                ok, frame = cap.read()
                if not ok:
                    raise RuntimeError("攝影機影像讀取失敗，停止授權")
                current = link.ticket()
                if current != previous:
                    previous, changed = current, time.monotonic()
                display = frame.copy()
                hint = "AUTO" if auto else "S: Capture"
                state = "OCR..." if job else link.status[0]
                cv2.putText(display, f"{state} | {hint} | Q: Quit", (20, 40),
                            cv2.FONT_HERSHEY_SIMPLEX, .75, (0, 255, 0), 2)
                cv2.imshow("Logitech Entry Camera", display)
                key = cv2.waitKey(1) & 255
                if key in (ord("q"), ord("Q")):
                    if job:
                        print("已取消待處理授權，等待本張存檔完成")
                    break
                if job:
                    if job.done():
                        try:
                            detection = job.result()
                        except Exception as exc:
                            result(None, False, "辨識或存檔失敗 " + str(exc))
                        else:
                            p = detection["plate"] if detection else None
                            try:
                                permit, why = link.authorize(token, p)
                            except (OSError, serial.SerialException):
                                result(p, False, "USB異常，閘門狀態未知，請勿通行")
                                raise
                            result(p, permit, why)
                        job = None
                    continue
                manual = key in (ord("s"), ord("S"))
                if manual and not current:
                    print("沒有可用的入口請求，未拍攝。", STATES[link.status[0]])
                if current and current != taken and (manual or (
                        auto and time.monotonic() - changed >= .35)):
                    token = taken = current
                    job = pool.submit(save_capture, frame.copy())
                    print("已拍攝一張，正在辨識")
    finally:
        cap.release()
        cv2.destroyAllWindows()


def main():
    parser = argparse.ArgumentParser(description="莊停車場 USB 版")
    parser.add_argument("--ports", action="store_true", help="只列出序列埠")
    parser.add_argument("--port", help="指定ESP32序列埠")
    parser.add_argument("--auto", action="store_true", help="入口觸發自動拍一張")
    args = parser.parse_args()
    if args.ports:
        for item in list_ports.comports():
            print(item.device, item.description)
        return
    if not args.port:
        parser.error("請先用 --ports 查詢，再用 --port 指定ESP32連接埠")
    try:
        with open_port(args.port) as port:
            run(port, args.auto)
    except (OSError, serial.SerialException, RuntimeError, cv2.error) as exc:
        raise SystemExit(f"停止執行，請檢查連線與閘門。{exc}")
    except KeyboardInterrupt:
        print("停止電腦端辨識")


if __name__ == "__main__":
    main()
