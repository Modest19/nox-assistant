"""Nox 0.5 — offline Windows desktop assistant."""
from __future__ import annotations
import ctypes, datetime as dt, json, os, queue, subprocess, sys, threading, time, traceback, webbrowser, math
from array import array
import io, wave
from wake import Segmenter, features, calibrate, matches
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
from core import (Conversation, WakeGate, VoiceDialogue, DIALOGUE_TIMEOUT, DIALOGUE_STOP, normalize, route, strip_wake, APP_NAMES, Intent,
                  speech_alternatives, grammar_phrases, speech_proposal, clean_command, learned_app, format_duration, BRAIN_MODELS, BRAIN_SCHEMA, BRAIN_ALLOWED, brain_result, brain_messages, command_evidence, refined_speech, greeting_alternative)
from urllib.parse import quote_plus
import updater
import setup_voice as voices
import setup_model as speech_models
from orb import DigitalOrb

BASE=Path(__file__).resolve().parent
DATA=Path(os.environ.get('LOCALAPPDATA',str(Path.home()))) / 'Nox'
MODEL=BASE/'models'/'vosk-model-small-ru-0.22'
CONFIG=DATA/'settings.json'
BG='#101216'; RAIL='#171d19'; PANEL='#1a201d'; PANEL2='#293129'; BORDER='#343c34'; FG='#e8e8dc'; MUTED='#a6afa3'; GOLD='#e7c68b'; GREEN='#9ec6a6'; RED='#ee9b87'
FONT='Segoe UI' if os.name=='nt' else 'DejaVu Sans'
DEFAULT={'mic':False,'voice':True,'custom_apps':{},'autostart':False,'animation':True,'animation_fps':60,'interface_scale':'auto','brain_enabled':False,'continuous_dialogue':True,'precise_speech':True,'brain_model':'qwen3:1.7b','wake_profile':None,'voice_id':voices.DEFAULT_VOICE,'speech_aliases':{}}
HELP=[('Новые команды','Покажи состояние системы · Поставь громкость на 40 процентов · Сколько будет 12 умножить на 17 · Повтори ответ · Открой настройки Нокса'),('Время и состояние','Сколько времени? · Какое сегодня число? · Заряд батареи'),('Программы','Открой калькулятор · Запусти блокнот · Открой YouTube'),('Мультимедиа','Громче · Тише · Выключи звук · Пауза · Следующий трек'),('Таймеры','Таймер на пять минут · Напомни через 10 минут сделать перерыв · Отмени таймеры'),('Поиск','Найди файл механика · Найди на Ютубе музыку · Загугли погоду · Сделай скриншот'),('Управление','Заблокируй компьютер · Отключи микрофон · Покажи команды')]
KEYS={'volume_up':0xAF,'volume_down':0xAE,'mute_toggle':0xAD,'play_pause':0xB3,'next':0xB0,'previous':0xB1}

def load_config():
    try:
        obj=json.loads(CONFIG.read_text(encoding='utf-8'))
        if not isinstance(obj,dict): return DEFAULT.copy()
        cfg=DEFAULT|obj
        if cfg.get('brain_model') not in BRAIN_MODELS:cfg['brain_model']='qwen3:1.7b'
        cfg['brain_enabled']=cfg.get('brain_enabled') is True
        cfg['continuous_dialogue']=cfg.get('continuous_dialogue') is True
        cfg['precise_speech']=cfg.get('precise_speech') is True
        if cfg.get('animation_fps') not in (30,60):cfg['animation_fps']=60
        if cfg.get('interface_scale') not in ('auto',90,100,110,125,150):cfg['interface_scale']='auto'
        if not isinstance(cfg.get('custom_apps'),dict): cfg['custom_apps']={}
        if cfg.get('voice_id') not in voices.VOICES:cfg['voice_id']=voices.DEFAULT_VOICE
        if not isinstance(cfg.get('speech_aliases'),dict):cfg['speech_aliases']={}
        cfg['speech_aliases']={k:v for k,v in cfg['speech_aliases'].items() if isinstance(k,str) and isinstance(v,str) and v in APP_NAMES}
        return cfg
    except (OSError,ValueError): return DEFAULT.copy()

def save_config(cfg):
    DATA.mkdir(parents=True,exist_ok=True)
    t=CONFIG.with_suffix('.tmp'); t.write_text(json.dumps(cfg,ensure_ascii=False,indent=2),encoding='utf-8'); t.replace(CONFIG)

def folder(name):
    # Windows known folders may be redirected to OneDrive, so include both common layouts.
    candidates=[]
    if os.name=='nt':
        try:
            import winreg
            vals={'Desktop':'Desktop','Documents':'Personal','Pictures':'My Pictures','Downloads':'{374DE290-123F-4565-9164-39C4925E467B}'}
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders') as k:
                value,_=winreg.QueryValueEx(k,vals[name]); candidates.append(Path(os.path.expandvars(value)))
        except (OSError, KeyError): pass
    candidates.extend([Path.home()/name,Path(os.environ.get('OneDrive',str(Path.home()/'OneDrive')))/name])
    return next((p for p in candidates if p.is_dir()),candidates[0])

def open_path(path):
    path=Path(path)
    if not path.exists(): raise FileNotFoundError(str(path))
    os.startfile(str(path))

def volume_endpoint():
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    speakers=AudioUtilities.GetSpeakers()
    if hasattr(speakers,'EndpointVolume'):return speakers.EndpointVolume
    from ctypes import cast, POINTER
    from comtypes import CLSCTX_ALL
    return cast(speakers.Activate(IAudioEndpointVolume._iid_,CLSCTX_ALL,None),POINTER(IAudioEndpointVolume))

def media(action):
    if action in ('mute','unmute'):
        volume_endpoint().SetMute(int(action=='mute'),None);return
    key=KEYS[action]
    for _ in range(2 if action.startswith('volume_') else 1):
        ctypes.windll.user32.keybd_event(key,0,0,0); ctypes.windll.user32.keybd_event(key,0,2,0)

def nox_icon_image(size=256):
    """Same original mark at every Windows icon size, rasterized with antialiasing."""
    from PIL import Image,ImageDraw
    n=max(128,size*3)
    im=Image.new('RGBA',(n,n),(0,0,0,0));d=ImageDraw.Draw(im)
    def xy(a,b,c,e):return tuple(round(x*n/256) for x in (a,b,c,e))
    def stroke(v):return max(1,round(v*n/256))
    d.rounded_rectangle(xy(5,5,251,251),radius=stroke(36),fill=(18,23,20,255))
    d.ellipse(xy(41,41,215,215),outline=(231,198,139,255),width=stroke(13))
    d.arc(xy(23,23,233,233),start=205,end=327,fill=(231,198,139,255),width=stroke(8))
    d.arc(xy(68,68,188,188),start=25,end=285,fill=(139,168,132,255),width=stroke(6))
    d.ellipse(xy(166,34,197,65),fill=(255,226,164,255))
    return im.resize((size,size),Image.Resampling.LANCZOS)

def set_windows_app_identity():
    """Give the real Python GUI a stable Windows shell identity, separate from Python."""
    if os.name!='nt':return
    try:
        from ctypes import wintypes
        fn=ctypes.WinDLL('shell32',use_last_error=True).SetCurrentProcessExplicitAppUserModelID
        fn.argtypes=[wintypes.LPCWSTR];fn.restype=ctypes.c_long
        fn('Nox.DesktopAssistant')
    except (AttributeError,OSError):pass

