"""手持鏡頭測試。展示圖與辨識影像各自取得，真實閘門須有人看管。"""
import argparse, threading, time, secrets, tkinter as tk
from PIL import Image,ImageTk
from cv2_enumerate_cameras import enumerate_cameras
from usb_live import Live,ROOT,pc,exchange,REMOTE,start
from device_setup import token
cv=pc.cv2

class Camera:
    def __init__(self):
        cams=[x for x in enumerate_cameras(cv.CAP_DSHOW) if x.index==pc.CAMERA_INDEX]
        if not cams or 'C270' not in cams[0].name:
            raise RuntimeError('Index 1 不是 C270，停止啟動')
        self.cap=cv.VideoCapture(pc.CAMERA_INDEX,cv.CAP_DSHOW)
        self.frame=None
        self.running=True
        self.worker=threading.Thread(target=self.read,daemon=True)
        self.worker.start()
        until=time.monotonic()+6
        while not self.ready() and time.monotonic()<until:
            time.sleep(.05)
        if not self.ready():
            self.close()
            raise RuntimeError('無法取得 C270 影像')
    def read(self):
        while self.running:
            ok,f=self.cap.read()
            if not ok:
                self.frame=None
                break
            self.frame=(time.monotonic(),f)
        self.cap.release()
    def ready(self):
        pair=self.frame
        return bool(pair and time.monotonic()-pair[0]<.6)
    def scan(self):
        pair=self.frame
        if not pair or time.monotonic()-pair[0]>.5:
            return ''
        d=pc.save_capture(pair[1].copy())
        return d['plate'] if d else ''
    def close(self):
        self.running=False
        self.worker.join(timeout=2)

class Deck:
    def __init__(self,paths):
        self.paths=list(paths)
        self.remaining=[]
        self.last=None

    def draw(self):
        if not self.remaining:
            self.remaining=self.paths.copy()
            secrets.SystemRandom().shuffle(self.remaining)
            if len(self.remaining)>1 and self.remaining[-1]==self.last:
                self.remaining[0],self.remaining[-1]=self.remaining[-1],self.remaining[0]
        self.last=self.remaining.pop()
        return self.last

