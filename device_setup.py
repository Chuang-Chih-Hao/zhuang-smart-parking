"""使用 Windows 目前使用者的 DPAPI 保護裝置憑證。"""
import os, win32crypt
from pathlib import Path

FILE = Path(os.environ['USERPROFILE'])/'AppData/Local/ZhuangUSB/device.dpapi'
def convert(data, encrypt):
    if encrypt:
        return win32crypt.CryptProtectData(data.encode('ascii'),'ZhuangUSB',None,None,None,1).hex()
    return win32crypt.CryptUnprotectData(bytes.fromhex(data),None,None,None,1)[1].decode('ascii')

def token():
    return convert(FILE.read_text(encoding='ascii'),False)

if __name__ == '__main__':
    import tkinter as tk
    from tkinter import simpledialog, messagebox
    root = tk.Tk()
    root.withdraw()
    root.attributes('-topmost', True)
    key = simpledialog.askstring('莊停車場｜Render 裝置連線',
        '請貼上 zhuang-smart-parking 的 DEVICE_TOKEN。\n只供此帳號以 Windows 加密保存，請勿輸入管理員密碼。',show='*',parent=root)
    if key and key.strip() and key.strip().isascii() and key.strip().isprintable():
        FILE.parent.mkdir(parents=True,exist_ok=True)
        encrypted=convert(key.strip(),True)
        if convert(encrypted,False)!=key.strip():
            raise RuntimeError('加密核對失敗')
        FILE.write_text(encrypted,encoding='ascii')
        messagebox.showinfo('莊停車場','裝置憑證已加密保存，仍需連線驗證。',parent=root)