def nox_ico_bytes():
    """Traditional 32-bit DIB ICO, including AND masks for older Tk/Win32 loaders."""
    import struct
    sizes=(16,20,24,32,40,48,64,128,256)
    headers=[];frames=[];offset=6+16*len(sizes)
    for size in sizes:
        image=nox_icon_image(size)
        # ICO stores the DIB bottom-up and appends a 1-bit AND mask.
        from PIL import Image
        rgba=image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        bgra=rgba.tobytes('raw','BGRA')
        stride=((size+31)//32)*4;mask=bytearray(stride*size)
        alpha=rgba.getchannel('A').tobytes()
        for row in range(size):
            for col in range(size):
                if alpha[row*size+col]==0:mask[row*stride+col//8]|=128>>(col%8)
        dib=struct.pack('<IiiHHIIiiII',40,size,size*2,1,32,0,len(bgra),0,0,0,0)+bgra+mask
        dim=size if size<256 else 0
        headers.append(struct.pack('<BBBBHHII',dim,dim,0,0,1,32,len(dib),offset))
        frames.append(dib);offset+=len(dib)
    return struct.pack('<HHH',0,1,len(sizes))+b''.join(headers)+b''.join(frames)

def write_nox_icon():
    DATA.mkdir(parents=True,exist_ok=True)
    path=DATA/'nox.ico';data=nox_ico_bytes()
    if not path.is_file() or path.read_bytes()!=data:
        temporary=DATA/'nox.ico.tmp';temporary.write_bytes(data);os.replace(temporary,path)
    return path

def apply_windows_window_icons(root,path):
    """Apply WM_SETICON to Tk's actual outer HWND, not the inner Tk client."""
    if os.name!='nt':return False
    try:
        from ctypes import wintypes
        user=ctypes.WinDLL('user32',use_last_error=True)
        ancestor=user.GetAncestor;ancestor.argtypes=[wintypes.HWND,wintypes.UINT];ancestor.restype=wintypes.HWND
        load=user.LoadImageW;load.argtypes=[wintypes.HINSTANCE,wintypes.LPCWSTR,wintypes.UINT,ctypes.c_int,ctypes.c_int,wintypes.UINT];load.restype=wintypes.HANDLE
        send=user.SendMessageW;send.argtypes=[wintypes.HWND,wintypes.UINT,ctypes.c_size_t,ctypes.c_ssize_t];send.restype=ctypes.c_ssize_t
        metrics=user.GetSystemMetrics;metrics.argtypes=[ctypes.c_int];metrics.restype=ctypes.c_int
        outer=ancestor(root.winfo_id(),2) or root.winfo_id()
        handles=getattr(root,'_nox_native_icons',None)
        if not handles:
            handles={}
            for kind,x,y in ((0,49,50),(1,11,12)):
                handle=load(None,str(path),1,max(16,metrics(x)),max(16,metrics(y)),0x10)
                if handle:handles[kind]=handle
            root._nox_native_icons=handles
        for kind,handle in handles.items():send(outer,0x0080,kind,handle)
        return bool(handles) and all(send(outer,0x007f,k,0)==v for k,v in handles.items())
    except (AttributeError,OSError,tk.TclError):return False

def set_nox_window_icon(root):
    from PIL import ImageTk
    root._nox_icons=[ImageTk.PhotoImage(nox_icon_image(size),master=root) for size in (16,24,32,48,64)]
    root.iconphoto(False,*root._nox_icons)
    root.iconphoto(True,*root._nox_icons)
    if os.name=='nt':
        try:
            path=write_nox_icon()
            try:root.iconbitmap(default=str(path));root.iconbitmap(str(path))
            except tk.TclError:pass
            def apply(event=None):
                if event is not None and event.widget is not root:return
                if root.winfo_exists():apply_windows_window_icons(root,path)
            root.bind('<Map>',apply,add='+')
            root.after(200,apply)
        except (OSError,tk.TclError):pass

def make_desktop_shortcut(base):
    """User-requested shortcut with Nox's own icon, without changing old pinned icons."""
    if os.name!='nt':raise RuntimeError('Ярлык доступен только на Windows.')
    from win32com.client import Dispatch
    icon=write_nox_icon();desktop=folder('Desktop')
    desktop.mkdir(parents=True,exist_ok=True)
    launcher=base/'Nox.exe'
    target=launcher if launcher.is_file() else base/'.venv'/'Scripts'/'pythonw.exe'
    if not target.is_file():raise RuntimeError('Не найден установленный Nox.')
    shell=Dispatch('WScript.Shell')
    path=desktop/'Nox.lnk'
    if path.exists():
        existing=shell.CreateShortcut(str(path))
        if str(existing.TargetPath).casefold() not in (str(launcher).casefold(),str(base/'.venv'/'Scripts'/'pythonw.exe').casefold()):
            path=desktop/'Nox (локальный).lnk'
            if path.exists():
                raise RuntimeError('На рабочем столе уже есть ярлыки Nox. Переименуй старый ярлык и повтори.')
    link=shell.CreateShortcut(str(path))
    link.TargetPath=str(target)
    link.Arguments='' if target==launcher else '"'+str(base/'nox.py')+'"'
    link.WorkingDirectory=str(base);link.IconLocation=str(icon)+',0';link.Description='Nox — локальный помощник'
    link.Save()
    return path


def launcher_icon(stub):
    """Replace the bundled launcher's icon resources in place, leaving its code intact."""
    import struct
    from PIL import Image,ImageDraw
    data=bytearray(stub)
    pe=struct.unpack_from('<I',data,0x3c)[0]
    if data[pe:pe+4]!=b'PE\0\0':raise ValueError('Not a PE launcher')
    count,opsize=struct.unpack_from('<H12xH',data,pe+6)
    table=pe+24+opsize
    for i in range(count):
        off=table+40*i
        if data[off:off+8].rstrip(b'\0')==b'.rsrc':
            _,rva,rawsize,raw=struct.unpack_from('<IIII',data,off+8);break
    else:raise ValueError('No icon resource section')
    def entries(offset):
        named,ids=struct.unpack_from('<HH',data,raw+offset+12)
        return [struct.unpack_from('<II',data,raw+offset+16+i*8) for i in range(named+ids)]
    def directory(entries_list,ident):
        off=next(v for k,v in entries_list if k==ident)
        if not off&0x80000000:raise ValueError('Missing resource directory')
        return entries(off&0x7fffffff)
    def leaf(name_entries):
        _,leaf_offset=name_entries[0]
        if leaf_offset&0x80000000:raise ValueError('Expected resource leaf')
        leaf_offset+=raw
        addr,size=struct.unpack_from('<II',data,leaf_offset)
        pos=raw+addr-rva
        if pos<raw or pos+size>raw+rawsize:raise ValueError('Invalid resource')
        return leaf_offset,pos,size
    types=entries(0);groups=directory(types,14);icons=directory(types,3)
    _,group_off,group_size=leaf(directory(groups,groups[0][0]))
    n=struct.unpack_from('<H',data,group_off+4)[0]
    if 6+n*14>group_size:raise ValueError('Bad group icon')
    for index in range(n):
        pos=group_off+6+14*index
        w,h,_,_,_,_,_,ident=struct.unpack_from('<BBBBHHIH',data,pos)
        w=w or 256;h=h or 256
        leaf_off,ico_off,maxsize=leaf(directory(icons,ident))
        im=nox_icon_image(max(w,h)).resize((w,h)).convert('RGB')
        out=io.BytesIO();im.save(out,format='PNG',optimize=True);blob=out.getvalue()
        if len(blob)>maxsize:continue
        data[ico_off:ico_off+maxsize]=blob+b'\0'*(maxsize-len(blob))
        struct.pack_into('<I',data,leaf_off+4,len(blob))
        struct.pack_into('<BBHHI',data,pos+2,0,0,1,24,len(blob))
    # No executable code or imports changed. Clear the checksum for the modified resource image.
    struct.pack_into('<I',data,pe+24+64,0)
    return bytes(data)

# Exact unmodified distlib LICENSE.txt (from pip's vendored distlib).
# Compressed fallback for pip versions that omit the bundled license from package data.
_DISTLIB_LICENSE = (
    b"eNrdW1tz4siSfq9fUcFL23Fk2ga7ZzwnNjbUINuKYwMrQffpfRNQNjotJI4kzDC/fr/M0t1goGdnJnZ5wNYlr1WV+WVWYb"
    b"blg+2Oh843ObyT4wdLusO78VfTscR/7P0IMdqmiyiUGy+Rs1h5qZpLP5TpQknlxcFWXt3eXiZyupX3a38eyVcvlE6UJOul"
    b"9FLppv5skfrhi3jyQLL0Uj+ZLWRPhWmMN856X21DJkrJRZqufvn4cbPZtGcbvx0G57mUgcJ3HHjhPBHQwZPJejZTSRLFMn"
    b"rGJZ68rL0XJWdeEEA583OvLTNlYkj0w0RqGz4kYhX74cxfeYH01rgVG9IL8Hf9spB+ComzYD1XiVx64VbOIijpT9epH4HF"
    b"cxwtZUSqJG0h7JDsvjEyOfSqH64hfeEnchPF3yVclnkObiA7elG8imKPuMnnKBYD/heaOCqBJ+EVO/RTH3dfocFZb+DscE"
    b"0Y++1YJWkUtl+99jo5F/CSwzcM+cWPX/zQ9+QGWoJOwf5AeQnUStSriiEL3wmbA9dBKZFEz+nGi5U26cnbys7l5WVuFnzO"
    b"qmeGzCJwnYNTEK2WGEGZKm8pl9ErBKSR+KyGKxW2Z/BTGpGJSybWtzMej940YTIMEQQOZ2k0VXGmjUy8pRJbOMOoiC1ICk"
    b"my77/4Kazp0Xxkc87CaCP/O1opUXHzG/f9hhdIv3MtHaZeVSVJN/OGuIvW4VwP1dnIvXvDaMXvt6P45eMqef54zquDLFZz"
    b"zCgRRuHFKo6eMaXwihf6v2le+fpJVmrmP/s0YbdkT7TJ/XOBEaNXMBqpwnSepWvYOYqheJxuoTbZWJtKPi+JFZwQYW6/yK"
    b"Vaao8KNsy9w9CaQZCbmM0IEGEseWDcaB3PlDxrmAg5YEmPyEyescSwStJXzz5N2Sgkhz74mIWxNsrAWCWpIbF4ZBilWGSB"
    b"kWkgCg0W3qvCkySSUwWm96PHC4zNCmZNA/V3HpfUw794HGB0EVGWXuz/phJW5BX/R+ukMAhmSnwcfSnzT1/FPs0a+nzDzM"
    b"rvDzehyi9IspA7PrzmD3xKlf9Tnl2day0u27ftS1gQr+VVu1MnQNy4uqDggf8R/or7WxjGz9vdnPKGaKsMiIxob4kWAeIt"
    b"7ae6LM2CP7Sw8/tV2jBi0k77skFasqqSVlZ5TopX21f7Sa92Sd1SjOucZ6KvaqKhyt9ynlV6TGb5Vusa8TGkubMgtkF79b"
    b"ec32HaTkPlktcxcjv7aTuHaLsN2s7RtJ2GvZ3qMB2krevcOUHnTkPnTlXn7vu03Yafa7Sdi4zBHtqGvd2avYdo6/Z2a/Ye"
    b"ou02aE/R+bpB2y1prw/4qn3ToL0uaW/ep71u+LnmqwNyrxt+vq7SHpLb8PN11c8HabsN2oqfPx2ivW7Qdo+mvWn4qmbvId"
    b"qGr26qtD8doq376qbqq58P0XYbtJ2jaT817K3pfIi2Ye+nk2jr9n6q2nt7iLbboO2cQHvdoO2eQHvToC3X4NXle7TdRgY+"
    b"xVfdRh6s8jqkc7eRfqu8jqBtyL06RW5tfOu0h3zVaeh8HC2QfZQCkarkFyEA1xqoU84jlYQfUqBoj6pPlG4b9YGqHoBbXQ"
    b"sCYmdQGiWCilkbwqNgBBBcQdqBPwOCVomBFwP/u8rfMmSgUrmN1iVTxVw8gOY5ygKg1axMkxufilOo430nwSCK5WyBghfo"
    b"iQC6zBC6lOOFZtKwJ1eCOCgqcVcozflJSlXrcuqHRfVDwpgHV7kyLw21G/ykLCbZ8NwcDdR1YQz3wXlA4kB20pyhXpyT2h"
    b"Dl+FA7nksXZVuA6trIQCPYUn1Q19pgLaZq5q0TUjrJzUDJQNXObBHhmorGwNvIWUCvke8rAkWONw25iDZU/BqF7A8J0W1h"
    b"ArFLo2DOb5a32WDWj9lAxxYp6Yelii32VjHwQowxKt+JG9/j/gEGLvHnqFSiYI1qjvyzWUS67KEWQeFJLrY/JGLuxyj4aN"
    b"zBhgcMvBJV1mz54EGe+NyWY8t5cqU56MvecNC3x/Zw4Mq7oSPNXs9yXXtwL3ExHD9YzlfbteSEb42+jR+Gg3daPkd9hNB8"
    b"ih4SBE8GfZOUkI92zxpA4BfLcem6Iy5O+AhxBduokZLzMe8dy3qyBmMai6lKN1Qv7qjbZVm3i7MW1n7r3CiaGHY491/9Od"
    b"XTUSyH1br8rPWoJ5hqnUuPu0s0jUApeGJvfIzCmu+lpFexNCCENWhxt0ovRuKOZeXFW90DIS40h70kiWY+1//zaLamBgpL"
    b"x2B22tJdT/+Fwc8nUKriZcKqzyLonZY9G3JLthrMl1gp4mNwnKOmz3QrXmIvTIuXUGFjhYXq11kAA16VIeNo6wXp9uIZxA"
    b"ZNxGB+saF5mi+ylPpmqziar2dYil7oBdvf8CZiJgStVJxb9RGGIoStAm8rV+spyKnwX4HW4z4RCm9uZvFkTwxRhjs9KFXX"
    b"FkPpBVCWXAh/0iKqsMmCoiGgGwaSWi3F2uYlCyd82OEdFqafYRlnkWMWrbax/7JIDeG3VduQrV5+R57NzrPeEMF1/u7y9z"
    b"V/3/D3J/7+ib9/5u9bg1OP2D8p/875wSEhCbf94lc1b3ErJlaph1jMvdWGK8ReV+TOnlP7NR9wzKdum9pb3KJ9JQcUcyF7"
    b"n4JoY3yKKD/lEI8FxGMwyzpNKu+h0tCQMmDDbc1YRc96ODc87bLIxS2apgjv1fMDL0s+WcZABM6HkyewH3JHLhSFznpaS4"
    b"+Gk/lnXdp8hiTr2SLjL6exr56zTtE274HlCXPpzVmyNgRuum7zuvGTPL/mjq/qWehBD0LZMl1puy0BN/lJWwOMJ/MflisH"
    b"Q+lYI8dyEadMHYsRfREaHXMwti3XkNY/6THdFvbT6NG2+mDw+Rve4Y689U8Tdy1Dfp6MwW2M8Pdka1ZGXQ5Cvujbbu/RtD"
    b"kBfGtIrghmzk+W03vAhfnZfrTpliPv7PEAughOF2AwMp2x3Zs8mo4cTZzREFEXT8YP5ph3CiZ0fZflDvnVfnwkDYU9uHOQ"
    b"UyxmMX6wnT4zgj72/cPYhY9vtI/dB1OTyM8W7DI/P1pyPMwDPMsiFpyrSJjjluIKHe1Bz+6TjcBQ7sjq2fQPniH7udZ/Tf"
    b"AEd2TffDLvLXb+4xDeNl1hwj/u5HHMvhj27btvUNqQcOHYseFtvtqbKg2Rye9bjv0FDv5ikU8ca3iHMf1iDaR9J83+F9D1"
    b"850VONC1M29n78IZn/K89iZEbfyAtyQi2iHJ+sJIAUgjKcLjiuYeJilu+V4gprHyMOcRxSiv7EoVkPVTWw6wxmha80bKTr"
    b"HJAqKQUbFUcYN767pHTStLcC+a2C38Fe+1vKhwRiEeaz/E4sVtg+LBvyIfvCjSrGNV5Gcadsp9RVyS+4wn0M0wkFMXpZil"
    b"nyQZDuLc4N6JNMbyxbIGyIJIvpKht9RhQBZPZZLnMBXOozjhXIIIswTmFzqppcyBgi804ayaq2jk0Q3uAlglO7dw5c9t+X"
    b"nLGQPeNCAwISRJnqU9qAZA0DHEKHiKMnDBz1PKBRStj03yonATgz5rOLIG7d7waQc2omWSLdBO+1KchLg045yc/3eHE6dn"
    b"7ZCTo7qrI4FapWN81tIXhMuAgzXIEtHzM2VlAt2fLqXrId9EL540MaPWGBMXk8KTvQD3Ddkz5e3N5c1VgevED+G65rCJOq"
    b"57D8zJOpgTNTAHkTSyee5vnZ+O7mr7ZW+ngZG/kOXFnXDvosR74jS8J3fjPXE63pMNvCfqeK/qpt+F+t7sMRYRhmvWElbR"
    b"ZMklGkeIfAddZfJK5FC35gT8kC28PwNCNEX9ZSiievTgFCwBvJbZ8GNwAleiUq7+DlAhMIpVUMFwwSixBb1XRRc1k41MPf"
    b"G78cTNn4gn9mOXAkS8RFg5oV4vHChD8MIiyo6M4C1ACtr7TpM8BVIDJ9v8d1PSDRc9L/ARc0If4Z7jGPd0oMwzQk5KqJ6o"
    b"OBzwWQasgB9BOqJEOvKHkI6oJzg2+VSwI96CnYzbPryTNACPeAfwyGMBj6gCHilNGn/yvVrpcxQ0Pq1akG3JIHqJkkqs81"
    b"Lx5oQEniSU+D/yy+1Fugww7bY0DmsqM71qj5Dic+mORDuIa9G8EzuFhi9Kg9vjERmfLCni/h+Cy3hn+11EptuJ//sdsMap"
    b"IpmfKhK7ThVVQJesgK6fb2/kSJ8qkl8XPuZNP2boUBwsMqmzcXsFdEOWHtdVE8ejrzxx655wBYWJY1HYH9BSI0vFeyDriJ"
    b"6aOAVj7e2piaMx1u6emp57R2AsuQ9j6f642N1ay5rnu3prcldvTfApFj4lsW/27jwTV+2eiYPdMz2X9hst3kV5tJODCUPp"
    b"kkCuT9s5as3ZSVu7A5cXs4MiXLKeJqmfYmB48j1HQRBtOBqpX+GFaOmnaRacxL/XtCF1/ots1XT3s5ZVGWKTPTNaVGY0VK"
    b"2rWI5WnpTK4UOdxacr9d5PTXoWpoNo5hVBmJY7eUWlldBamCbWof9vKthW5NkkJQGYTGFKe1qxPPse0jk33sFZQOlAwWKK"
    b"Pe1O5+PV5VU3U690KeuQHRCT0TQbYj6U5dFU/XXLSY1Ou9W1Ezu0kxPn8Zf8gNtiHrS1Dm28/rGqResP7p9q7/5/6aJqcz"
    b"Q25yT4ppmarcMTSiLm82cURHVBf3VTVTvqtNYqW/C7eqta6l/cYdW2/5/ts55SF3FMUnM6jC386hnfVXbGt1oSTZD81FxX"
    b"RomRLVlaW9m5AMAL5BGdPiuMywRMzDiuGHnOQPZh3bDcxaTttgsaElvUJt5qRWnvbZHWi5bLKNwoOjVPkSE/cl6t1PJ7SE"
    b"GVok02ijaBmo3MAHIP52W0jtVLxJie99dxRacGoHsT+ug4K6JGvtdRuAy73AxLKGhz8MmHNisoPPpBgHqlc8SYCCWWqh1x"
    b"GEzkvQrZRyNGZMVQn92PHs850Ir9LipP5ev5oCfDnloCERGKeDpAJ8maz2n7nMy0RlGcO4braCpjR7AN+HS1SOS1IW90Gv"
    b"lpP7J9Wy6LEzcGmuWyOG1jgIPWjmJZ/MDOAPOqlcrih7YGqpWyOH1rALOCc162Dlt0AGM0btH5dyqq9O8xfMxzBlPMa1rW"
    b"r+KYHYUsRlZqkEr9Kk6uX2W1fs1PSGm1qZ79eqCc1Qfcxw/OcHL/QEfUTzrhkVe59S13OhgvL7Lf1RQ/HJI7fzhkLoEv47"
    b"m3NMS4/huh7BBWrDfZ46xMgJGj5uQxeAAMfepqq9dNGQMaJz2ykrPR7X/Ocdwa8SbRb+Vntp4Vd6CrFSSGvmhjl81rb4qQ"
    b"UInZWSGFGEy/V9CNM3rsqyQru70UA87Hj8DiLSG/A9GV5dLkKZL1ChGSHVwzyShEsG68jDB1dg+HyIcDbqApQys1b+2Q3n"
    b"OEulSHL1pqHD19pDhKdADz2VGt8mwdHS94rvVrCm/mP5lBYohROimq23ys1dJGDLELtPXA/dYnE2gAX8BzDxLzeOxMnmQF"
    b"3QEwlSgSoGv8AABzbwJkjYcCaMutdGsBih4nfeJKZBnKrJLvAIMEJjM0SAwIXxKCGWdg7YCiBY4rkGQBxuxB33as3vhdVM"
    b"YgSl+Kr0Cb7hDCnQyikdQ7h3YQCbtx8xpG9s2xSaQjZwi9ofTXB4sBI5Q3B8LsaQh8R0LHDi4NObDuH+17a9CzCmQH7wHx"
    b"DifwcE9jbNOx9UG0yViAesgMwWNgaY7s+gIMQ77lwOYnk7kSxqsMRVv8D3NQCvo="
)

def distlib_license(resource):
    """Locate the original license in package files or pip wheel metadata."""
    from importlib import metadata
    import base64,zlib
    try:
        return (resource/'LICENSE.txt').read_bytes()
    except OSError:
        pass
    try:
        distribution=metadata.distribution('pip')
        for path in distribution.files or ():
            if path.name.lower() in ('license.txt','license') and 'distlib' in path.parts:
                try:return Path(distribution.locate_file(path)).read_bytes()
                except OSError:continue
    except (metadata.PackageNotFoundError,OSError):
        pass
    return zlib.decompress(base64.b64decode(_DISTLIB_LICENSE))

def make_launcher_bytes():
    """Use pip's redistribution-licensed GUI launcher and documented relative shebang."""
    import struct,zipfile
    import pip._vendor.distlib as distlib
    resource=Path(distlib.__file__).parent
    stub=(resource/'w64.exe').read_bytes()
    try:stub=launcher_icon(stub)
    except (ValueError,StopIteration,IndexError,OverflowError,struct.error):pass
    entry=r"""import os, sys, runpy
from pathlib import Path
base = Path(sys.argv[0]).resolve().parent
os.chdir(base)
sys.path.insert(0, str(base))
runpy.run_path(str(base / 'nox.py'), run_name='__main__')
"""
    script=io.BytesIO()
    with zipfile.ZipFile(script,'w',compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('__main__.py',entry)
        z.writestr('LICENSE-distlib.txt',distlib_license(resource))
    return stub+br'#!<launcher_dir>\.venv\Scripts\pythonw.exe'+b'\n'+script.getvalue()

def build_windows_launcher(base):
    if os.name!='nt':raise RuntimeError('Создание EXE доступно на Windows.')
    if not (base/'.venv'/'Scripts'/'pythonw.exe').is_file():raise RuntimeError('Сначала запусти install.cmd.')
    target=base/'Nox.exe';temporary=base/'Nox.exe.nox-tmp'
    try:
        temporary.write_bytes(make_launcher_bytes());os.replace(temporary,target)
    finally:temporary.unlink(missing_ok=True)
    return target

class Speaker:
    def __init__(self, events,voice_id=voices.DEFAULT_VOICE):
        self.events=events;self.jobs=queue.Queue();self.busy=threading.Event();self.closed=False;self.voice_id=voice_id
        threading.Thread(target=self.worker,daemon=True,name='speech').start()
    def say(self,text,voice_id=None):
        if self.closed:return
        self.busy.set();self.jobs.put((text,voice_id or self.voice_id))
    def select(self,voice_id):
        if voice_id not in voices.VOICES:raise ValueError('Неизвестный голос')
        self.voice_id=voice_id
    def worker(self):
        voice=None;loaded_id=None
        while True:
            job=self.jobs.get()
            if job is None:return
            text,voice_id=job
            try:
                if loaded_id!=voice_id or voice is None:
                    voice=None;loaded_id=None
                    if not voices.installed(voice_id):raise RuntimeError('Голос не установлен. Выбери и загрузи его в настройках.')
                    from piper_tts import PiperVoice
                    voice=PiperVoice.load(str(voices.model_path(voice_id)))
                    loaded_id=voice_id
                    self.events.put(('voice_ready',voices.VOICES[voice_id][0]+' · Piper'))
                import winsound
                audio=io.BytesIO()
                with wave.open(audio,'wb') as wav:voice.synthesize_wav(text,wav)
                winsound.PlaySound(audio.getvalue(),winsound.SND_MEMORY)
            except Exception as e:
                self.events.put(('voice_error',f'{e}'))
            finally:
                if self.jobs.empty():self.busy.clear();self.events.put(('spoken',None))
    def close(self):self.closed=True;self.jobs.put(None)

class Listener:
    def __init__(self,events,speaker,profile=None):
        self.events=events;self.speaker=speaker;self.stop_event=threading.Event();self.thread=None;self.generation=0;self.model=None;self.level=0.;self.profile=profile;self.calibrating=False;self.calib_id=0;self.command_until=0.;self.refiner=None
    def arm_command(self,seconds=12):self.command_until=time.monotonic()+seconds
    def disarm_command(self):self.command_until=0.
    def request_calibration(self):self.calib_id+=1;self.calibrating=True;self.disarm_command()
    def start(self):
        if self.thread and self.thread.is_alive():return False
        self.generation+=1;gen=self.generation;self.stop_event=threading.Event()
        self.thread=threading.Thread(target=self.worker,args=(gen,self.stop_event),daemon=True,name='microphone');self.thread.start();return True
    def stop(self):self.stop_event.set();self.level=0.;self.calibrating=False;self.disarm_command()
    def worker(self,gen,stop):
        def emit(k,v):self.events.put((k,(gen,v)))
        q=queue.Queue(maxsize=24)
        try:
            import numpy as np
            import sounddevice as sd
            from vosk import Model,KaldiRecognizer,SetLogLevel
            if not MODEL.is_dir():raise RuntimeError('Нет русской модели. Запусти install.cmd.')
            SetLogLevel(-1);emit('mic_status','Загрузка речевой модели…')
            if self.model is None:self.model=Model(str(MODEL))
            if stop.is_set():return
            device=sd.query_devices(None,'input');rate=int(device['default_samplerate'])
            try:sd.check_input_settings(channels=1,dtype='int16',samplerate=16000);rate=16000
            except Exception:pass
            def recognizer():
                rec=KaldiRecognizer(self.model,rate)
                rec.SetMaxAlternatives(3)
                return rec
            rec=recognizer();seg=Segmenter(rate);samples=[];calibration_id=-1
            captured=bytearray();grammar_rec=None;refining=threading.Event()
            def callback(indata,frames,timing,status):
                if stop.is_set() or self.speaker.busy.is_set() or refining.is_set():return
                try:q.put_nowait(bytes(indata))
                except queue.Full:pass
            with sd.RawInputStream(samplerate=rate,blocksize=max(800,int(rate*.075)),dtype='int16',channels=1,callback=callback):
                emit('mic_ready',device['name']);was_busy=False
                while not stop.is_set():
                    if self.speaker.busy.is_set():
                        was_busy=True;self.level=0.;seg.reset();captured.clear()
                        while not q.empty():
                            try:q.get_nowait()
                            except queue.Empty:break
                        stop.wait(.07);continue
                    if was_busy:rec=recognizer();captured.clear();was_busy=False
                    if self.calibrating and calibration_id!=self.calib_id:
                        calibration_id=self.calib_id;samples=[];seg.reset();rec.Reset();captured.clear();emit('calibration_step',0)
                        while not q.empty():
                            try:q.get_nowait()
                            except queue.Empty:break
                    try:data=q.get(timeout=.15)
                    except queue.Empty:self.level*=.8;continue
                    pcm=np.frombuffer(data,dtype=np.int16);sample=pcm[::max(1,len(pcm)//128)].astype(np.float32)/32768
                    rms=float(np.sqrt(np.mean(sample*sample))) if len(sample) else 0.
                    self.level=min(1.,rms*9)
                    # Enrolment and keyword matching use only short utterances, with a pause after the name.
                    if self.calibrating or (self.profile and time.monotonic()>=self.command_until):
                        segment=seg.feed(pcm,rms)
                        if segment is not None:
                            feat=features(segment,rate)
                            if self.calibrating:
                                if feat is None:emit('calibration_retry','Произнеси «Нокс» чётко, отдельно от других слов.');continue
                                samples.append(feat);emit('calibration_step',len(samples))
                                if len(samples)==3:
                                    profile=calibrate(samples);self.calibrating=False;seg.reset();rec.Reset()
                                    if profile:self.profile=profile;emit('calibration_done',profile)
                                    else:emit('calibration_failed','Произнесения слишком различаются. Попробуй ещё раз в тихом месте.')
                                continue
                            if matches(self.profile,feat):
                                self.arm_command();seg.reset();rec.Reset();captured.clear();emit('acoustic_wake',None);continue
                    else:seg.reset()
                    if self.calibrating:continue
                    captured.extend(data)
                    # Only a transient, bounded speech segment; never written to disk.
                    if len(captured)>rate*2*12:del captured[:len(captured)-rate*2*12]
                    if rec.AcceptWaveform(data):
                        alternatives=speech_alternatives(json.loads(rec.Result()))
                        audio=bytes(captured);captured.clear()
                        if stop.is_set():continue
                        text=alternatives[0] if alternatives else '';guess=''
                        wake,rest=strip_wake(text)
                        active=wake or time.monotonic()<self.command_until
                        original=text
                        refiner=self.refiner
                        if active and refiner is not None and (not text or route(text).action in ('unknown','unknown_app')) and (not wake or rest):
                            refining.set()
                            try:
                                refined=refiner.transcribe(audio,rate)
                                if refined:
                                    text,changed=refined_speech(text,refined)
                                    if changed:
                                        # A new command inferred from questionable input needs one explicit confirmation.
                                        candidate=route(text)
                                        if candidate.action in BRAIN_ALLOWED and not command_evidence(original,candidate):
                                            guess='__whisper_confirm__'
                            except Exception as e:
                                self.refiner=None;emit('mic_refiner_error',str(e))
                            finally:
                                while not q.empty():
                                    try:q.get_nowait()
                                    except queue.Empty:break
                                rec.Reset();refining.clear()
                        if not text or stop.is_set():continue
                        if active and text==original:text=greeting_alternative(text,alternatives[1:])
                        if not guess and (wake or time.monotonic()<self.command_until) and route(text).action=='unknown_app':
                            # The same small acoustic model, re-decoded only after an uncertain command.
                            # [unk] prevents an unrestricted utterance from being a mandatory app name.
                            try:
                                if grammar_rec is None:
                                    grammar_rec=KaldiRecognizer(self.model,rate,json.dumps(grammar_phrases(),ensure_ascii=False))
                                else:grammar_rec.Reset()
                                ready=grammar_rec.AcceptWaveform(audio)
                                raw=grammar_rec.Result() if ready else grammar_rec.FinalResult()
                                guess=json.loads(raw).get('text','').strip()
                            except Exception:
                                grammar_rec=None
                        emit('heard',(text,alternatives[1:],guess))
        except Exception as e:
            if not stop.is_set():emit('mic_error',str(e))
        finally:emit('mic_stopped',None)

def enable_native_dpi():
    """Set Windows DPI awareness before creating any Tk/Win32 windows."""
    if os.name!='nt':return
    try:
        # System DPI aware: sharp on the laptop's primary screen, stable with Tk 8.6.
        user=ctypes.WinDLL('user32',use_last_error=True)
        fn=user.SetProcessDpiAwarenessContext
        fn.argtypes=[ctypes.c_void_p];fn.restype=ctypes.c_int
        if fn(ctypes.c_void_p(-2)):return
    except (AttributeError,OSError):pass
    try:
        fn=ctypes.WinDLL('shcore').SetProcessDpiAwareness
        fn.argtypes=[ctypes.c_int];fn.restype=ctypes.c_long
        if fn(1)==0:return
    except (AttributeError,OSError):pass
    try:ctypes.WinDLL('user32').SetProcessDPIAware()
    except (AttributeError,OSError):pass

def layout_metrics(width,height,dpi,preference='auto'):
    """Fit the scaled design inside the usable screen area, including window chrome."""
    requested=dpi/96 if preference=='auto' else preference/100
    available_w=max(1,width-24);available_h=max(1,height-52)
    factor=max(.65,min(2.0,requested,available_w/860,available_h/575))
    minimum=(min(available_w,round(860*factor)),min(available_h,round(575*factor)))
    initial=(min(available_w,round(1120*factor)),min(available_h,round(710*factor)))
    return factor,initial,minimum

def screen_metrics(root):
    width,height=root.winfo_screenwidth(),root.winfo_screenheight()
    dpi=float(root.winfo_fpixels('1i'))
    if os.name=='nt':
        try:
            from ctypes import wintypes
            user=ctypes.WinDLL('user32',use_last_error=True)
            rect=wintypes.RECT()
            fn=user.SystemParametersInfoW
            fn.argtypes=[wintypes.UINT,wintypes.UINT,ctypes.c_void_p,wintypes.UINT];fn.restype=wintypes.BOOL
            if fn(0x0030,0,ctypes.byref(rect),0):
                width,height=rect.right-rect.left,rect.bottom-rect.top
        except (AttributeError,OSError):pass
        try:
            fn=user.GetDpiForWindow
            fn.argtypes=[wintypes.HWND];fn.restype=wintypes.UINT
            dpi=fn(root.winfo_id()) or dpi
        except (AttributeError,OSError,UnboundLocalError):pass
    return width,height,max(72,min(240,dpi))

def update_text(widget,text,**options):
    """Only invalidate the label's geometry when a value actually changed."""
    changes={k:v for k,v in {'text':text,**options}.items() if str(widget.cget(k))!=str(v)}
    if changes:widget.configure(**changes)

class OllamaCall:
    """One bounded local request, with no proxy, redirects, API keys or cloud endpoint."""
    HOST='127.0.0.1';PORT=11434
    def __init__(self):
        self.cancelled=threading.Event();self.connection=None
    def cancel(self):
        import socket
        self.cancelled.set()
        try:
            sock=self.connection.sock if self.connection else None
            if sock:sock.shutdown(socket.SHUT_RDWR)
        except OSError:pass
    def request(self,path,payload=None,stream=False,timeout=8):
        import http.client
        if path not in ('/api/tags','/api/pull','/api/chat'):raise ValueError('Invalid local API path')
        if self.cancelled.is_set():raise InterruptedError('Отменено')
        conn=http.client.HTTPConnection(self.HOST,self.PORT,timeout=timeout);self.connection=conn
        try:
            body=None if payload is None else json.dumps(payload,ensure_ascii=False).encode('utf-8')
            conn.request('GET' if body is None else 'POST',path,body=body,
                         headers={'Content-Type':'application/json','Accept':'application/json'})
            response=conn.getresponse()
            if response.status!=200:
                data=response.read(32768)
                try:message=json.loads(data).get('error','')
                except (ValueError,AttributeError):message=''
                raise RuntimeError(f'Ollama: HTTP {response.status}'+(' — '+str(message)[:250] if message else ''))
            if stream:
                while not self.cancelled.is_set():
                    line=response.readline(65537)
                    if not line:break
                    if len(line)>65536:raise ValueError('Слишком длинный ответ Ollama')
                    event=json.loads(line)
                    if not isinstance(event,dict):raise ValueError('Некорректный ответ Ollama')
                    if event.get('error'):raise RuntimeError(str(event['error'])[:250])
                    yield event
                if self.cancelled.is_set():raise InterruptedError('Отменено')
            else:
                data=response.read(262145)
                if len(data)>262144:raise ValueError('Слишком большой ответ Ollama')
                obj=json.loads(data)
                if not isinstance(obj,dict):raise ValueError('Некорректный ответ Ollama')
                yield obj
        except (ConnectionRefusedError,ConnectionResetError,TimeoutError,OSError) as exc:
            if self.cancelled.is_set():raise InterruptedError('Отменено') from exc
            raise RuntimeError('Ollama не отвечает. Убедись, что она установлена и запущена.') from exc
        finally:
            conn.close();self.connection=None

    def models(self):
        obj=next(self.request('/api/tags'))
        return frozenset(x.get('name') or x.get('model') for x in obj.get('models',[]) if isinstance(x,dict))

    def pull(self,model,progress):
        if model not in BRAIN_MODELS:raise ValueError('Неизвестная модель')
        parts={};last=0;success=False
        for event in self.request('/api/pull',{'model':model,'stream':True},stream=True,timeout=180):
            digest=event.get('digest');total=event.get('total');completed=event.get('completed')
            if isinstance(digest,str) and type(total)==int and type(completed)==int and 0<=completed<=total:
                parts[digest]=(completed,total)
            status=str(event.get('status',''))[:150]
            now=time.monotonic()
            if now-last>=.25 or status=='success':
                last=now;progress(sum(x[0] for x in parts.values()),sum(x[1] for x in parts.values()),status)
            if status=='success':success=True;break
        if not success:raise RuntimeError('Загрузка прервалась. Можно повторить.')

    def chat(self,model,text,history,aliases,last_reply):
        if model not in BRAIN_MODELS:raise ValueError('Неизвестная модель')
        payload={'model':model,'messages':brain_messages(text,history,aliases,last_reply),
                 'stream':True,'format':BRAIN_SCHEMA,'keep_alive':'45s',
                 'options':{'num_ctx':3072,'num_predict':300,'num_thread':3,'num_gpu':0,'temperature':.2}}
        if model=='qwen3:1.7b':payload['think']=False
        pieces=[];length=0;done=False
        for event in self.request('/api/chat',payload,stream=True,timeout=180):
            msg=event.get('message',{})
            if not isinstance(msg,dict):raise ValueError('Некорректное сообщение Ollama')
            content=msg.get('content','')
            if not isinstance(content,str):raise ValueError('Некорректное сообщение Ollama')
            length+=len(content)
            if length>6000:raise ValueError('Ответ слишком длинный')
            pieces.append(content)
            if event.get('done'):
                done=True;break
        if not done:raise RuntimeError('Модель не завершила ответ')
        return brain_result(''.join(pieces),aliases,user_text=text)

class NoxApp:
    def __init__(self,root):
        self.root=root; self.cfg=load_config(); self.events=queue.Queue(); self.gate=WakeGate(); self.speaker=Speaker(self.events,self.cfg['voice_id']); self.listener=Listener(self.events,self.speaker,self.cfg.get('wake_profile'))
        self.mic_on=False; self.mic_ready=False; self.waiting=False; self.timers={}; self.timer_serial=0; self.tray=None; self.tray_ready=False; self.closing=False; self.searching=False; self.conversation=Conversation(); self.updating=False; self.followup=False; self.voice_downloading=False; self.voice_refresh=None; self.last_reply=''; self.last_app=None; self.pending_correction=None; self.update_offer_data=None; self.current_page='home'; self.next_stats=0; self.log_entries=0; self.launcher_building=False
        self.brain_call=None;self.brain_check_call=None;self.brain_pull_call=None;self.brain_reachable=False;self.brain_models=set();self.brain_history=[]
        self.dialogue=VoiceDialogue();self.reply_seq=0;self.whisper_setup=False;self.whisper_status='Ожидает запуска микрофона.'
        width,height,dpi=screen_metrics(root)
        self.ui_scale,initial,minimum=layout_metrics(width,height,dpi,self.cfg.get('interface_scale','auto'))
        root.tk.call('tk','scaling',self.ui_scale*96/72)
        root.title('Nox');root.geometry(f'{initial[0]}x{initial[1]}');root.minsize(*minimum);root.configure(bg=BG);root.protocol('WM_DELETE_WINDOW',self.hide)
        set_nox_window_icon(root)
        self.frame_due=None;self.anim_visible=False
        self.anim_origin=time.monotonic(); self._ui(); self.setup_tray(); self.root.after(70,self.poll); self.root.after(500,self.tick); self.root.after(100,self.animate_orb)
        if self.cfg['mic']:self.root.after(350,self.enable_mic)
        if '--minimized' in sys.argv:self.root.after(1200,self.hide)
        self.log('Нокс','На связи. Введи команду или включи микрофон.')
    def px(self,value):
        if isinstance(value,(tuple,list)):return tuple(self.px(v) for v in value)
        return max(1,round(value*self.ui_scale)) if value else 0

    def button(self,parent,text,command,primary=False,compact=False):
        bg=GOLD if primary else PANEL2
        fg=BG if primary else FG
        hover='#e8cc94' if primary else '#353a36'
        b=tk.Button(parent,text=text,command=command,bg=bg,fg=fg,activebackground=hover,
                    activeforeground=fg,disabledforeground=MUTED,relief='flat',bd=0,highlightthickness=0,
                    padx=self.px(12 if compact else 16),pady=self.px(7 if compact else 10),
                    font=(FONT,10,'bold' if primary else 'normal'),cursor='hand2')
        b.bind('<Enter>',lambda _:(b.configure(bg=hover) if str(b['state'])!='disabled' else None))
        b.bind('<Leave>',lambda _:b.configure(bg=bg))
        return b

    def label(self,parent,text='',size=10,color=FG,bg=None,bold=False,**kw):
        return tk.Label(parent,text=text,font=(FONT,size,'bold' if bold else 'normal'),
                        bg=bg or parent.cget('bg'),fg=color,anchor='w',**kw)

    def card(self,parent,**kw):
        return tk.Frame(parent,bg=PANEL,highlightthickness=1,highlightbackground=BORDER,**kw)

    def field(self,parent,variable=None,**kw):
        return tk.Entry(parent,textvariable=variable,bg='#101512',fg=FG,insertbackground=GOLD,
                        highlightthickness=1,highlightbackground=BORDER,highlightcolor=GOLD,
                        relief='flat',font=(FONT,11),**kw)

    def check(self,parent,text,variable,command):
        return tk.Checkbutton(parent,text=text,variable=variable,command=command,
                              bg=parent.cget('bg'),fg=FG,activebackground=parent.cget('bg'),
                              activeforeground=FG,selectcolor=BG,font=(FONT,10),
                              highlightthickness=0,bd=0,anchor='w',cursor='hand2')

    def listbox(self,parent,**kw):
        return tk.Listbox(parent,bg='#111613',fg=FG,selectbackground='#484533',
                          selectforeground='#fff1bd',relief='flat',bd=0,highlightthickness=1,
                          highlightbackground=BORDER,highlightcolor=GOLD,font=kw.pop('font',(FONT,11)),
                          activestyle='none',exportselection=False,**kw)

    def _ui(self):
        self.root.grid_columnconfigure(1,weight=1);self.root.grid_rowconfigure(0,weight=1)
        self.root.option_add('*tearOff',False)
        style=ttk.Style(self.root)
        try:style.theme_use('clam')
        except tk.TclError:pass
        style.configure('TScrollbar',background='#373d35',troughcolor=BG,bordercolor=BG,
                        arrowcolor=MUTED,lightcolor='#373d35',darkcolor='#373d35')
        style.map('TScrollbar',background=[('disabled',PANEL2),('pressed','#68654e'),('active','#505748'),('!disabled','#373d35')],
                  arrowcolor=[('disabled','#697166'),('!disabled',MUTED)],troughcolor=[('disabled',BG),('!disabled',BG)])
        style.configure('TCombobox',fieldbackground=PANEL2,background=PANEL2,foreground=FG,
                        arrowcolor=GOLD,selectbackground='#4d4934',selectforeground=FG,padding=self.px(6),bordercolor=BORDER,lightcolor=BORDER,darkcolor=BORDER)
        style.map('TCombobox',fieldbackground=[('readonly',PANEL2)],foreground=[('readonly',FG)],
                  selectbackground=[('readonly',PANEL2)],selectforeground=[('readonly',FG)])
        style.configure('Nox.Horizontal.TProgressbar',troughcolor=BG,background=GOLD,bordercolor=BORDER,
                        lightcolor=GOLD,darkcolor=GOLD)
        self.voice_var=tk.BooleanVar(value=bool(self.cfg['voice']))
        self.pages={};self.nav={};self.settings_tabs={};self.settings_buttons={}
        rail=tk.Frame(self.root,bg=RAIL,width=self.px(174));rail.grid(row=0,column=0,sticky='nsew');rail.pack_propagate(False)
        brand=tk.Frame(rail,bg=RAIL);brand.pack(fill='x',padx=self.px(18),pady=self.px((24,26)))
        mark=tk.Canvas(brand,width=self.px(32),height=self.px(32),background=RAIL,highlightthickness=0)
        mark.pack(side='left',padx=self.px((0,8)))
        mark.create_oval(self.px(5),self.px(5),self.px(27),self.px(27),outline=GOLD,width=2)
        mark.create_arc(self.px(2),self.px(2),self.px(30),self.px(30),start=30,extent=99,style='arc',outline=GOLD,width=2)
        mark.create_oval(self.px(21),self.px(3),self.px(26),self.px(8),fill=GOLD,outline=GOLD)
        self.label(brand,'N O X',20,GOLD,RAIL,True).pack(side='left')
        navigation=(('home','⌂  Диалог'),('commands','≡  Команды'),('files','▤  Файлы'),
                    ('settings','⚙  Настройки'),('updates','↻  Обновления'))
        for key,title in navigation:
            slot=tk.Frame(rail,bg=RAIL);slot.pack(fill='x',padx=self.px(11),pady=self.px(3))
            stripe=tk.Frame(slot,bg=RAIL,width=self.px(3));stripe.pack(side='left',fill='y')
            b=tk.Button(slot,text=title,command=lambda k=key:self.page(k),relief='flat',bd=0,
                        bg=RAIL,fg=MUTED,activebackground=PANEL2,activeforeground=FG,
                        padx=self.px(11),pady=self.px(12),anchor='w',font=(FONT,11),cursor='hand2',highlightthickness=0)
            b.pack(side='left',fill='x',expand=True);self.nav[key]=(b,stripe)
        rail_bottom=tk.Frame(rail,bg=RAIL);rail_bottom.pack(side='bottom',fill='x',padx=self.px(13),pady=self.px(14))
        self.label(rail_bottom,'●  Локально',10,GREEN,RAIL,True).pack(anchor='w',padx=self.px(3),pady=self.px((0,6)))
        self.rail_voice=self.label(rail_bottom,'',9,MUTED,RAIL,wraplength=self.px(143),justify='left')
        self.rail_voice.pack(anchor='w',padx=self.px(3))
        self.label(rail_bottom,'v'+updater.current_version(BASE),9,MUTED,RAIL).pack(anchor='w',padx=self.px(3),pady=self.px((2,13)))
        tk.Frame(rail_bottom,bg=BORDER,height=self.px(1)).pack(fill='x',pady=self.px((0,9)))
        self.button(rail_bottom,'Свернуть',self.hide,compact=True).pack(fill='x',pady=self.px((0,5)))
        self.button(rail_bottom,'Выход',self.quit,compact=True).pack(fill='x')
        main=tk.Frame(self.root,bg=BG);main.grid(row=0,column=1,sticky='nsew')
        main.grid_columnconfigure(0,weight=1);main.grid_rowconfigure(1,weight=1)
        header=tk.Frame(main,bg=BG);header.grid(row=0,column=0,sticky='ew',padx=self.px(22),pady=self.px((17,12)))
        self.page_title=self.label(header,'Диалог',24,FG,bold=True);self.page_title.pack(side='left')
        self.header_status=self.label(header,'● Микрофон выключен',10,MUTED,bold=True)
        self.header_status.pack(side='right')
        self.shell=tk.Frame(main,bg=BG);self.shell.grid(row=1,column=0,sticky='nsew',padx=self.px(22),pady=self.px((0,13)))
        self.shell.grid_columnconfigure(0,weight=1);self.shell.grid_rowconfigure(0,weight=1)
        for key,_ in navigation:
            page=tk.Frame(self.shell,bg=BG);page.grid(row=0,column=0,sticky='nsew');page.grid_remove();self.pages[key]=page
        self.build_home(self.pages['home'])
        self.build_commands(self.pages['commands'])
        self.build_files(self.pages['files'])
        self.build_settings(self.pages['settings'])
        self.build_updates(self.pages['updates'])
        footer=tk.Frame(main,bg=BG);footer.grid(row=2,column=0,sticky='ew',padx=self.px(22),pady=self.px((0,12)))
        self.sys_footer=self.label(footer,'Распознавание и голос работают на устройстве',9,MUTED)
        self.sys_footer.pack(side='left')
        self.footer_task=self.label(footer,'',9,MUTED);self.footer_task.pack(side='right')
        self.page('home')
        self.root.bind('<Control-l>',lambda _:self.focus_input())
        self.root.bind('<Escape>',lambda _:self.cancel_clarification())
        self.refresh_voice()

    def page(self,key):
        if key not in self.pages:return
        for name,pg in self.pages.items():
            if name==key:pg.grid()
            else:pg.grid_remove()
        self.current_page=key
        titles={'home':'Диалог','commands':'Команды','files':'Поиск файлов','settings':'Настройки','updates':'Обновления'}
        self.page_title.configure(text=titles[key])
        for name,(b,stripe) in self.nav.items():
            active=name==key
            b.configure(bg='#2b3026' if active else RAIL,fg=GOLD if active else MUTED)
            stripe.configure(bg=GOLD if active else RAIL)
        if key=='home':self.entry.focus_set()
        elif key=='settings':self.refresh_voice();self.refresh_programs();self.refresh_corrections()

    def focus_input(self):
        self.page('home');self.entry.focus_set();return 'break'

    def quick_command(self,phrase):
        self.page('home');self.handle(phrase)

    def build_home(self,home):
        home.grid_columnconfigure(0,weight=4,minsize=self.px(238));home.grid_columnconfigure(1,weight=6,minsize=self.px(340))
        home.grid_rowconfigure(0,weight=1)
        left=self.card(home);left.grid(row=0,column=0,sticky='nsew',padx=self.px((0,12)))
        left.grid_columnconfigure(0,weight=1);left.grid_rowconfigure(1,weight=1,minsize=self.px(155))
        self.label(left,'Голосовое управление',12,FG,bold=True).grid(row=0,column=0,sticky='w',padx=self.px(15),pady=self.px((15,4)))
        self.canvas=tk.Canvas(left,width=self.px(232),height=self.px(210),bg='#101216',highlightthickness=0)
        self.canvas.grid(row=1,column=0,sticky='nsew',padx=self.px(12),pady=self.px(6));self.orb=DigitalOrb(self.canvas)
        self.status=tk.Label(left,text='Микрофон выключен',fg=FG,bg=PANEL,font=(FONT,15,'bold'),
                             wraplength=self.px(250),justify='center')
        self.status.grid(row=2,column=0,padx=self.px(10),pady=self.px((7,4)))
        self.sub=tk.Label(left,text='Включи микрофон, чтобы говорить с Ноксом',fg=MUTED,bg=PANEL,
                          font=(FONT,10),wraplength=self.px(250),justify='center')
        self.sub.grid(row=3,column=0,padx=self.px(12),pady=self.px((0,11)))
        controls=tk.Frame(left,bg=PANEL);controls.grid(row=4,column=0,sticky='ew',padx=self.px(12),pady=self.px((0,5)))
        controls.grid_columnconfigure(0,weight=1);controls.grid_columnconfigure(1,weight=1)
        self.mic_button=self.button(controls,'Микрофон: выкл',self.toggle_mic,compact=True)
        self.mic_button.grid(row=0,column=0,sticky='ew',padx=self.px((0,5)))
        self.arm_button=self.button(controls,'Слушать',self.arm,True,compact=True)
        self.arm_button.grid(row=0,column=1,sticky='ew',padx=self.px((5,0)))
        self.check(left,'Озвучивать ответы',self.voice_var,self.change_voice).grid(row=5,column=0,sticky='w',padx=self.px(13),pady=self.px((2,8)))
        tcard=tk.Frame(left,bg='#1c211c');tcard.grid(row=6,column=0,sticky='ew',padx=self.px(12),pady=self.px((0,12)))
        self.label(tcard,'Таймеры',10,GOLD,bold=True).pack(anchor='w',padx=self.px(10),pady=self.px((8,2)))
        self.timer_label=self.label(tcard,'Нет активных таймеров',10,MUTED,wraplength=self.px(230),justify='left')
        self.timer_label.pack(anchor='w',padx=self.px(10),pady=self.px((0,8)))

        right=self.card(home);right.grid(row=0,column=1,sticky='nsew');right.grid_columnconfigure(0,weight=1)
        right.grid_rowconfigure(2,weight=1)
        top=tk.Frame(right,bg=PANEL);top.grid(row=0,column=0,columnspan=2,sticky='ew',padx=self.px(15),pady=self.px((12,7)))
        self.label(top,'Разговор',12,FG,bold=True).pack(side='left')
        self.button(top,'Очистить',self.clear_log,compact=True).pack(side='right')
        tk.Frame(right,bg=BORDER,height=self.px(1)).grid(row=1,column=0,columnspan=2,sticky='ew',padx=self.px(15),pady=self.px((0,6)))
        self.logbox=tk.Text(right,wrap='word',state='disabled',width=1,height=1,bg=PANEL,fg=FG,bd=0,
                            highlightthickness=0,font=(FONT,11),padx=self.px(10),pady=self.px(6),insertbackground=FG)
        self.logbox.grid(row=2,column=0,sticky='nsew',padx=self.px((8,0)))
        sc=ttk.Scrollbar(right,command=self.logbox.yview,orient='vertical')
        sc.grid(row=2,column=1,sticky='ns',padx=self.px((0,6)));self.logbox.config(yscrollcommand=sc.set)
        for tag,color in (('who',GOLD),('you',GREEN),('system',MUTED)):
            self.logbox.tag_configure(tag,foreground=color,font=(FONT,9,'bold'),spacing1=self.px(10),lmargin1=self.px(5),lmargin2=self.px(5))
        self.logbox.tag_configure('msg',foreground=FG,spacing3=self.px(12),lmargin1=self.px(5),lmargin2=self.px(5),rmargin=self.px(4))
        self.logbox.tag_configure('sysmsg',foreground=MUTED,font=(FONT,9),spacing3=self.px(6),lmargin1=self.px(5),lmargin2=self.px(5),rmargin=self.px(4))
        self.clarify_frame=tk.Frame(right,bg=PANEL);self.clarify_frame.grid(row=3,column=0,columnspan=2,sticky='ew',padx=self.px(15),pady=self.px((3,7)))
        self.clarify_frame.grid_remove()
        chips=tk.Frame(right,bg=PANEL);chips.grid(row=4,column=0,columnspan=2,sticky='ew',padx=self.px(15),pady=self.px((3,7)))
        for i,(label,phrase) in enumerate((('YouTube','открой ютуб'),('Заряд','заряд батареи'),('Время','сколько времени'))):
            chips.grid_columnconfigure(i,weight=1);self.button(chips,label,lambda p=phrase:self.quick_command(p),compact=True).grid(row=0,column=i,sticky='ew',padx=self.px((0,6) if i<2 else 0))
        cmd=tk.Frame(right,bg=PANEL);cmd.grid(row=5,column=0,columnspan=2,sticky='ew',padx=self.px(15),pady=self.px((0,13)));cmd.grid_columnconfigure(0,weight=1)
        self.entry=self.field(cmd);self.entry.grid(row=0,column=0,sticky='ew',ipady=self.px(9),padx=self.px((0,8)));self.entry.bind('<Return>',lambda _:self.submit())
        self.button(cmd,'Отправить',self.submit,True).grid(row=0,column=1)

    def build_commands(self,pg):
        pg.grid_columnconfigure(0,weight=1);pg.grid_rowconfigure(2,weight=1)
        self.label(pg,'Выбери команду или произнеси её по имени Нокс.',11,MUTED,wraplength=self.px(650)).grid(row=0,column=0,sticky='w',pady=self.px((0,10)))
        self.command_search=tk.StringVar()
        search=self.field(pg,self.command_search);search.grid(row=1,column=0,sticky='ew',ipady=self.px(9),pady=self.px((0,10)))
        self.command_search.trace_add('write',lambda *_:self.refresh_commands())
        panel=self.card(pg);panel.grid(row=2,column=0,sticky='nsew')
        panel.grid_rowconfigure(0,weight=1);panel.grid_columnconfigure(0,weight=1)
        self.commands_list=self.listbox(panel)
        self.commands_list.grid(row=0,column=0,sticky='nsew',padx=self.px((12,0)),pady=self.px(12))
        sc=ttk.Scrollbar(panel,orient='vertical',command=self.commands_list.yview);sc.grid(row=0,column=1,sticky='ns',padx=self.px((2,12)),pady=self.px(12))
        self.commands_list.config(yscrollcommand=sc.set)
        self.commands_list.bind('<Double-Button-1>',lambda _:self.insert_command())
        row=tk.Frame(pg,bg=BG);row.grid(row=3,column=0,sticky='ew',pady=self.px((10,0)))
        self.command_count=self.label(row,'',10,MUTED);self.command_count.pack(side='left')
        self.button(row,'Вставить в диалог',self.insert_command,True).pack(side='right')
        self.refresh_commands()

    def refresh_commands(self):
        q=normalize(self.command_search.get());self.command_results=[]
        self.commands_list.delete(0,'end')
        for category,phrases in HELP:
            for phrase in phrases.split(' · '):
                if q and q not in normalize(category+' '+phrase):continue
                self.command_results.append(phrase)
                self.commands_list.insert('end',f'{category}  /  {phrase}')
        self.command_count.configure(text=f'Доступно команд: {len(self.command_results)}')

    def insert_command(self):
        selected=self.commands_list.curselection()
        if not selected:return
        phrase=self.command_results[selected[0]];self.page('home')
        self.entry.delete(0,'end');self.entry.insert(0,phrase);self.entry.focus_set()

    def build_files(self,pg):
        pg.grid_columnconfigure(0,weight=1);pg.grid_rowconfigure(2,weight=1)
        controls=tk.Frame(pg,bg=BG);controls.grid(row=0,column=0,sticky='ew');controls.grid_columnconfigure(0,weight=1)
        self.file_query=tk.StringVar();e=self.field(controls,self.file_query);e.grid(row=0,column=0,sticky='ew',ipady=self.px(9),padx=self.px((0,8)))
        e.bind('<Return>',lambda _:self.search_from_page())
        self.button(controls,'Найти',self.search_from_page,True).grid(row=0,column=1)
        self.file_status=self.label(pg,'Поиск по именам в документах, загрузках и на рабочем столе.',10,MUTED,wraplength=self.px(650))
        self.file_status.grid(row=1,column=0,sticky='w',pady=self.px(10))
        panel=self.card(pg);panel.grid(row=2,column=0,sticky='nsew');panel.grid_rowconfigure(0,weight=1);panel.grid_columnconfigure(0,weight=1)
        self.files_list=self.listbox(panel,font=(FONT,10));self.files_list.grid(row=0,column=0,sticky='nsew',padx=self.px((10,0)),pady=self.px((10,0)))
        vs=ttk.Scrollbar(panel,orient='vertical',command=self.files_list.yview);vs.grid(row=0,column=1,sticky='ns',padx=self.px((3,10)),pady=self.px((10,0)))
        hs=ttk.Scrollbar(panel,orient='horizontal',command=self.files_list.xview);hs.grid(row=1,column=0,sticky='ew',padx=self.px((10,0)),pady=self.px(4))
        self.files_list.configure(yscrollcommand=vs.set,xscrollcommand=hs.set)
        self.files_list.bind('<Double-Button-1>',lambda _:self.open_result())
        row=tk.Frame(pg,bg=BG);row.grid(row=3,column=0,sticky='ew',pady=self.px((10,0)))
        self.button(row,'Открыть файл',self.open_result,True).pack(side='right')
        self.button(row,'Показать в папке',self.reveal_result).pack(side='right',padx=self.px(8))
        self.file_results=[]

    def search_from_page(self):
        query=self.file_query.get().strip()
        if not query:self.file_status.configure(text='Введи название файла.');return
        self.start_search(query)

    def open_result(self):
        sel=self.files_list.curselection()
        if not sel:return
        try:open_path(self.file_results[sel[0]])
        except Exception as e:self.file_status.configure(text=f'Не получилось открыть: {e}',fg=RED)

    def reveal_result(self):
        sel=self.files_list.curselection()
        if not sel:return
        try:subprocess.Popen(['explorer.exe','/select,',self.file_results[sel[0]]],shell=False)
        except Exception as e:self.file_status.configure(text=f'Не получилось открыть папку: {e}',fg=RED)

    def build_settings(self,pg):
        pg.grid_columnconfigure(0,weight=1);pg.grid_rowconfigure(1,weight=1)
        bar=tk.Frame(pg,bg=BG);bar.grid(row=0,column=0,sticky='ew',pady=self.px((0,12)))
        for i,(key,title) in enumerate((('voice','Голос'),('mic','Микрофон'),('brain','Интеллект'),('apps','Программы'),('app','Приложение'))):
            bar.grid_columnconfigure(i,weight=1)
            b=tk.Button(bar,text=title,command=lambda k=key:self.settings_tab(k),font=(FONT,11),
                        bg=PANEL2,fg=MUTED,activebackground='#343b30',activeforeground=GOLD,
                        relief='flat',bd=0,highlightthickness=0,padx=self.px(10),pady=self.px(10),cursor='hand2')
            b.grid(row=0,column=i,sticky='ew',padx=self.px((0,7) if i<4 else 0));self.settings_buttons[key]=b
        content=tk.Frame(pg,bg=BG);content.grid(row=1,column=0,sticky='nsew')
        content.grid_columnconfigure(0,weight=1);content.grid_rowconfigure(0,weight=1)
        for key in ('voice','mic','brain','apps','app'):
            p=tk.Frame(content,bg=BG);p.grid(row=0,column=0,sticky='nsew');p.grid_remove();self.settings_tabs[key]=p
        self.build_voice(self.settings_tabs['voice']);self.build_mic(self.settings_tabs['mic'])
        self.build_brain(self.settings_tabs['brain']);self.build_apps(self.settings_tabs['apps']);self.build_app(self.settings_tabs['app'])
        self.refresh_brain_status();self.settings_tab('voice')

    def settings_tab(self,key):
        self.current_settings=key
        for name,p in self.settings_tabs.items():
            if name==key:p.grid()
            else:p.grid_remove()
            self.settings_buttons[name].configure(bg='#454735' if name==key else PANEL2,fg=GOLD if name==key else MUTED)
        if key=='voice':self.refresh_voice()
        elif key=='mic':self.refresh_corrections()
        elif key=='apps':self.refresh_programs()
        elif key=='brain':self.check_brain()

    def build_brain(self,pg):
        pg.grid_columnconfigure(0,weight=1)
        card=self.card(pg);card.grid(row=0,column=0,sticky='ew',pady=self.px((0,10)))
        header=tk.Frame(card,bg=PANEL);header.pack(fill='x',padx=self.px(15),pady=self.px((9,4)))
        self.label(header,'Локальный интеллект',14,FG,bold=True).pack(side='left')
        self.button(header,'Сброс диалога',self.clear_brain_history,compact=True).pack(side='right')
        self.brain_var=tk.BooleanVar(value=self.cfg['brain_enabled'])
        self.check(card,'Включить локальный ИИ',self.brain_var,self.change_brain_enabled).pack(anchor='w',padx=self.px(15),pady=self.px((0,4)))
        self.dialogue_var=tk.BooleanVar(value=self.cfg['continuous_dialogue'])
        self.check(card,f'Продолжать разговор без имени ({DIALOGUE_TIMEOUT} с)',self.dialogue_var,self.change_dialogue).pack(anchor='w',padx=self.px(15),pady=self.px((0,4)))
        self.label(card,'Действия, предложенные ИИ, требуют подтверждения.',10,MUTED,wraplength=self.px(580),justify='left').pack(anchor='w',padx=self.px(15),pady=self.px((0,7)))
        card=self.card(pg);card.grid(row=1,column=0,sticky='ew',pady=self.px((0,10)))
        self.label(card,'Модель и Ollama',13,FG,bold=True).pack(anchor='w',padx=self.px(15),pady=self.px((12,5)))
        self.brain_model_var=tk.StringVar(value=self.brain_model_label(self.cfg['brain_model']))
        self.brain_model_box=ttk.Combobox(card,textvariable=self.brain_model_var,state='readonly',
            values=tuple(self.brain_model_label(k) for k in BRAIN_MODELS),font=(FONT,10))
        self.brain_model_box.pack(fill='x',padx=self.px(15),pady=self.px((0,8)))
        self.brain_model_box.bind('<<ComboboxSelected>>',self.change_brain_model)
        self.brain_api_status=self.label(card,'Проверка Ollama…',10,MUTED,wraplength=self.px(570),justify='left')
        self.brain_api_status.pack(anchor='w',padx=self.px(15),pady=self.px((0,7)))
        row=tk.Frame(card,bg=PANEL);row.pack(fill='x',padx=self.px(15),pady=self.px((0,7)))
        self.button(row,'Скачать Ollama',self.open_ollama_installer,compact=True).pack(side='left')
        self.brain_check_button=self.button(row,'Проверить',self.check_brain,compact=True);self.brain_check_button.pack(side='left',padx=self.px(7))
        self.brain_pull_button=self.button(row,'Скачать и включить',self.download_brain_model,True,compact=True);self.brain_pull_button.pack(side='left')
        self.brain_progress=ttk.Progressbar(card,style='Nox.Horizontal.TProgressbar',mode='determinate',maximum=100)
        self.brain_progress.pack(fill='x',padx=self.px(15),pady=self.px((0,5)))
        self.brain_download_status=self.label(card,'',10,MUTED,wraplength=self.px(570),justify='left')
        self.brain_download_status.pack(anchor='w',padx=self.px(15),pady=self.px((0,9)))
        self.label(card,'Всё локально. Интернет нужен для загрузки; модель выгружается через 45 секунд без запросов.',10,MUTED,wraplength=self.px(570),justify='left').pack(anchor='w',padx=self.px(15),pady=self.px((0,9)))

    @staticmethod
    def brain_model_label(key):
        name,size=BRAIN_MODELS[key];return f'{name} · {size}'

    def open_ollama_installer(self):
        webbrowser.open('https://ollama.com/download/windows')
        self.brain_download_status.configure(text='Установи OllamaSetup.exe, запусти Ollama и нажми «Проверить».',fg=GOLD)

    def change_dialogue(self):
        self.cfg['continuous_dialogue']=bool(self.dialogue_var.get());self.persist()
        if not self.cfg['continuous_dialogue']:self.end_dialogue()

    def change_brain_enabled(self):
        if self.brain_var.get() and self.cfg['brain_model'] not in self.brain_models and not self.cfg['brain_enabled']:
            self.brain_var.set(False)
            self.brain_download_status.configure(text='Сначала установи Ollama и скачай выбранную модель.',fg=GOLD)
            self.check_brain();return
        self.cfg['brain_enabled']=bool(self.brain_var.get());self.persist()
        if not self.cfg['brain_enabled']:
            self.end_dialogue();self.cancel_brain(silent=True);self.brain_history.clear()
            if self.conversation.pending and self.conversation.pending.action=='ask_confirm_brain':
                self.conversation.clear();self.gate.cancel();self.listener.disarm_command();self.followup=False;self.clear_clarification()
        else:self.check_brain()
        self.refresh_brain_status()

    def change_brain_model(self,_=None):
        key=next((k for k in BRAIN_MODELS if self.brain_model_label(k)==self.brain_model_var.get()),None)
        if key and key!=self.cfg['brain_model']:
            self.end_dialogue();self.cancel_brain(silent=True);self.brain_history.clear()
            self.cfg['brain_model']=key;self.persist()
            if self.conversation.pending and self.conversation.pending.action=='ask_confirm_brain':
                self.conversation.clear();self.clear_clarification()
            self.brain_progress['value']=0;self.brain_download_status.configure(text='')
        self.refresh_brain_status()

    def check_brain(self):
        if self.brain_check_call or self.closing:return
        call=OllamaCall();self.brain_check_call=call
        self.brain_check_button.configure(state='disabled');self.brain_api_status.configure(text='Проверяю локальную Ollama…',fg=MUTED)
        def work():
            try:self.events.put(('brain_checked',(call,call.models(),None)))
            except Exception as e:self.events.put(('brain_checked',(call,None,str(e))))
        threading.Thread(target=work,daemon=True,name='brain-check').start()

    def refresh_brain_status(self):
        if not hasattr(self,'brain_api_status'):return
        model=self.cfg['brain_model'];installed=model in self.brain_models
        if self.brain_pull_call:
            self.brain_pull_button.configure(text='Отменить загрузку',state='normal')
            self.brain_model_box.configure(state='disabled')
        else:
            self.brain_model_box.configure(state='readonly')
            self.brain_pull_button.configure(text='Модель установлена' if installed else 'Скачать и включить',state='disabled' if installed or not self.brain_reachable else 'normal')
        if self.brain_check_call:return
        if not self.brain_reachable:
            self.brain_api_status.configure(text='Ollama не запущена. Сначала скачай и установи OllamaSetup.exe; затем нажми «Проверить».',fg=MUTED)
        elif installed:
            self.brain_api_status.configure(text='● Модель готова · ИИ '+('включён' if self.cfg['brain_enabled'] else 'выключен'),fg=GREEN)
        else:
            self.brain_api_status.configure(text='● Ollama на связи · выбери и скачай модель',fg=GOLD)

    def download_brain_model(self):
        if self.brain_pull_call:
            self.brain_pull_call.cancel()
            self.brain_pull_button.configure(state='disabled')
            self.brain_download_status.configure(text='Останавливаю загрузку…',fg=MUTED);return
        if self.brain_call:
            self.brain_download_status.configure(text='Дождись ответа или отмени его.',fg=GOLD);return
        model=self.cfg['brain_model']
        if not self.brain_reachable or model in self.brain_models:return
        self.brain_progress['value']=0
        self.brain_download_status.configure(text='Начинаю загрузку модели…',fg=MUTED)
        call=OllamaCall();self.brain_pull_call=call;self.refresh_brain_status()
        def work():
            try:
                call.pull(model,lambda done,total,status:self.events.put(('brain_progress',(call,done,total,status))))
                installed=call.models()
                if model not in installed:raise RuntimeError('Модель не появилась в Ollama. Попробуй проверить ещё раз.')
                self.events.put(('brain_pulled',(call,model,installed,None)))
            except Exception as e:self.events.put(('brain_pulled',(call,model,None,str(e))))
        threading.Thread(target=work,daemon=True,name='brain-pull').start()

    def clear_brain_history(self):
        self.end_dialogue();self.brain_history.clear();self.last_reply=''
        if self.brain_call:self.cancel_brain(silent=True)
        self.brain_download_status.configure(text='Память диалога очищена.',fg=MUTED)

    def cancel_brain(self,silent=False):
        if not self.brain_call:return
        self.brain_call.cancel();self.brain_call=None
        self.clear_clarification()
        if not silent:self.reply('Хорошо, отменил.',False);self.dialogue.answered()

    def start_brain(self,text):
        if self.brain_pull_call:
            self.reply('Сейчас скачиваю модель. Обычные команды доступны.',False);self.dialogue.answered();return
        if self.brain_call:self.cancel_brain(silent=True)
        model=self.cfg['brain_model'];call=OllamaCall();self.brain_call=call
        history=list(self.brain_history);aliases=tuple(self.cfg['custom_apps']);last=self.last_reply
        self.page('home');self.clear_clarification()
        self.button(self.clarify_frame,'Отменить ответ',self.cancel_brain,compact=True).pack(side='left',padx=self.px((0,5)))
        self.clarify_frame.grid()
        self.status.configure(text='Думаю…');self.sub.configure(text='Локальный ИИ обрабатывает запрос')
        def work():
            try:self.events.put(('brain_reply',(call,text,call.chat(model,text,history,aliases,last),None)))
            except Exception as e:self.events.put(('brain_reply',(call,text,None,str(e))))
        threading.Thread(target=work,daemon=True,name='brain-chat').start()

    def finish_brain(self,call,text,intent,error):
        if call is not self.brain_call:return
        self.brain_call=None;self.clear_clarification()
        if error:
            self.reply('Не получилось обратиться к локальному ИИ. '+error+' Проверь раздел «Интеллект».',False)
            self.dialogue.answered();return
        if intent.action=='brain_answer':
            self.brain_history.extend(({'role':'user','content':text[:400]},{'role':'assistant','content':str(intent.value)[:400]}))
            self.brain_history=self.brain_history[-8:];self.reply(intent.value);self.dialogue.answered()
        elif intent.action=='ask_confirm_brain':
            self.conversation.propose_brain(intent)
            self.clarification_controls(intent);self.page('home');self.execute(intent)

    def build_voice(self,pg):
        pg.grid_columnconfigure(0,weight=1,minsize=self.px(205));pg.grid_columnconfigure(1,weight=1,minsize=self.px(250))
        pg.grid_rowconfigure(0,weight=1)
        left=self.card(pg);left.grid(row=0,column=0,sticky='nsew',padx=self.px((0,12)))
        self.label(left,'Голоса',14,FG,bold=True).pack(anchor='w',padx=self.px(15),pady=self.px((14,5)))
        self.label(left,'Только выбранная модель скачивается.',10,MUTED,wraplength=self.px(230)).pack(anchor='w',padx=self.px(15),pady=self.px((0,10)))
        self.voice_keys=list(voices.VOICES)
        self.voice_list=self.listbox(left,height=8);self.voice_list.pack(fill='both',expand=True,padx=self.px(12),pady=self.px((0,12)))
        self.voice_list.bind('<<ListboxSelect>>',lambda _:self.voice_selection())
        right=self.card(pg);right.grid(row=0,column=1,sticky='nsew',padx=self.px((0,0)))
        self.voice_name=self.label(right,'',17,FG,bold=True,wraplength=self.px(260));self.voice_name.pack(anchor='w',padx=self.px(17),pady=self.px((18,8)))
        self.voice_detail=self.label(right,'',11,MUTED,wraplength=self.px(260),justify='left');self.voice_detail.pack(anchor='w',padx=self.px(17),pady=self.px((0,12)))
        self.voice_progress=ttk.Progressbar(right,style='Nox.Horizontal.TProgressbar',mode='determinate',maximum=100)
        self.voice_progress.pack(fill='x',padx=self.px(17),pady=self.px((0,10)))
        self.voice_dl_text=self.label(right,'',10,MUTED,wraplength=self.px(260),justify='left');self.voice_dl_text.pack(anchor='w',padx=self.px(17),pady=self.px((0,10)))
        self.voice_use=self.button(right,'Использовать',self.choose_voice,True);self.voice_use.pack(fill='x',padx=self.px(17),pady=self.px((0,8)))
        self.button(right,'Послушать образец',self.preview_voice).pack(fill='x',padx=self.px(17),pady=self.px((0,8)))
        self.button(right,'Проверить текущий голос',lambda:self.speaker.say('Я Нокс. Все системы в норме. Чем могу помочь?')).pack(fill='x',padx=self.px(17),pady=self.px((0,8)))
        self.check(right,'Озвучивать ответы',self.voice_var,self.change_voice).pack(anchor='w',padx=self.px(16),pady=self.px((3,12)))

    def refresh_voice(self):
        if not hasattr(self,'voice_list'):return
        sel=self.voice_list.curselection();key=self.voice_keys[sel[0]] if sel else self.cfg['voice_id']
        self.voice_list.delete(0,'end')
        for v in self.voice_keys:
            prefix='● ' if v==self.cfg['voice_id'] else '   '
            self.voice_list.insert('end',prefix+voices.VOICES[v][0].split(' · ')[0]+('  ✓' if voices.installed(v) else ''))
        idx=self.voice_keys.index(key) if key in self.voice_keys else 0
        self.voice_list.selection_set(idx);self.voice_list.see(idx);self.voice_selection()
        self.rail_voice.configure(text='Голос: '+voices.VOICES[self.cfg['voice_id']][0].split(' · ')[0])

    def selected_voice(self):
        sel=self.voice_list.curselection()
        return self.voice_keys[sel[0]] if sel else self.cfg['voice_id']

    def voice_selection(self):
        v=self.selected_voice();active=v==self.cfg['voice_id'];installed=voices.installed(v)
        self.voice_name.configure(text=voices.VOICES[v][0].split(' · ')[0])
        self.voice_detail.configure(text=('Текущий голос · ' if active else '')+('Уже на устройстве. Работает без интернета.' if installed else 'Нужно загрузить примерно 64 МБ. После загрузки интернет не нужен.'))
        self.voice_use.configure(text='Используется' if active and installed else 'Использовать' if installed else 'Скачать и использовать',
                                 state='disabled' if self.voice_downloading or (active and installed) else 'normal')

    def preview_voice(self):
        key=self.selected_voice()
        if voices.installed(key):self.speaker.say('Я Нокс. Все системы в норме. Чем могу помочь?',voice_id=key)
        else:webbrowser.open(voices.sample_url(key))

    def choose_voice(self):
        v=self.selected_voice()
        if self.voice_downloading:return
        if voices.installed(v):self.activate_voice(v);self.refresh_voice();return
        self.voice_downloading=True;self.voice_progress['value']=0
        self.voice_dl_text.configure(text='Загрузка выбранного голоса…',fg=MUTED);self.voice_selection()
        self.log('Система','Загружаю голос: '+voices.VOICES[v][0])
        def work():
            last=[0]
            def progress(done,total):
                step=done//1_000_000
                if step!=last[0]:last[0]=step;self.events.put(('voice_progress',(done,total)))
            try:voices.install_voice(v,progress);self.events.put(('voice_downloaded',v))
            except Exception as e:self.events.put(('voice_download_error',str(e)))
        threading.Thread(target=work,daemon=True,name='voice-download').start()

    def build_mic(self,pg):
        pg.grid_columnconfigure(0,weight=1);pg.grid_rowconfigure(1,weight=1)
        card=self.card(pg);card.grid(row=0,column=0,sticky='ew',pady=self.px((0,10)))
        self.label(card,'Распознавание речи',14,FG,bold=True).pack(anchor='w',padx=self.px(15),pady=self.px((14,6)))
        self.mic_detail=self.label(card,'Микрофон выключен',10,MUTED,wraplength=self.px(630));self.mic_detail.pack(anchor='w',padx=self.px(15),pady=self.px((0,7)))
        self.mic_meter=ttk.Progressbar(card,style='Nox.Horizontal.TProgressbar',mode='determinate',maximum=100)
        self.mic_meter.pack(fill='x',padx=self.px(15),pady=self.px((0,9)))
        row=tk.Frame(card,bg=PANEL);row.pack(fill='x',padx=self.px(15),pady=self.px((0,8)))
        self.button(row,'Вкл. / выкл. микрофон',self.toggle_mic,compact=True).pack(side='left')
        self.button(row,'Обучить имя «Нокс»',self.train_name,True,compact=True).pack(side='left',padx=self.px(8))
        self.precise_var=tk.BooleanVar(value=self.cfg['precise_speech'])
        row=tk.Frame(card,bg=PANEL);row.pack(fill='x',padx=self.px(15),pady=self.px((0,4)))
        self.check(row,'Точное распознавание (Whisper)',self.precise_var,self.change_precise_speech).pack(side='left')
        self.button(row,'Повторить загрузку',self.prepare_precise_speech,compact=True).pack(side='right')
        self.whisper_label=self.label(card,self.whisper_status,10,MUTED,wraplength=self.px(590),justify='left')
        self.whisper_label.pack(anchor='w',padx=self.px(15),pady=self.px((0,5)))
        self.calibration_text=self.label(card,'',10,MUTED,wraplength=self.px(630));self.calibration_text.pack(anchor='w',padx=self.px(15),pady=self.px((0,10)))
        card=self.card(pg);card.grid(row=1,column=0,sticky='nsew')
        self.label(card,'Запомненные исправления речи',14,FG,bold=True).pack(anchor='w',padx=self.px(15),pady=self.px((12,3)))
        self.label(card,'Когда Нокс предлагает программу, нажми «Запомнить и открыть». Исправления остаются только на ноутбуке.',10,MUTED,wraplength=self.px(600),justify='left').pack(anchor='w',padx=self.px(15),pady=self.px((0,8)))
        self.corrections_list=self.listbox(card,height=4);self.corrections_list.pack(fill='both',expand=True,padx=self.px(15),pady=self.px((0,9)))
        self.button(card,'Удалить исправление',self.remove_correction,compact=True).pack(anchor='w',padx=self.px(15),pady=self.px((0,12)))

    def set_whisper_status(self,text,color=MUTED):
        self.whisper_status=text
        self.whisper_label.configure(text=text,fg=color)

    def prepare_precise_speech(self):
        if not self.cfg['precise_speech'] or self.whisper_setup or self.listener.refiner is not None:return
        self.whisper_setup=True;self.set_whisper_status('Подготовка точного распознавания…')
        def work():
            try:
                refiner=speech_models.prepare_whisper(lambda text:self.events.put(('whisper_status',text)))
                self.events.put(('whisper_ready',refiner))
            except Exception as exc:self.events.put(('whisper_error',str(exc)))
        threading.Thread(target=work,daemon=True,name='whisper-setup').start()

    def change_precise_speech(self):
        self.cfg['precise_speech']=bool(self.precise_var.get());self.persist()
        if self.cfg['precise_speech']:self.prepare_precise_speech()
        else:
            self.listener.refiner=None;self.set_whisper_status('Используется лёгкое распознавание Vosk.')

    def train_name(self):
        self.end_dialogue();self.gate.cancel();self.conversation.clear();self.clear_clarification();self.listener.request_calibration()
        self.calibration_text.configure(text='Произнеси «Нокс» 3 раза, каждый раз дожидаясь принятия образца.',fg=GOLD)
        self.log('Система','Обучение имени. Скажи «Нокс» три раза, с паузой.')
        if not self.mic_on:self.enable_mic()

    def refresh_corrections(self):
        if not hasattr(self,'corrections_list'):return
        self.correction_keys=list(self.cfg['speech_aliases'])
        self.corrections_list.delete(0,'end')
        for key in self.correction_keys:self.corrections_list.insert('end',f'{key}  →  {APP_NAMES[self.cfg["speech_aliases"][key]]}')

    def remove_correction(self):
        sel=self.corrections_list.curselection()
        if sel:
            del self.cfg['speech_aliases'][self.correction_keys[sel[0]]];self.persist();self.refresh_corrections()

    def build_apps(self,pg):
        pg.grid_columnconfigure(0,weight=1);pg.grid_rowconfigure(0,weight=1)
        card=self.card(pg);card.grid(row=0,column=0,sticky='nsew',pady=self.px((0,12)))
        self.label(card,'Свои программы и игры',14,FG,bold=True).pack(anchor='w',padx=self.px(15),pady=self.px((14,4)))
        self.label(card,'Добавь свою программу, затем скажи «открой» и её название.',10,MUTED,wraplength=self.px(600)).pack(anchor='w',padx=self.px(15),pady=self.px((0,10)))
        self.program_list=self.listbox(card,height=5);self.program_list.pack(fill='both',expand=True,padx=self.px(15),pady=self.px((0,10)))
        self.button(card,'Удалить выбранную',self.remove_program,compact=True).pack(anchor='w',padx=self.px(15),pady=self.px((0,12)))
        add=self.card(pg);add.grid(row=1,column=0,sticky='ew');add.grid_columnconfigure(1,weight=1)
        self.label(add,'Добавить программу',13,FG,bold=True).grid(row=0,column=0,columnspan=3,sticky='w',padx=self.px(15),pady=self.px((12,8)))
        self.program_name=tk.StringVar();self.program_path=tk.StringVar()
        self.label(add,'Фраза',10,MUTED).grid(row=1,column=0,sticky='w',padx=self.px(15),pady=self.px(5))
        self.field(add,self.program_name).grid(row=1,column=1,columnspan=2,sticky='ew',padx=self.px((0,15)),ipady=self.px(6))
        self.label(add,'Файл',10,MUTED).grid(row=2,column=0,sticky='w',padx=self.px(15),pady=self.px(7))
        self.field(add,self.program_path).grid(row=2,column=1,sticky='ew',ipady=self.px(6))
        self.button(add,'Обзор',self.browse_program,compact=True).grid(row=2,column=2,padx=self.px((8,15)))
        self.program_status=self.label(add,'',10,MUTED,wraplength=self.px(410));self.program_status.grid(row=3,column=0,columnspan=2,sticky='w',padx=self.px(15),pady=self.px((2,12)))
        self.button(add,'Добавить',self.add_program,True,compact=True).grid(row=3,column=2,padx=self.px((8,15)),pady=self.px((2,12)))

    def refresh_programs(self):
        if not hasattr(self,'program_list'):return
        self.program_keys=list(self.cfg['custom_apps']);self.program_list.delete(0,'end')
        for name in self.program_keys:self.program_list.insert('end',f'{name}  →  {self.cfg["custom_apps"][name]}')

    def browse_program(self):
        path=filedialog.askopenfilename(parent=self.root,title='Выбери программу или ярлык',filetypes=[('Программы и ярлыки','*.exe *.lnk *.url'),('Все файлы','*.*')])
        if path:self.program_path.set(path)

    def add_program(self):
        name=normalize(self.program_name.get());path=Path(self.program_path.get().strip(' "'))
        if not name or len(name)>80 or path.suffix.lower() not in ('.exe','.lnk','.url') or not path.is_file():
            self.program_status.configure(text='Укажи название и существующий .exe, .lnk или .url.',fg=RED);return
        # Built-ins are reserved; a custom name should not shadow a real command.
        if route('открой '+name).action!='unknown_app':
            self.program_status.configure(text='Это название уже используется встроенной командой.',fg=RED);return
        self.cfg['custom_apps'][name]=str(path);self.persist();self.refresh_programs()
        self.program_name.set('');self.program_path.set('');self.program_status.configure(text='Программа добавлена.',fg=GREEN)

    def remove_program(self):
        sel=self.program_list.curselection()
        if sel:del self.cfg['custom_apps'][self.program_keys[sel[0]]];self.persist();self.refresh_programs()

    def build_app(self,pg):
        pg.grid_columnconfigure(0,weight=1)
        card=self.card(pg);card.grid(row=0,column=0,sticky='ew',pady=self.px((0,12)))
        self.label(card,'Работа в фоне',14,FG,bold=True).pack(anchor='w',padx=self.px(15),pady=self.px((13,5)))
        self.auto_var=tk.BooleanVar(value=bool(self.cfg['autostart']))
        self.check(card,'Запускать при входе в Windows (свёрнутым)',self.auto_var,self.change_autostart).pack(anchor='w',padx=self.px(15),pady=self.px(7))
        self.animation_var=tk.BooleanVar(value=bool(self.cfg['animation']))
        self.check(card,'Анимация цифрового ядра',self.animation_var,self.change_animation).pack(anchor='w',padx=self.px(15),pady=self.px(7))
        performance=tk.Frame(card,bg=PANEL);performance.pack(fill='x',padx=self.px(15),pady=self.px((3,8)))
        self.label(performance,'Анимация',10,MUTED).pack(side='left')
        self.fps_var=tk.StringVar(value=str(self.cfg.get('animation_fps',60))+' FPS')
        fps=ttk.Combobox(performance,textvariable=self.fps_var,values=('30 FPS','60 FPS'),state='readonly',width=8)
        fps.pack(side='left',padx=self.px((9,18)));fps.bind('<<ComboboxSelected>>',self.change_fps)
        self.label(performance,'Масштаб',10,MUTED).pack(side='left')
        selected=self.cfg.get('interface_scale','auto')
        self.scale_var=tk.StringVar(value='Авто' if selected=='auto' else f'{selected}%')
        zoom=ttk.Combobox(performance,textvariable=self.scale_var,values=('Авто','90%','100%','110%','125%','150%'),state='readonly',width=8)
        zoom.pack(side='left',padx=self.px(9));zoom.bind('<<ComboboxSelected>>',self.change_scale)
        self.scale_note=self.label(card,'Масштаб применяется после перезапуска. В фоне анимация останавливается.',10,MUTED,wraplength=self.px(600),justify='left')
        self.scale_note.pack(anchor='w',padx=self.px(15),pady=self.px((0,12)))
        card=self.card(pg);card.grid(row=1,column=0,sticky='ew',pady=self.px((0,12)))
        self.label(card,'Запуск и файлы',14,FG,bold=True).pack(anchor='w',padx=self.px(15),pady=self.px((13,5)))
        self.label(card,'Создай Nox.exe с иконкой. Он запускает установленную программу без консоли.',10,MUTED,wraplength=self.px(600),justify='left').pack(anchor='w',padx=self.px(15),pady=self.px((0,10)))
        row=tk.Frame(card,bg=PANEL);row.pack(fill='x',padx=self.px(15),pady=self.px((0,9)))
        self.exe_button=self.button(row,'Создать Nox.exe',self.make_launcher,True,compact=True);self.exe_button.pack(side='left')
        self.button(row,'Папка приложения',lambda:self.open_folder(BASE),compact=True).pack(side='left',padx=self.px(7))
        self.button(row,'Папка данных',lambda:self.open_folder(DATA),compact=True).pack(side='left')
        row2=tk.Frame(card,bg=PANEL);row2.pack(fill='x',padx=self.px(15),pady=self.px((0,7)))
        self.button(row2,'Создать ярлык',self.make_shortcut,compact=True).pack(side='left')
        self.button(row2,'Обновить значок окна',self.refresh_window_icon,compact=True).pack(side='left',padx=self.px(7))
        self.app_status=self.label(card,'',10,MUTED,wraplength=self.px(600),justify='left');self.app_status.pack(anchor='w',padx=self.px(15),pady=self.px((0,11)))
        self.open_folder=lambda path:self.safe_open_folder(path)

    def make_shortcut(self):
        try:
            path=make_desktop_shortcut(BASE)
            self.app_status.configure(text=f'Ярлык «{path.stem}» создан на рабочем столе. Его можно закрепить на панели задач.',fg=GREEN)
        except Exception as e:self.app_status.configure(text=str(e),fg=RED)

    def refresh_window_icon(self):
        try:
            path=write_nox_icon()
            ok=apply_windows_window_icons(self.root,path)
            self.app_status.configure(text='Значок окна обновлён.' if ok else 'Windows не подтвердила смену значка. Перезапусти Нокс или создай новый ярлык.',fg=GREEN if ok else GOLD)
        except Exception as e:self.app_status.configure(text=str(e),fg=RED)

    def safe_open_folder(self,path):
        try:path.mkdir(parents=True,exist_ok=True);open_path(path)
        except Exception as e:self.app_status.configure(text=str(e),fg=RED)

    def change_animation(self):
        self.cfg['animation']=bool(self.animation_var.get());self.persist()

    def change_fps(self,_=None):
        self.cfg['animation_fps']=60 if self.fps_var.get()=='60 FPS' else 30
        self.frame_due=None;self.persist()

    def change_scale(self,_=None):
        selected=self.scale_var.get()
        self.cfg['interface_scale']='auto' if selected=='Авто' else int(selected.rstrip('%'))
        self.persist()
        self.scale_note.configure(text='Масштаб сохранён. Закрой Нокс через «Выход» и запусти снова.',fg=GOLD)

    def change_autostart(self):
        try:
            p=Path(os.environ['APPDATA'])/'Microsoft'/'Windows'/'Start Menu'/'Programs'/'Startup'/'Nox-start.cmd'
            if self.auto_var.get():
                p.parent.mkdir(parents=True,exist_ok=True)
                command=f'@echo off\r\nstart "" "{sys.executable}" "{BASE/"nox.py"}" --minimized\r\n'
                p.write_text(command,encoding='mbcs')
            else:p.unlink(missing_ok=True)
            self.cfg['autostart']=bool(self.auto_var.get());self.persist()
        except Exception as e:
            self.auto_var.set(bool(self.cfg['autostart']));self.app_status.configure(text=str(e),fg=RED)

    def build_updates(self,pg):
        pg.grid_columnconfigure(0,weight=1);pg.grid_rowconfigure(1,weight=1)
        card=self.card(pg);card.grid(row=0,column=0,sticky='ew',pady=self.px((0,12)))
        self.label(card,'Установленная версия',10,MUTED).pack(anchor='w',padx=self.px(18),pady=self.px((15,3)))
        self.label(card,'Nox '+updater.current_version(BASE),22,GOLD,bold=True).pack(anchor='w',padx=self.px(18),pady=self.px((0,12)))
        self.update_status=self.label(card,'Новые версии скачиваются только по запросу.',11,MUTED,wraplength=self.px(600),justify='left')
        self.update_status.pack(anchor='w',padx=self.px(18),pady=self.px((0,10)))
        self.update_check=self.button(card,'Проверить обновления',self.check_update,True);self.update_check.pack(anchor='w',padx=self.px(18),pady=self.px((0,16)))
        card=self.card(pg);card.grid(row=1,column=0,sticky='nsew')
        self.label(card,'Что нового',13,FG,bold=True).pack(anchor='w',padx=self.px(18),pady=self.px((15,7)))
        self.update_notes=tk.Text(card,bg=PANEL,fg=FG,font=(FONT,11),wrap='word',relief='flat',bd=0,height=4,highlightthickness=0,state='disabled')
        self.update_notes.pack(fill='both',expand=True,padx=self.px(18),pady=self.px((0,10)))
        self.update_install=self.button(card,'Установить и перезапустить',self.install_update,True)
        self.update_install.pack(anchor='w',padx=self.px(18),pady=self.px((0,14)));self.update_install.configure(state='disabled')
        self.set_update_notes('После проверки здесь появится описание доступной версии.')

    def set_update_notes(self,text):
        self.update_notes.configure(state='normal');self.update_notes.delete('1.0','end');self.update_notes.insert('1.0',text);self.update_notes.configure(state='disabled')
    def orb_state(self):
        if self.brain_call:return 'loading'
        if self.speaker.busy.is_set():return 'speaking'
        if self.listener.calibrating:return 'armed'
        if self.mic_ready:return 'armed' if self.gate.active() else 'ready'
        return 'loading' if self.mic_on else 'idle'
    def animate_orb(self):
        if self.closing:return
        visible=self.root.state() in ('normal','zoomed') and self.canvas.winfo_ismapped()
        animate=bool(self.cfg.get('animation',True))
        now=time.monotonic()
        if visible:
            self.orb.draw(self.orb_state(),now-self.anim_origin,self.listener.level,animate=animate)
        if visible and animate:
            step=1/self.cfg.get('animation_fps',60)
            due=self.frame_due
            self.frame_due=now+step if due is None or now-due>step else due+step
            delay=max(1,math.ceil((self.frame_due-time.monotonic())*1000))
        else:
            self.frame_due=None;delay=180 if visible else 250
        self.root.after(delay,self.animate_orb)
    def clear_log(self):
        self.end_dialogue();self.last_reply='';self.brain_history.clear();self.cancel_brain(silent=True)
        self.logbox.configure(state='normal');self.logbox.delete('1.0','end');self.logbox.configure(state='disabled');self.log_entries=0

    def log(self,who,text):
        system=who=='Система';tag='you' if who=='Ты' else 'system' if system else 'who'
        self.logbox.configure(state='normal')
        self.logbox.insert('end',('СИСТЕМА' if system else 'ТЫ' if who=='Ты' else 'НОКС')+'\n',tag)
        self.logbox.insert('end',str(text)+'\n','sysmsg' if system else 'msg')
        self.log_entries+=1
        # Bound retained log text without retaining audio or creating a transcript file.
        if self.log_entries>250:
            self.logbox.delete('1.0','51.0');self.log_entries=225
        self.logbox.configure(state='disabled');self.logbox.see('end')

    def reply(self,text,speak=True):
        self.last_reply=str(text);self.reply_seq+=1;self.log('Нокс',text)
        if speak and self.voice_var.get():self.speaker.say(str(text))

    def persist(self):
        try:save_config(self.cfg)
        except OSError as e:self.log('Система',f'Не удалось сохранить настройки: {e}')

    def change_voice(self):self.cfg['voice']=bool(self.voice_var.get());self.persist()

    def enable_mic(self):
        if self.mic_on:return
        if self.listener.start():
            self.mic_on=True;self.mic_ready=False;self.cfg['mic']=True;self.persist()
            self.prepare_precise_speech()
            self.mic_button.configure(text='Микрофон: вкл');self.status.configure(text='Подключение…')
        else:self.log('Система','Микрофон ещё отключается. Попробуй через секунду.')

    def disable_mic(self):
        self.end_dialogue();self.listener.stop();self.gate.cancel();self.conversation.clear();self.clear_clarification()
        self.followup=False;self.mic_on=False;self.mic_ready=False;self.waiting=False;self.cfg['mic']=False;self.persist()
        self.mic_button.configure(text='Микрофон: выкл');self.status.configure(text='Микрофон выключен');self.sub.configure(text='Команды доступны с клавиатуры')

    def toggle_mic(self):self.disable_mic() if self.mic_on else self.enable_mic()

    def end_dialogue(self, announce=False, cancel=False):
        was_active=self.dialogue.active
        self.dialogue.stop()
        self.arm_button.configure(text='Слушать')
        if was_active or cancel:
            self.gate.cancel();self.listener.disarm_command()
            self.followup=False;self.conversation.clear();self.clear_clarification()
        if cancel:self.cancel_brain(silent=True)
        if announce:self.reply('Хорошо. Позови меня снова, когда понадоблюсь.')

    def advance_dialogue(self):
        if not self.dialogue.active:return
        if not self.mic_on or not self.mic_ready or not self.cfg['continuous_dialogue'] or self.listener.calibrating:
            self.end_dialogue();return
        now=time.monotonic()
        change=self.dialogue.advance(now,busy=bool(self.brain_call or self.speaker.busy.is_set()))
        if change=='arm':
            self.gate.arm(now,seconds=self.dialogue.timeout);self.listener.arm_command(self.dialogue.timeout)
        elif change=='expired':
            self.end_dialogue(cancel=True)

    def arm(self):
        if self.dialogue.active:
            self.end_dialogue(announce=True,cancel=True);return
        if not self.mic_on:self.enable_mic()
        if self.mic_ready:self.gate.arm();self.listener.arm_command();self.status.configure(text='Слушаю команду');self.sub.configure(text='Скажи команду в течение 12 секунд')
        elif self.mic_on:self.waiting=True

    def submit(self):
        text=self.entry.get().strip()
        if text:self.entry.delete(0,'end');self.handle(text)

    def clear_clarification(self):
        for widget in self.clarify_frame.winfo_children():widget.destroy()
        self.clarify_frame.grid_remove();self.pending_correction=None

    def cancel_clarification(self):
        if self.brain_call:self.cancel_brain();self.dialogue.answered();return
        if self.conversation.pending:
            self.conversation.clear();self.gate.cancel();self.listener.disarm_command()
            self.followup=False;self.clear_clarification();self.reply('Отменено.',False)
            if self.dialogue.active:self.dialogue.begin_turn();self.dialogue.answered()

    def clarification_controls(self,intent):
        a=intent.action;v=intent.value
        for widget in self.clarify_frame.winfo_children():widget.destroy()
        actions=[]
        if a=='ask_confirm_brain':actions=[('Выполнить','да',False),('Отмена','нет',False)]
        elif a=='ask_confirm_app':
            actions=[('Да','да',False),('Нет','нет',False)]
            if self.pending_correction:actions.append(('Запомнить и открыть','да',True))
        elif a=='ask_scope':actions=[('На компьютере','на компьютере',False),('В интернете','в интернете',False),('На YouTube','на ютубе',False)]
        elif a=='ask_timer':actions=[('1 мин','одна минута',False),('5 мин','пять минут',False),('10 мин','десять минут',False)]
        elif a=='ask_app':actions=[('YouTube','ютуб',False),('Браузер','браузер',False),('Блокнот','блокнот',False)]
        if not actions:self.clarify_frame.grid_remove();return
        for i,(label,text,remember) in enumerate(actions):
            self.button(self.clarify_frame,label,lambda t=text,r=remember:self.choose_clarification(t,r),primary=i==0,compact=True).pack(side='left',padx=self.px((0,5)))
        self.clarify_frame.grid()

    def choose_clarification(self,text,remember=False):
        if not self.conversation.pending or time.monotonic()>=self.conversation.until:
            self.conversation.clear();self.clear_clarification();return
        if remember and self.pending_correction and self.conversation.pending.action=='ask_confirm_app':
            original,target=self.pending_correction
            # Explicit learning from an accepted suggestion, limited to built-in programs.
            self.cfg['speech_aliases'][original]=target;self.persist();self.refresh_corrections()
            self.log('Система',f'Запомнил: «{original}» → {APP_NAMES[target]}.')
        self.handle(text)

    def handle(self,text,alternatives=None,guess='',continued=False):
        voice=alternatives is not None
        if (voice or self.dialogue.active) and normalize(text).strip(' ,.!?') in DIALOGUE_STOP:
            self.log('Ты',text);self.end_dialogue(announce=True,cancel=True);return
        if voice and self.mic_ready and self.cfg['continuous_dialogue']:
            self.dialogue.begin_turn();self.arm_button.configure(text='Завершить')
        elif self.dialogue.active and self.conversation.pending:
            self.gate.cancel();self.listener.disarm_command();self.dialogue.begin_turn()
        elif self.dialogue.active:
            self.end_dialogue()
        self.followup=False
        if self.brain_call:self.cancel_brain(silent=True)
        old_correction=self.pending_correction;pending=self.conversation.pending
        self.clear_clarification()
        self.log('Ты',text);aliases=tuple(self.cfg['custom_apps'])
        learned=learned_app(text,self.cfg['speech_aliases'],aliases) if alternatives is not None else None
        if learned:
            self.conversation.clear();intent=learned
        else:intent=self.conversation.handle(text,aliases)
        if guess=='__whisper_confirm__' and intent.action in BRAIN_ALLOWED:
            intent=self.conversation.propose_brain(Intent('ask_confirm_brain',(intent,text)))
        if intent.action=='ask_confirm_app' and pending and pending.action=='ask_confirm_app':
            self.pending_correction=old_correction
        if alternatives is not None and intent.action=='unknown_app':
            proposal=speech_proposal(text,alternatives,guess,aliases)
            if proposal:
                intent=self.conversation.propose(proposal);self.pending_correction=(clean_command(text),proposal.value)
        if continued and intent.action in ('lock','screenshot','update'):
            self.reply('Для этой команды сначала позови меня по имени.')
            self.dialogue.answered();return
        if intent.action in ('unknown','unknown_app') and self.cfg.get('brain_enabled',False):
            if voice and not self.brain_history and len(clean_command(text).split())==1 and clean_command(text) not in ('почему','зачем','как','что','продолжай'):
                self.reply(f'Я услышал «{text}». Повтори, пожалуйста.');self.dialogue.answered();return
            self.start_brain(text);return
        if intent.action.startswith('ask_'):self.clarification_controls(intent);self.page('home')
        before=self.reply_seq
        try:self.execute(intent)
        except Exception as e:self.reply(f'Не получилось: {e}',False)
        if self.reply_seq!=before and self.cfg.get('brain_enabled') and not intent.action.startswith('ask_'):
            self.brain_history.extend(({'role':'user','content':text[:400]},{'role':'assistant','content':self.last_reply[:400]}))
            self.brain_history=self.brain_history[-8:]
        if not self.conversation.pending:self.dialogue.answered()

    def arm_followup(self):
        if self.closing or not self.followup:return
        if not self.mic_on or self.conversation.pending is None or time.monotonic()>=self.conversation.until:
            self.followup=False
            if self.dialogue.active and self.dialogue.waiting:self.end_dialogue()
            return
        if self.speaker.busy.is_set():
            self.root.after(150,self.arm_followup);return
        now=time.monotonic()
        self.followup=False;self.conversation.until=now+12
        self.gate.arm(now);self.listener.arm_command()
        if self.dialogue.active:self.dialogue.arm(now,seconds=12)
    def execute(self,intent):
        action,value=intent.action,intent.value
        if action=='greet':self.reply('Привет. Я на связи.')
        elif action=='repeat_reply':self.reply(self.last_reply or 'Пока ничего не говорил.')
        elif action=='repeat_app':
            if self.last_app:self.execute(self.last_app)
            else:
                self.conversation.pending=Intent('ask_app');self.conversation.until=time.monotonic()+30
                self.clarification_controls(self.conversation.pending);self.page('home');self.execute(self.conversation.pending)
        elif action=='nox_settings':self.settings();self.reply('Открыл настройки Нокса.',False)
        elif action=='voice_settings':self.voice_settings();self.reply('Выбери голос.',False)
        elif action=='brain_settings':self.settings();self.settings_tab('brain');self.reply('Настройки локального интеллекта.',False)
        elif action=='calculate':
            ans=f'{value:.10g}'
            self.reply('Получается '+ans.replace('.',',')+'.')
        elif action=='bad_calculation':self.reply('Не получилось разобрать пример. Например: сколько будет двенадцать умножить на семнадцать.')
        elif action=='volume_set':
            volume_endpoint().SetMasterVolumeLevelScalar(value/100.0,None);self.reply(f'Громкость установлена на {value} процентов.',False)
        elif action=='volume_delta':
            endpoint=volume_endpoint();level=max(0,min(100,round(endpoint.GetMasterVolumeLevelScalar()*100)+value))
            endpoint.SetMasterVolumeLevelScalar(level/100.0,None);self.reply(f'Громкость {level} процентов.',False)
        elif action=='volume_get':
            level=round(volume_endpoint().GetMasterVolumeLevelScalar()*100);self.reply(f'Громкость {level} процентов.')
        elif action=='system_status':
            import psutil
            ram=psutil.virtual_memory();cpu=psutil.cpu_percent(interval=None)
            self.reply(f'Процессор загружен на {round(cpu)} процентов. Оперативная память: {ram.percent:g} процентов, свободно {ram.available/(1024**3):.1f} гигабайта.')
        elif action=='thanks':self.reply('Обращайся.')
        elif action=='status':self.reply('На связи. Чем помочь?')
        elif action=='identity':self.reply('Я Нокс, твой локальный помощник.')
        elif action=='cancel':self.reply('Хорошо, отменил.')
        elif action=='update':self.check_update()
        elif action.startswith('ask_'):
            prompt={'ask_app':'Что открыть?', 'ask_timer':'На сколько поставить таймер?', 'ask_file':'Как называется файл?', 'ask_web':'Что найти в интернете?', 'ask_youtube':'Что найти на Ютубе?', 'ask_scope':f'Где искать «{value}»: на компьютере, в интернете или на Ютубе?', 'ask_confirm_app':f'Ты имел в виду {APP_NAMES.get(value,value)}? Скажи да или нет.', 'ask_confirm_brain':f'Понял так: «{value[1] if action=="ask_confirm_brain" else ""}». Выполнить?'}[action]
            self.reply(prompt)
            # Arm after speech ends, not while Nox is speaking.
            if self.mic_on:self.followup=True;self.root.after(200,self.arm_followup)
        elif action=='empty':self.reply('Слушаю.')
        elif action=='help':self.help_window();self.reply('Открыл список команд.')
        elif action=='time':self.reply('Сейчас '+dt.datetime.now().strftime('%H:%M'))
        elif action=='date':
            now=dt.datetime.now();months='января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split();days='понедельник вторник среда четверг пятница суббота воскресенье'.split()
            self.reply(f'Сегодня {now.day} {months[now.month-1]}, {days[now.weekday()]}.')
        elif action=='battery':
            import psutil
            b=psutil.sensors_battery();self.reply('Не вижу батарею.' if b is None else f'Заряд {round(b.percent)} процентов. '+('Ноутбук подключён к питанию.' if b.power_plugged else 'Работает от батареи.'))
        elif action=='app':
            apps={'calculator':['calc.exe'],'notepad':['notepad.exe'],'explorer':['explorer.exe'],'taskmgr':['taskmgr.exe'],'paint':['mspaint.exe']}
            if value in apps:subprocess.Popen(apps[value],shell=False)
            elif value in ('youtube','google'):
                url={'youtube':'https://www.youtube.com/','google':'https://www.google.com/'}[value]
                if not webbrowser.open(url):raise RuntimeError('Не удалось открыть сайт в браузере.')
            elif value=='browser':
                # Open the actual browser, not a site requiring internet.
                if not webbrowser.open('about:blank'): raise RuntimeError('Не удалось открыть браузер. Добавь его ярлык в настройках.')
            elif value=='settings':os.startfile('ms-settings:')
            else:open_path(folder({'downloads':'Downloads','documents':'Documents','desktop':'Desktop'}[value]))
            self.last_app=Intent('app',value);self.reply('Открываю '+APP_NAMES.get(value,value)+'.')
        elif action=='custom_app':
            open_path(self.cfg['custom_apps'][value]);self.last_app=Intent('custom_app',value);self.reply('Открываю '+value+'.')
        elif action=='unknown_app':self.reply(f'Я услышал «{value}», но не понял, что открыть. Повтори название или добавь программу в настройках.')
        elif action=='media':media(value);self.reply({'volume_up':'Громкость повышена.','volume_down':'Громкость снижена.','mute':'Звук выключен.','unmute':'Звук включен.'}.get(value,'Команда отправлена.'),False)
        elif action=='screenshot':
            from PIL import ImageGrab
            target=DATA/'Screenshots';target.mkdir(parents=True,exist_ok=True);p=target/f'{dt.datetime.now():%Y-%m-%d_%H-%M-%S_%f}.png';ImageGrab.grab(all_screens=True).save(p);self.reply('Скриншот сохранён: '+str(p),False)
        elif action=='lock':
            self.show();
            if messagebox.askyesno('Подтверждение','Заблокировать Windows?',parent=self.root):ctypes.windll.user32.LockWorkStation();self.reply('Команда блокировки выполнена.',False)
            else:self.reply('Отменено.',False)
        elif action in ('timer','reminder'):
            seconds,label=(value,'Таймер') if action=='timer' else value
            self.timer_serial+=1;self.timers[self.timer_serial]=(time.monotonic()+seconds,label);self.reply(f'{label}: через {format_duration(seconds)}.')
        elif action=='bad_timer':self.reply('Укажи длительность, например: таймер на пять минут. Максимум — сутки.')
        elif action=='cancel_timers':self.timers.clear();self.reply('Все таймеры отменены.')
        elif action=='list_timers':self.reply(self.timer_text())
        elif action=='mic_off':self.disable_mic();self.reply('Микрофон выключен.')
        elif action in ('web_search','youtube_search'):
            q=quote_plus(value)
            url=('https://www.youtube.com/results?search_query=' if action=='youtube_search' else 'https://www.google.com/search?q=')+q
            if not webbrowser.open(url):raise RuntimeError('Не удалось открыть браузер.')
            self.reply('Открываю результаты поиска.')
        elif action=='search':self.start_search(value)
        else:self.reply('Я услышал, но пока не понял задачу. Попробуй сказать иначе или попроси показать команды.')
    def timer_text(self):
        if not self.timers:return 'Нет активных таймеров'
        now=time.monotonic();parts=[]
        for deadline,label in sorted(self.timers.values()):
            sec=max(0,int(deadline-now+0.999));h,r=divmod(sec,3600);m,s=divmod(r,60);parts.append(f'{label[:26]} · {h:02}:{m:02}:{s:02}')
        return '\n'.join(parts)
    def tick(self):
        if self.closing:return
        now=time.monotonic()
        for key,(deadline,label) in list(self.timers.items()):
            if now>=deadline:
                del self.timers[key];self.root.bell();self.reply(f'{label}: время вышло.');self.show();self.page('home')
        timer_lines=self.timer_text().splitlines();shown=timer_lines[:2]
        if len(timer_lines)>2:shown.append(f'Ещё таймеров: {len(timer_lines)-2}')
        update_text(self.timer_label,'\n'.join(shown))
        if self.brain_call:
            update_text(self.status,'Думаю…');update_text(self.sub,'Локальный ИИ обрабатывает запрос')
        elif self.listener.calibrating:
            update_text(self.status,'Обучение имени');update_text(self.sub,'Произнеси «Нокс» и сделай паузу')
        elif self.speaker.busy.is_set():
            update_text(self.status,'Отвечаю');update_text(self.sub,'Распознавание временно на паузе' if self.mic_on else 'Микрофон выключен')
        elif self.mic_ready:
            if self.dialogue.active and not self.dialogue.waiting and self.gate.active(now) and not self.conversation.pending:
                update_text(self.status,'Продолжаем разговор');update_text(self.sub,f'Говори без «Нокс» · {max(1,math.ceil(self.dialogue.deadline-now))} с')
            elif self.dialogue.active and self.dialogue.waiting and not self.conversation.pending:
                update_text(self.status,'Готовлюсь слушать');update_text(self.sub,'Продолжение диалога')
            elif self.gate.active():update_text(self.status,'Слушаю команду');update_text(self.sub,'Скажи команду')
            else:update_text(self.status,'Ожидаю «Нокс»');update_text(self.sub,'Распознавание речи на устройстве')
        elif self.mic_on:
            update_text(self.status,'Подключение микрофона…');update_text(self.sub,'Загрузка локальной модели')
        else:
            update_text(self.status,'Микрофон выключен');update_text(self.sub,'Команды доступны с клавиатуры')
        ready=self.mic_ready and self.mic_on
        update_text(self.header_status,'● Микрофон включён' if ready else '● Подключение…' if self.mic_on else '● Микрофон выключен',
                                     fg=GREEN if ready else GOLD if self.mic_on else MUTED)
        update_text(self.mic_detail,self.status.cget('text'))
        level=self.listener.level*100 if self.mic_on else 0
        if abs(float(self.mic_meter['value'])-level)>1:self.mic_meter['value']=level
        if self.conversation.pending and now>=self.conversation.until:
            self.conversation.clear();self.clear_clarification()
            if self.dialogue.active:self.end_dialogue()
        if now>=self.next_stats and self.root.state() in ('normal','zoomed'):
            self.next_stats=now+4
            try:
                import psutil
                cpu=psutil.cpu_percent(interval=None);ram=psutil.virtual_memory()
                update_text(self.sys_footer,f'CPU {cpu:.0f}%   ·   RAM {ram.percent:.0f}%   ·   Локально')
            except Exception:pass
        self.root.after(300,self.tick)
    def start_search(self,query):
        if self.searching:self.reply('Уже ищу файл.');return
        self.searching=True;self.file_query.set(query);self.file_status.configure(text='Ищу файлы…',fg=MUTED);self.page('files');self.reply(f'Ищу «{query}» в документах, загрузках и на рабочем столе.',False)
        def work():
            results=[];visited=0;limited=False;seen=set();needle=normalize(query)
            if needle:
                for name in ('Documents','Downloads','Desktop'):
                    base=folder(name)
                    if not base.is_dir():continue
                    for current,dirs,files in os.walk(base,followlinks=False):
                        dirs[:]=[d for d in dirs if not d.startswith('.') and not Path(current,d).is_symlink()]
                        for fn in files:
                            visited+=1;p=Path(current,fn)
                            if needle in normalize(fn) and str(p) not in seen:seen.add(str(p));results.append(str(p))
                            if visited>=25000 or len(results)>=50:limited=True;break
                        if limited:break
                    if limited:break
            self.events.put(('search_result',(query,results,limited)))
        threading.Thread(target=work,daemon=True).start()
    def results(self,query,results,limited):
        self.searching=False;self.file_results=list(results);self.files_list.delete(0,'end')
        for p in results:self.files_list.insert('end',p)
        self.file_status.configure(text=f'Найдено: {len(results)}'+(' (показана часть результатов)' if limited else '') if results else 'Ничего не найдено.'+(' Достигнут лимит поиска.' if limited else ''),fg=MUTED)
        self.reply(f'Найдено файлов: {len(results)}.' if results else 'Ничего не нашёл.',False)
        self.show();self.page('files')

    def help_window(self):
        self.show();self.page('commands')

    def settings(self):
        self.show();self.page('settings')

    def voice_settings(self):
        self.settings();self.settings_tab('voice')

    def activate_voice(self,voice_id):
        self.cfg['voice_id']=voice_id;self.speaker.select(voice_id)
        self.voice_var.set(True);self.change_voice();self.refresh_voice()
        self.reply('Я Нокс. Все системы в норме. Чем могу помочь?')

    def check_update(self):
        self.page('updates')
        if self.updating:return
        self.updating=True;self.update_offer_data=None
        self.update_status.configure(text='Проверяю GitHub…',fg=MUTED)
        self.update_check.configure(state='disabled');self.update_install.configure(state='disabled')
        def work():
            try:self.events.put(('update_offer',updater.check(BASE)))
            except Exception as e:self.events.put(('update_error',str(e)))
        threading.Thread(target=work,daemon=True,name='update-check').start()

    def offer_update(self,offer):
        self.updating=False;self.update_check.configure(state='normal');self.update_offer_data=offer
        if offer is None:
            self.update_status.configure(text='Установлена последняя версия.',fg=GREEN)
            self.set_update_notes('Новых обновлений пока нет.');return
        version=offer[2]['version'];notes=offer[2]['notes']
        self.update_status.configure(text=f'Доступен Nox {version}',fg=GOLD)
        self.set_update_notes(notes+'\n\nПри перезапуске активные таймеры остановятся. Настройки, голос и модели сохранятся.')
        self.update_install.configure(state='normal')

    def install_update(self):
        offer=self.update_offer_data
        if self.updating or offer is None:return
        if self.brain_pull_call:
            self.update_status.configure(text='Дождись загрузки модели ИИ или отмени её.',fg=GOLD);return
        if self.voice_downloading:
            self.update_status.configure(text='Дождись завершения загрузки голоса.',fg=GOLD);return
        self.updating=True;self.update_check.configure(state='disabled');self.update_install.configure(state='disabled')
        self.update_status.configure(text='Загружаю и проверяю файлы…',fg=MUTED)
        def work():
            try:self.events.put(('update_staged',updater.stage(BASE,offer)))
            except Exception as e:self.events.put(('update_error',str(e)))
        threading.Thread(target=work,daemon=True,name='update-download').start()

    def make_launcher(self):
        if self.launcher_building:return
        self.launcher_building=True;self.exe_button.configure(state='disabled')
        self.app_status.configure(text='Создаю Nox.exe…',fg=MUTED)
        def work():
            try:self.events.put(('launcher_ready',str(build_windows_launcher(BASE))))
            except Exception as e:self.events.put(('launcher_error',str(e)))
        threading.Thread(target=work,daemon=True,name='launcher-build').start()

    def setup_tray(self):
        if os.name!='nt':return
        def run():
            try:
                import pystray
                im=nox_icon_image(64)
                self.tray=pystray.Icon('Nox',im,'Nox',menu=pystray.Menu(pystray.MenuItem('Открыть',lambda *_:self.events.put(('show',None)),default=True),pystray.MenuItem('Вкл/выкл микрофон',lambda *_:self.events.put(('toggle_mic',None))),pystray.MenuItem('Выход',lambda *_:self.events.put(('exit',None)))))
                def on_setup(icon):icon.visible=True;self.events.put(('tray_ready',None))
                self.tray.run(setup=on_setup)
            except Exception as e:self.events.put(('tray_error',str(e)))
        threading.Thread(target=run,daemon=True).start()
    def show(self):self.root.deiconify();self.root.lift();self.root.focus_force()
    def hide(self):
        if self.tray_ready:self.root.withdraw()
        else:self.root.iconify()
    def quit(self):
        self.closing=True
        for call in (self.brain_call,self.brain_check_call,self.brain_pull_call):
            if call:call.cancel()
        for job in self.root.tk.splitlist(self.root.tk.call('after','info')):
            try:self.root.after_cancel(job)
            except tk.TclError:pass
        self.listener.stop();self.speaker.close();
        if self.tray:
            try:self.tray.stop()
            except Exception:pass
        self.root.destroy()
    def poll(self):
        if self.closing:return
        for _ in range(100):
            try:k,v=self.events.get_nowait()
            except queue.Empty:break
            if k.startswith('mic_') or k.startswith('calibration_') or k in ('heard','acoustic_wake'):
                gen,payload=v
                if gen!=self.listener.generation or not self.mic_on:continue
                if k=='mic_status':self.status.configure(text=payload)
                elif k=='mic_ready':
                    self.mic_ready=True;self.log('Система','Микрофон: '+payload)
                    if self.waiting:self.waiting=False;self.gate.arm();self.listener.arm_command()
                elif k=='acoustic_wake':
                    if self.dialogue.active:self.end_dialogue()
                    self.gate.arm();self.listener.arm_command();self.status.configure(text='Слушаю команду');self.root.bell()
                elif k=='calibration_step':
                    self.calibration_text.configure(text=f'Принято {payload}/3. '+('Повтори «Нокс».' if payload<3 else 'Сравниваю образцы…'));self.log('Система',f'Принято {payload}/3. '+('Повтори «Нокс».' if payload<3 else 'Сравниваю образцы…'))
                elif k=='calibration_retry':self.calibration_text.configure(text=payload,fg=GOLD);self.log('Система',payload)
                elif k=='calibration_failed':self.calibration_text.configure(text=payload,fg=RED);self.log('Система',payload)
                elif k=='calibration_done':
                    self.cfg['wake_profile']=payload;self.persist();self.calibration_text.configure(text='Имя обучено.',fg=GREEN);self.log('Система','Имя обучено. Скажи «Нокс», дождись сигнала, затем произнеси команду.');self.root.bell()
                elif k=='heard':
                    if self.speaker.busy.is_set() or self.listener.calibrating:continue
                    text,alternatives,guess=payload
                    wake,_=strip_wake(text)
                    continued=self.dialogue.active and not wake
                    mode,cmd=self.gate.accept(text)
                    if mode=='armed':
                        if self.dialogue.active and not self.conversation.pending:
                            self.end_dialogue();self.gate.arm()
                        self.listener.arm_command()
                        self.status.configure(text='Слушаю команду');self.root.bell()
                    elif mode=='command':
                        self.listener.disarm_command();self.handle(cmd,alternatives,guess,continued=continued)
                elif k=='mic_refiner_error':self.set_whisper_status('Whisper недоступен. Используется Vosk. Можно повторить загрузку.',RED)
                elif k=='mic_error':self.log('Система','Микрофон: '+payload);self.disable_mic()
                elif k=='mic_stopped':self.disable_mic()
            elif k=='whisper_status':
                if self.cfg['precise_speech']:self.set_whisper_status(v)
            elif k=='whisper_ready':
                self.whisper_setup=False
                if self.cfg['precise_speech']:
                    self.listener.refiner=v;self.set_whisper_status('● Whisper готов · локальное уточнение речи',GREEN)
            elif k=='whisper_error':
                self.whisper_setup=False
                if self.cfg['precise_speech']:
                    self.set_whisper_status('Whisper не загрузился. Vosk работает; нажми «Повторить загрузку».',RED)
                    self.log('Система','Точное распознавание: '+v[:250])
            elif k=='brain_checked':
                call,models,error=v
                if call is not self.brain_check_call:continue
                self.brain_check_call=None;self.brain_check_button.configure(state='normal')
                self.brain_reachable=error is None;self.brain_models=models if models is not None else set()
                self.refresh_brain_status()
            elif k=='brain_progress':
                call,done,total,status=v
                if call is not self.brain_pull_call:continue
                expected=1_400_000_000 if self.cfg['brain_model']=='qwen3:1.7b' else 2_500_000_000
                self.brain_progress['value']=min(99,100*done/max(expected,total,1))
                self.brain_download_status.configure(text=f'Загружено {done//1_000_000} МБ' if done else 'Подготовка модели…',fg=MUTED)
            elif k=='brain_pulled':
                call,model,models,error=v
                if call is not self.brain_pull_call:continue
                self.brain_pull_call=None
                if error:
                    self.brain_download_status.configure(text='Загрузка остановлена.' if call.cancelled.is_set() else 'Не удалось скачать: '+error,fg=MUTED if call.cancelled.is_set() else RED)
                else:
                    self.brain_models=models;self.brain_reachable=True;self.brain_progress['value']=100
                    self.cfg['brain_enabled']=True;self.brain_var.set(True);self.persist()
                    self.brain_download_status.configure(text='Модель установлена. Нокс готов к диалогу.',fg=GREEN)
                self.refresh_brain_status()
            elif k=='brain_reply':
                self.finish_brain(*v)
            elif k=='voice_progress':
                done,total=v
                self.voice_progress['value']=min(99,100*done/(total or 64_000_000))
                self.voice_dl_text.configure(text=f'Загружено {done//1_000_000} МБ',fg=MUTED)
                self.footer_task.configure(text='Загрузка голоса…')
            elif k=='voice_downloaded':
                self.voice_downloading=False;self.voice_progress['value']=100
                self.voice_dl_text.configure(text='Голос установлен.',fg=GREEN);self.footer_task.configure(text='')
                self.activate_voice(v);self.refresh_voice()
            elif k=='voice_download_error':
                self.voice_downloading=False;self.voice_progress['value']=0
                self.voice_dl_text.configure(text='Не удалось загрузить: '+v,fg=RED);self.footer_task.configure(text='')
                self.log('Система','Голос не загружен: '+v);self.refresh_voice()
            elif k=='voice_ready':self.log('Система','Голос: '+v)
            elif k=='voice_error':self.log('Система',v);self.voice_var.set(False);self.change_voice()
            elif k=='search_result':self.results(*v)
            elif k=='update_offer':self.offer_update(v)
            elif k=='update_error':
                self.updating=False;self.update_check.configure(state='normal')
                self.update_status.configure(text='Не удалось получить обновление: '+v,fg=RED)
                self.log('Система','Обновление не удалось: '+v)
            elif k=='update_staged':
                try:updater.launch(BASE,v,os.getpid())
                except Exception as e:
                    self.updating=False;self.update_check.configure(state='normal');self.update_status.configure(text=str(e),fg=RED)
                else:self.quit();return
            elif k=='launcher_ready':
                self.launcher_building=False;self.exe_button.configure(state='normal')
                self.app_status.configure(text='Готово: Nox.exe находится в папке приложения.',fg=GREEN)
                self.log('Система','Nox.exe создан.')
            elif k=='launcher_error':
                self.launcher_building=False;self.exe_button.configure(state='normal')
                self.app_status.configure(text=v,fg=RED)
            elif k=='show':self.show()
            elif k=='toggle_mic':self.toggle_mic()
            elif k=='exit':self.quit();return
            elif k=='tray_ready':self.tray_ready=True
            elif k=='tray_error':self.tray_ready=False;self.log('Система','Значок трея недоступен. Окно можно свернуть обычным способом.')
        self.advance_dialogue();self.root.after(70,self.poll)

def main():
    DATA.mkdir(parents=True,exist_ok=True)
    if os.name!='nt':
        root=tk.Tk();root.withdraw();messagebox.showerror('Nox','Эта версия предназначена для Windows 10/11.');root.destroy();return
    # Do not let two processes simultaneously claim the microphone.
    from ctypes import wintypes
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.CreateMutexW.argtypes=[ctypes.c_void_p,wintypes.BOOL,wintypes.LPCWSTR]
    kernel.CreateMutexW.restype=wintypes.HANDLE
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    mutex=kernel.CreateMutexW(None,False,'Local\\NoxDesktopAssistant_0_1')
    if not mutex: raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error()==183:
        kernel.CloseHandle(mutex);return
    try:
        enable_native_dpi()
        set_windows_app_identity()
        root=tk.Tk();NoxApp(root);root.mainloop()
    finally: kernel.CloseHandle(mutex)
if __name__=='__main__':
    try:main()
    except Exception:
        DATA.mkdir(parents=True,exist_ok=True);(DATA/'error.log').write_text(traceback.format_exc(),encoding='utf-8');raise