def display(port,camera,key):
    # Keep USB polling independent of native window dragging and resizing.
    paths=sorted(ROOT.glob('車牌辨識_*/*.png'))
    deck=Deck(paths)
    stop=threading.Event()
    ready=threading.Event()
    errors=[]
    live=None
    def pump():
        nonlocal live
        try:
            live=Live(port,None,ROOT/'usb-journal.sqlite',lambda d:exchange(REMOTE,key,d),camera)
            live.repeat=[]
            ready.set()
            update=0
            while True:
                live.step()
                if stop.is_set() and live.status and live.status[0]=='CLOSED' and live.status[5:7]==('0','0'):
                    break
                if time.monotonic()>update:
                    live.repeat=[p for p in paths if live.occupied(p.stem.replace('-',''))]
                    update=time.monotonic()+1
                time.sleep(.016)
        except Exception as exc:
            errors.append(exc)
        finally:
            ready.set()
            if live:
                live.pool.shutdown()
                live.db.close()
    worker=threading.Thread(target=pump)
    worker.start()
    ready.wait()
    if errors:
        raise errors[0]
    root=tk.Tk()
    root.withdraw()
    root.title('莊停車場  |  C270 手持實測')
    root.configure(bg='#0b1726')
    w,h=min(1100,int(root.winfo_screenwidth()*.86)),min(740,int(root.winfo_screenheight()*.83))
    root.geometry(f'{w}x{h}+48+42')
    root.minsize(660,420)
    canvas=tk.Canvas(root,bg='#0b1726',highlightthickness=0)
    canvas.pack(fill='both',expand=True)
    def label(text,size,color='#f2f7ff',anchor='w'):
        return canvas.create_text(0,0,text=text,font=('Microsoft JhengHei',size,'bold'),fill=color,anchor=anchor)
    title=label('手持鏡頭測試',16)
    helptext=label('空白鍵 換圖   F2 在場車牌   × 隱藏   Esc 結束程式',11,'#a0bad2','e')
    picture=canvas.create_image(0,0)
    preview=canvas.create_image(0,0)
    status=label('正在連接網站',13,'#6ce6bc')
    result=label('',12)
    tip=label('對準車牌後觸發 A，白名單通過會實際升桿。',11,'#bccfe2')
    current=None
    def layout(e=None):
        nonlocal w,h
        if e:
            w,h=e.width,e.height
        for obj,x,y in [(title,.035,.06),(helptext,.965,.06),(picture,.5,.41),(preview,.15,.85),
                        (status,.3,.765),(result,.3,.85),(tip,.3,.94)]:
            canvas.coords(obj,x*w,y*h)
        canvas.itemconfigure(result,width=int(w*.68))
        if current and w>10 and h>10:
            with Image.open(current) as image:
                image=image.convert('RGB')
                scale=min(w*.91/image.width,h*.57/image.height)
                image=image.resize((max(1,int(image.width*scale)),max(1,int(image.height*scale))),Image.Resampling.LANCZOS)
                canvas.pic=ImageTk.PhotoImage(image)
            canvas.itemconfigure(picture,image=canvas.pic)
    def choose(e=None):
        nonlocal current
        if e and live.status and (live.status[0]!='CLOSED' or live.status[5:7]!=('0','0')):
            return
        if e and e.keysym=='F2':
            choices=live.repeat
            if not choices:
                return
            current=secrets.choice(choices)
        else:
            current=deck.draw()
        layout()
    def hide():
        live.display_enabled=False
    def quit_ui(e=None):
        if live.status and live.status[0]=='CLOSED' and live.status[5:7]==('0','0'):
            stop.set()
    canvas.bind('<Configure>',layout)
    root.protocol('WM_DELETE_WINDOW',hide)
    root.bind('<Escape>',quit_ui)
    root.bind('<space>',choose)
    root.bind('<F2>',choose)
    last=0
    try:
        while worker.is_alive():
            if live.display_enabled!=live.display_visible:
                if live.display_enabled:
                    choose()
                    root.deiconify()
                    root.lift()
                else:
                    root.withdraw()
                live.display_visible=live.display_enabled
            now=time.monotonic()
            if live.display_visible and now-last>.08:
                last=now
                pair=camera.frame
                if pair:
                    img=Image.fromarray(cv.cvtColor(pair[1],cv.COLOR_BGR2RGB))
                    img.thumbnail((int(w*.23),int(h*.24)))
                    canvas.thumb=ImageTk.PhotoImage(img)
                    canvas.itemconfigure(preview,image=canvas.thumb)
                if live.status:
                    phase=live.status[0]
                    sync='已同步' if live.version and not live.last_error else '等待網站同步'
                    if not camera.ready():sync='鏡頭中斷，停止入場授權'
                    canvas.itemconfigure(status,text=f'C270   {sync}   ·   {phase}   ·   剩餘 {live.status[3]} / 4')
                    hint={'CLOSED':'等待入口 A 觸發','OPEN':'已發升桿訊號，目視確認後通過對側','CLOSING':'關閘中，請勿進入','HOLD':'遇阻，保持清空','FULL':'車位已滿','EXPIRED':'已逾時，清空後重試','CANCEL':'請清空車道','CONFLICT':'方向衝突，請清空兩側'}.get(phase,live.feedback)
                    canvas.itemconfigure(result,text=(pc.display_plate(live.plate)+'　' if live.plate else '')+hint,
                                         fill='#ff817a' if '重複進入' in hint else '#f2f7ff')
            root.update()
            time.sleep(.016)
    finally:
        stop.set()
        worker.join()
        root.destroy()
    if errors:
        raise errors[0]

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--supervised',action='store_true',required=True)
    key=token()
    opts=parser.parse_args()
    camera=Camera()
    try:
        start('COM5',lambda port:display(port,camera,key),managed=True)
    finally:
        camera.close()
