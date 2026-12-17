"""Nox 0.4.1 — offline Windows desktop assistant."""
from __future__ import annotations
import ctypes, datetime as dt, json, os, queue, subprocess, sys, threading, time, traceback, webbrowser, math
from array import array
import io, wave
from wake import Segmenter, features, calibrate, matches
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
from core import (Conversation, WakeGate, normalize, route, strip_wake, APP_NAMES,
                  speech_alternatives, grammar_phrases, speech_proposal)
from urllib.parse import quote_plus
import updater
import setup_voice as voices
from orb import DigitalOrb

BASE=Path(__file__).resolve().parent
DATA=Path(os.environ.get('LOCALAPPDATA',str(Path.home()))) / 'Nox'
MODEL=BASE/'models'/'vosk-model-small-ru-0.22'
CONFIG=DATA/'settings.json'
BG='#101216'; PANEL='#15181d'; PANEL2='#20242b'; FG='#e9e9e7'; MUTED='#a1a1a2'; GOLD='#e0b66b'; GREEN='#8cceaa'; RED='#ee8d86'
DEFAULT={'mic':False,'voice':True,'custom_apps':{},'autostart':False,'animation':True,'wake_profile':None,'voice_id':voices.DEFAULT_VOICE}
HELP=[('Время и состояние','Сколько времени? · Какое сегодня число? · Заряд батареи'),('Программы','Открой калькулятор · Запусти блокнот · Открой YouTube'),('Мультимедиа','Громче · Тише · Выключи звук · Пауза · Следующий трек'),('Таймеры','Таймер на пять минут · Напомни через 10 минут сделать перерыв · Отмени таймеры'),('Поиск','Найди файл механика · Найди на Ютубе музыку · Загугли погоду · Сделай скриншот'),('Управление','Заблокируй компьютер · Отключи микрофон · Покажи команды')]
KEYS={'volume_up':0xAF,'volume_down':0xAE,'mute_toggle':0xAD,'play_pause':0xB3,'next':0xB0,'previous':0xB1}

def load_config():
    try:
        obj=json.loads(CONFIG.read_text(encoding='utf-8'))
        if not isinstance(obj,dict): return DEFAULT.copy()
        cfg=DEFAULT|obj
        if not isinstance(cfg.get('custom_apps'),dict): cfg['custom_apps']={}
        if cfg.get('voice_id') not in voices.VOICES:cfg['voice_id']=voices.DEFAULT_VOICE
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

def media(action):
    if action in ('mute','unmute'):
        # Explicit mute/unmute, not a toggle. pycaw API differs by release.
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
        speakers=AudioUtilities.GetSpeakers()
        if hasattr(speakers,'EndpointVolume'): endpoint=speakers.EndpointVolume
        else:
            from ctypes import cast, POINTER
            from comtypes import CLSCTX_ALL
            endpoint=cast(speakers.Activate(IAudioEndpointVolume._iid_,CLSCTX_ALL,None),POINTER(IAudioEndpointVolume))
        endpoint.SetMute(int(action=='mute'),None)
        return
    key=KEYS[action]
    for _ in range(2 if action.startswith('volume_') else 1):
        ctypes.windll.user32.keybd_event(key,0,0,0); ctypes.windll.user32.keybd_event(key,0,2,0)

class Speaker:
    def __init__(self, events,voice_id=voices.DEFAULT_VOICE):
        self.events=events;self.jobs=queue.Queue();self.busy=threading.Event();self.closed=False;self.voice_id=voice_id
        threading.Thread(target=self.worker,daemon=True,name='speech').start()
    def say(self,text):
        if self.closed:return
        self.busy.set();self.jobs.put((text,self.voice_id))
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
        self.events=events;self.speaker=speaker;self.stop_event=threading.Event();self.thread=None;self.generation=0;self.model=None;self.level=0.;self.profile=profile;self.calibrating=False;self.calib_id=0;self.command_until=0.
    def arm_command(self):self.command_until=time.monotonic()+12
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
            def recognizer():
                rec=KaldiRecognizer(self.model,rate)
                rec.SetMaxAlternatives(3)
                return rec
            rec=recognizer();seg=Segmenter(rate);samples=[];calibration_id=-1
            captured=bytearray();grammar_rec=None
            def callback(indata,frames,timing,status):
                if stop.is_set() or self.speaker.busy.is_set():return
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
                        if not alternatives or stop.is_set():continue
                        text=alternatives[0];guess=''
                        wake,_=strip_wake(text)
                        if (wake or time.monotonic()<self.command_until) and route(text).action=='unknown_app':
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

class NoxApp:
    def __init__(self,root):
        self.root=root; self.cfg=load_config(); self.events=queue.Queue(); self.gate=WakeGate(); self.speaker=Speaker(self.events,self.cfg['voice_id']); self.listener=Listener(self.events,self.speaker,self.cfg.get('wake_profile'))
        self.mic_on=False; self.mic_ready=False; self.waiting=False; self.timers={}; self.timer_serial=0; self.tray=None; self.tray_ready=False; self.closing=False; self.searching=False; self.conversation=Conversation(); self.updating=False; self.followup=False; self.voice_downloading=False; self.voice_refresh=None
        root.title('Nox'); root.geometry('960x660'); root.minsize(800,560); root.configure(bg=BG); root.protocol('WM_DELETE_WINDOW',self.hide)
        self.anim_origin=time.monotonic(); self._ui(); self.setup_tray(); self.root.after(70,self.poll); self.root.after(500,self.tick); self.root.after(100,self.animate_orb)
        if self.cfg['mic']:self.root.after(350,self.enable_mic)
        if '--minimized' in sys.argv:self.root.after(1200,self.hide)
        self.log('Нокс','На связи. Введи команду или включи микрофон.')
    def button(self,parent,text,command,primary=False):
        return tk.Button(parent,text=text,command=command,bg=GOLD if primary else PANEL2,fg=BG if primary else FG,activebackground='#e8cc94' if primary else '#393e48',activeforeground=BG if primary else FG,relief='flat',bd=0,padx=15,pady=9,font=('Segoe UI',10,'bold' if primary else 'normal'),cursor='hand2')
    def _ui(self):
        top=tk.Frame(self.root,bg=BG); top.pack(fill='x',padx=24,pady=(19,12))
        brand=tk.Frame(top,bg=BG); brand.pack(side='left')
        tk.Label(brand,text='N O X',fg=GOLD,bg=BG,font=('Segoe UI Semibold',29)).pack(side='left')
        tk.Label(brand,text='  ●  ЛОКАЛЬНО',fg=MUTED,bg=BG,font=('Segoe UI',9)).pack(side='left',padx=9)
        self.button(top,'Настройки',self.settings).pack(side='right');self.button(top,'Команды',self.help_window).pack(side='right',padx=8)
        tk.Frame(self.root,bg='#292c31',height=1).pack(fill='x',padx=24)
        body=tk.Frame(self.root,bg=BG);body.pack(fill='both',expand=True,padx=24,pady=(12,12));body.grid_columnconfigure(0,weight=1,minsize=320,uniform='panes');body.grid_columnconfigure(1,weight=1,minsize=320,uniform='panes');body.grid_rowconfigure(0,weight=1)
        side=tk.Frame(body,bg=BG,padx=4,pady=8);side.grid(row=0,column=0,sticky='nsew',padx=(0,12))
        self.canvas=tk.Canvas(side,width=300,height=270,bg=BG,highlightthickness=0);self.canvas.pack(fill='both',expand=True,pady=(0,4));self.orb=DigitalOrb(self.canvas)
        self.status=tk.Label(side,text='Микрофон выключен',fg=FG,bg=BG,font=('Segoe UI Semibold',14),wraplength=310,justify='center');self.status.pack(pady=(4,4))
        self.sub=tk.Label(side,text='Команды доступны с клавиатуры',fg=MUTED,bg=BG,font=('Segoe UI',10),wraplength=310,justify='center');self.sub.pack(pady=(0,10))
        controls=tk.Frame(side,bg=BG);controls.pack(fill='x',pady=4);controls.grid_columnconfigure(0,weight=1);controls.grid_columnconfigure(1,weight=1)
        self.mic_button=self.button(controls,'Включить микрофон',self.toggle_mic);self.mic_button.grid(row=0,column=0,sticky='ew',padx=(0,5))
        self.arm_button=self.button(controls,'Слушать команду',self.arm,True);self.arm_button.grid(row=0,column=1,sticky='ew',padx=(5,0))
        self.voice_var=tk.BooleanVar(value=bool(self.cfg['voice']));tk.Checkbutton(side,text='Озвучивать ответы',variable=self.voice_var,command=self.change_voice,bg=BG,fg=MUTED,activebackground=BG,activeforeground=FG,selectcolor=PANEL2,font=('Segoe UI',10)).pack(anchor='center',pady=4)
        self.timer_label=tk.Label(side,text='Нет активных таймеров',fg=MUTED,bg=BG,wraplength=305,font=('Segoe UI',10),justify='center');self.timer_label.pack(anchor='center',pady=(0,3))
        right=tk.Frame(body,bg=PANEL,padx=16,pady=16,highlightthickness=1,highlightbackground='#282c32');right.grid(row=0,column=1,sticky='nsew');right.grid_rowconfigure(2,weight=1);right.grid_columnconfigure(0,weight=1)
        header=tk.Frame(right,bg=PANEL);header.grid(row=0,column=0,columnspan=2,sticky='ew',pady=(0,12))
        tk.Label(header,text='Диалог',fg=FG,bg=PANEL,font=('Segoe UI Semibold',15)).pack(side='left')
        self.button(header,'Очистить',self.clear_log).pack(side='right')
        tk.Frame(right,bg='#292c31',height=1).grid(row=1,column=0,columnspan=2,sticky='ew',pady=(0,10))
        self.logbox=tk.Text(right,wrap='word',state='disabled',width=1,height=1,bg=PANEL,fg=FG,bd=0,highlightthickness=0,font=('Segoe UI',11),padx=5,pady=5,insertbackground=FG);self.logbox.grid(row=2,column=0,sticky='nsew')
        scroll=ttk.Scrollbar(right,command=self.logbox.yview,orient='vertical');scroll.grid(row=2,column=1,sticky='ns');self.logbox.configure(yscrollcommand=scroll.set);self.logbox.tag_configure('who',foreground=GOLD,font=('Segoe UI Semibold',10),spacing1=5);self.logbox.tag_configure('you',foreground=MUTED,font=('Segoe UI Semibold',10),spacing1=5);self.logbox.tag_configure('msg',foreground=FG,spacing3=12)
        cmd=tk.Frame(right,bg=PANEL);cmd.grid(row=3,column=0,columnspan=2,sticky='ew',pady=(12,0));cmd.grid_columnconfigure(0,weight=1)
        self.entry=tk.Entry(cmd,bg='#0e1014',fg=FG,insertbackground=FG,highlightthickness=1,highlightbackground='#30343a',highlightcolor=GOLD,relief='flat',font=('Segoe UI',12));self.entry.grid(row=0,column=0,sticky='ew',ipady=10,padx=(0,8));self.entry.bind('<Return>',lambda _:self.submit());self.button(cmd,'Отправить',self.submit,True).grid(row=0,column=1)
        tk.Frame(self.root,bg='#292c31',height=1).pack(fill='x',padx=24)
        foot=tk.Frame(self.root,bg=BG);foot.pack(fill='x',padx=24,pady=(8,10));tk.Label(foot,text=f'v{updater.current_version(BASE)}  •  Локальный режим',bg=BG,fg=MUTED,font=('Segoe UI',9)).pack(side='left');self.button(foot,'Выйти',self.quit).pack(side='right');self.button(foot,'Обновления',self.check_update).pack(side='right',padx=8);self.button(foot,'Свернуть',self.hide).pack(side='right',padx=8);self.entry.focus_set()
    def orb_state(self):
        if self.speaker.busy.is_set():return 'speaking'
        if self.listener.calibrating:return 'armed'
        if self.mic_ready:return 'armed' if self.gate.active() else 'ready'
        return 'loading' if self.mic_on else 'idle'
    def animate_orb(self):
        if self.closing:return
        visible=self.root.state()=='normal' and self.canvas.winfo_ismapped()
        animate=bool(self.cfg.get('animation',True))
        if visible:
            self.orb.draw(self.orb_state(),time.monotonic()-self.anim_origin,self.listener.level,animate=animate)
        self.root.after(42 if visible and animate else 450,self.animate_orb)
    def clear_log(self):
        self.logbox.configure(state='normal');self.logbox.delete('1.0','end');self.logbox.configure(state='disabled')
    def log(self,who,text):
        self.logbox.configure(state='normal');self.logbox.insert('end',who+'\n','you' if who=='Ты' else 'who');self.logbox.insert('end',str(text)+'\n','msg');self.logbox.configure(state='disabled');self.logbox.see('end')
    def reply(self,text,speak=True):
        self.log('Нокс',text)
        if speak and self.voice_var.get(): self.speaker.say(text)
    def persist(self):
        try:save_config(self.cfg)
        except OSError as e:self.log('Система',f'Не удалось сохранить настройки: {e}')
    def change_voice(self):self.cfg['voice']=bool(self.voice_var.get());self.persist()
    def enable_mic(self):
        if self.mic_on:return
        if self.listener.start():
            self.mic_on=True;self.mic_ready=False;self.cfg['mic']=True;self.persist();self.mic_button.configure(text='Выключить микрофон');self.status.configure(text='Подключение…')
        else:self.log('Система','Микрофон ещё отключается. Попробуй через секунду.')
    def disable_mic(self):
        self.listener.stop();self.gate.cancel();self.conversation.clear();self.followup=False;self.mic_on=False;self.mic_ready=False;self.waiting=False;self.cfg['mic']=False;self.persist();self.mic_button.configure(text='Включить микрофон');self.status.configure(text='Микрофон выключен');self.sub.configure(text='Команды доступны с клавиатуры')
    def toggle_mic(self):self.disable_mic() if self.mic_on else self.enable_mic()
    def arm(self):
        if not self.mic_on:self.enable_mic()
        if self.mic_ready:self.gate.arm();self.listener.arm_command();self.status.configure(text='Слушаю команду');self.sub.configure(text='Скажи команду в течение 12 секунд')
        elif self.mic_on:self.waiting=True
    def submit(self):
        text=self.entry.get().strip()
        if text:self.entry.delete(0,'end');self.handle(text)
    def handle(self,text,alternatives=None,guess=''):
        self.log('Ты',text); aliases=tuple(self.cfg['custom_apps']);intent=self.conversation.handle(text,aliases)
        if alternatives is not None and intent.action=='unknown_app':
            proposal=speech_proposal(text,alternatives,guess,aliases)
            if proposal:intent=self.conversation.propose(proposal)
        try:self.execute(intent)
        except Exception as e:self.reply(f'Не получилось: {e}',False)
    def arm_followup(self):
        if self.closing or not self.followup:return
        if not self.mic_on or self.conversation.pending is None or time.monotonic()>=self.conversation.until:
            self.followup=False;return
        if self.speaker.busy.is_set():
            self.root.after(150,self.arm_followup);return
        self.followup=False;self.conversation.until=time.monotonic()+12
        self.gate.arm();self.listener.arm_command()
    def execute(self,intent):
        action,value=intent.action,intent.value
        if action=='greet':self.reply('Привет. Я на связи.')
        elif action=='thanks':self.reply('Обращайся.')
        elif action=='status':self.reply('На связи. Чем помочь?')
        elif action=='identity':self.reply('Я Нокс, твой локальный помощник.')
        elif action=='cancel':self.reply('Хорошо, отменил.')
        elif action=='update':self.check_update()
        elif action.startswith('ask_'):
            prompt={'ask_app':'Что открыть?', 'ask_timer':'На сколько поставить таймер?', 'ask_file':'Как называется файл?', 'ask_web':'Что найти в интернете?', 'ask_youtube':'Что найти на Ютубе?', 'ask_scope':f'Где искать «{value}»: на компьютере, в интернете или на Ютубе?', 'ask_confirm_app':f'Ты имел в виду {APP_NAMES.get(value,value)}? Скажи да или нет.'}[action]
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
            self.reply('Открываю.')
        elif action=='custom_app':open_path(self.cfg['custom_apps'][value]);self.reply('Открываю.')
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
            self.timer_serial+=1;self.timers[self.timer_serial]=(time.monotonic()+seconds,label);self.reply(f'{label}: через {seconds} секунд.')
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
                del self.timers[key];self.root.bell();self.reply(f'{label}: время вышло.');self.show();self.root.after(40,lambda label=label:messagebox.showinfo('Нокс',f'{label}: время вышло.',parent=self.root))
        timer_lines=self.timer_text().splitlines();shown=timer_lines[:2]
        if len(timer_lines)>2:shown.append(f'Ещё таймеров: {len(timer_lines)-2}')
        self.timer_label.configure(text='\n'.join(shown))
        if self.listener.calibrating:
            self.status.configure(text='Обучение имени');self.sub.configure(text='Произнеси «Нокс» и сделай паузу')
        elif self.speaker.busy.is_set():
            self.status.configure(text='Отвечаю');self.sub.configure(text='Распознавание временно на паузе' if self.mic_on else 'Микрофон выключен')
        elif self.mic_ready:
            if self.gate.active():self.status.configure(text='Слушаю команду');self.sub.configure(text='Скажи команду')
            else:self.status.configure(text='Ожидаю «Нокс»');self.sub.configure(text='Распознавание речи на устройстве')
        elif self.mic_on:
            self.status.configure(text='Подключение микрофона…');self.sub.configure(text='Загрузка локальной модели')
        else:
            self.status.configure(text='Микрофон выключен');self.sub.configure(text='Команды доступны с клавиатуры')
        self.root.after(300,self.tick)
    def start_search(self,query):
        if self.searching:self.reply('Уже ищу файл.');return
        self.searching=True;self.reply(f'Ищу «{query}» в документах, загрузках и на рабочем столе.',False)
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
        self.searching=False
        if not results:self.reply('Ничего не нашёл.'+(' Достигнут лимит поиска.' if limited else ''));return
        self.reply(f'Найдено: {len(results)}.'+(' Показана часть результатов.' if limited else ''),False);self.show()
        win=self.window('Результаты поиска',680,350);tk.Label(win,text=query,bg=PANEL,fg=FG,font=('Segoe UI Semibold',14)).pack(anchor='w',padx=16,pady=12)
        lb=tk.Listbox(win,bg=BG,fg=FG,selectbackground='#765d35',font=('Segoe UI',10),relief='flat');lb.pack(fill='both',expand=True,padx=16,pady=4)
        for p in results:lb.insert('end',p)
        def reveal():
            if lb.curselection():
                try:subprocess.Popen(['explorer.exe','/select,',results[lb.curselection()[0]]],shell=False)
                except Exception as e:messagebox.showerror('Нокс',str(e),parent=win)
        self.button(win,'Показать в папке',reveal,True).pack(pady=12)
    def window(self,title,w,h):
        win=tk.Toplevel(self.root);win.title(title);win.geometry(f'{w}x{h}');win.configure(bg=PANEL);return win
    def help_window(self):
        self.show();win=self.window('Команды Нокса',640,465)
        tk.Label(win,text='Что умеет Нокс',font=('Segoe UI Semibold',19),fg=GOLD,bg=PANEL).pack(anchor='w',padx=22,pady=14)
        for title,desc in HELP:
            tk.Label(win,text=title,bg=PANEL,fg=FG,font=('Segoe UI Semibold',11)).pack(anchor='w',padx=22)
            tk.Label(win,text=desc,bg=PANEL,fg=MUTED,font=('Segoe UI',10),wraplength=580,justify='left').pack(anchor='w',padx=22,pady=(0,8))
    def settings(self):
        win=self.window('Настройки Нокса',640,540);tk.Label(win,text='Свои программы и игры',font=('Segoe UI Semibold',17),bg=PANEL,fg=GOLD).pack(anchor='w',padx=18,pady=(16,8))
        tk.Label(win,text='Привяжи фразу к .exe, .lnk или .url. Например: «Открой ведьмака».',fg=MUTED,bg=PANEL,wraplength=570,justify='left').pack(anchor='w',padx=18)
        lb=tk.Listbox(win,bg=BG,fg=FG,relief='flat',font=('Segoe UI',10),selectbackground='#765d35');lb.pack(fill='both',expand=True,padx=18,pady=10)
        def refresh():
            lb.delete(0,'end')
            for k,v in self.cfg['custom_apps'].items():lb.insert('end',f'{k}  →  {v}')
        def add():
            name=simpledialog.askstring('Команда','Название программы или игры (например: ведьмака):',parent=win)
            if not name or not normalize(name):return
            name=normalize(name)
            path=filedialog.askopenfilename(parent=win,title='Выбери программу или ярлык',filetypes=[('Программы и ярлыки','*.exe *.lnk *.url'),('Все файлы','*.*')])
            if not path:return
            if Path(path).suffix.lower() not in ('.exe','.lnk','.url'):messagebox.showerror('Нокс','Выбери .exe, .lnk или .url.',parent=win);return
            self.cfg['custom_apps'][name]=path;self.persist();refresh()
        def remove():
            if lb.curselection():del self.cfg['custom_apps'][list(self.cfg['custom_apps'])[lb.curselection()[0]]];self.persist();refresh()
        row=tk.Frame(win,bg=PANEL);row.pack(fill='x',padx=18);self.button(row,'Добавить',add,True).pack(side='left');self.button(row,'Удалить',remove).pack(side='left',padx=8)
        auto=tk.BooleanVar(value=bool(self.cfg['autostart']))
        def start_setting():
            try:
                p=Path(os.environ['APPDATA'])/'Microsoft'/'Windows'/'Start Menu'/'Programs'/'Startup'/'Nox-start.cmd'
                if auto.get():
                    p.parent.mkdir(parents=True,exist_ok=True)
                    # Start using the current path. Moving the folder requires re-enabling startup.
                    command=f'@echo off\r\nstart "" "{sys.executable}" "{BASE/"nox.py"}" --minimized\r\n'
                    p.write_text(command,encoding='mbcs')
                else:p.unlink(missing_ok=True)
                self.cfg['autostart']=bool(auto.get());self.persist()
            except Exception as e:auto.set(bool(self.cfg['autostart']));messagebox.showerror('Нокс',str(e),parent=win)
        tk.Checkbutton(win,text='Запускать Нокса при входе в Windows (свёрнутым)',variable=auto,command=start_setting,bg=PANEL,fg=FG,activebackground=PANEL,activeforeground=FG,selectcolor=BG,font=('Segoe UI',10)).pack(anchor='w',padx=15,pady=14)
        animation=tk.BooleanVar(value=bool(self.cfg.get('animation',True)))
        def animation_setting():self.cfg['animation']=bool(animation.get());self.persist()
        tk.Checkbutton(win,text='Анимация цифрового ядра',variable=animation,command=animation_setting,bg=PANEL,fg=FG,activebackground=PANEL,activeforeground=FG,selectcolor=BG,font=('Segoe UI',10)).pack(anchor='w',padx=15,pady=(0,8))
        tools=tk.Frame(win,bg=PANEL);tools.pack(fill='x',padx=18,pady=(0,8))
        def train():
            win.destroy();self.gate.cancel();self.listener.request_calibration();self.log('Система','Обучение имени. Скажи «Нокс» три раза, каждый раз дожидаясь сообщения о принятом образце.');
            if not self.mic_on:self.enable_mic()
        self.button(tools,'Обучить имя «Нокс»',train,True).pack(side='left')
        self.button(tools,'Голос Нокса',self.voice_settings).pack(side='left',padx=8)
        self.button(win,'Открыть папку данных',lambda:open_path(DATA)).pack(anchor='w',padx=18,pady=(0,12));refresh()
    def voice_settings(self):
        win=self.window('Голос Нокса',550,330)
        tk.Label(win,text='Голос Нокса',bg=PANEL,fg=GOLD,font=('Segoe UI Semibold',19)).pack(anchor='w',padx=22,pady=(20,6))
        tk.Label(win,text='Русский нейроголос Piper. Загружается только выбранная модель; затем голос работает без интернета.',bg=PANEL,fg=MUTED,wraplength=500,justify='left').pack(anchor='w',padx=22,pady=(0,12))
        options={entry[0]:key for key,entry in voices.VOICES.items()}
        selected=tk.StringVar(value=voices.VOICES[self.cfg['voice_id']][0])
        combo=ttk.Combobox(win,state='readonly',values=list(options),textvariable=selected,font=('Segoe UI',11))
        combo.pack(fill='x',padx=22,ipady=5)
        status=tk.Label(win,bg=PANEL,fg=MUTED,wraplength=500,justify='left')
        status.pack(anchor='w',padx=22,pady=10)
        def voice_id():return options[selected.get()]
        def refresh(*_):
            if not win.winfo_exists():return
            v=voice_id()
            status.configure(text=('Выбран сейчас. ' if self.cfg['voice_id']==v else '')+('Уже загружен.' if voices.installed(v) else 'Потребуется загрузка около 63 МБ.'))
        self.voice_refresh=refresh
        combo.bind('<<ComboboxSelected>>',refresh);refresh()
        row=tk.Frame(win,bg=PANEL);row.pack(fill='x',padx=22,pady=6)
        self.button(row,'Послушать образец',lambda:webbrowser.open(voices.sample_url(voice_id()))).pack(side='left')
        def choose():
            v=voice_id()
            if self.voice_downloading:self.log('Система','Уже загружаю другой голос.');return
            if voices.installed(v):self.activate_voice(v);refresh();return
            if not messagebox.askyesno('Загрузка голоса',f'Загрузить голос «{voices.VOICES[v][0]}» (около 63 МБ)?',parent=win):return
            self.voice_downloading=True;status.configure(text='Загрузка… Подожди сообщения в диалоге.')
            self.log('Система','Загружаю голос: '+voices.VOICES[v][0])
            def work():
                last=[0]
                def progress(done,total):
                    step=done//5_000_000
                    if step!=last[0]:last[0]=step;self.events.put(('voice_progress',(done,total)))
                try:voices.install_voice(v,progress);self.events.put(('voice_downloaded',v))
                except Exception as e:self.events.put(('voice_download_error',str(e)))
            threading.Thread(target=work,daemon=True,name='voice-download').start()
        self.button(row,'Использовать',choose,True).pack(side='left',padx=8)
        self.button(win,'Проверить текущий голос',lambda:self.speaker.say('Я Нокс. Все системы в норме. Чем могу помочь?')).pack(anchor='w',padx=22,pady=(8,0))
    def activate_voice(self,voice_id):
        self.cfg['voice_id']=voice_id;self.speaker.select(voice_id)
        self.voice_var.set(True);self.change_voice()
        self.reply('Я Нокс. Все системы в норме. Чем могу помочь?')
    def check_update(self):
        if self.updating:
            self.log('Система','Проверка или загрузка обновления уже идёт.');return
        self.updating=True;self.log('Система','Проверяю обновления на GitHub…')
        def work():
            try:self.events.put(('update_offer',updater.check(BASE)))
            except Exception as e:self.events.put(('update_error',str(e)))
        threading.Thread(target=work,daemon=True,name='update-check').start()
    def offer_update(self,offer):
        if offer is None:
            self.updating=False;self.log('Система','Установлена последняя версия Нокса.');self.show()
            messagebox.showinfo('Обновления','Установлена последняя версия.',parent=self.root);return
        self.show()
        notes=offer[2]['notes'];version=offer[2]['version']
        if not messagebox.askyesno('Обновление Нокса',f'Доступна версия {version}.\n\n{notes}\n\nСкачать и перезапустить Нокса? Активные таймеры будут остановлены, настройки сохранятся.',parent=self.root):
            self.updating=False;return
        self.log('Система','Загружаю и проверяю файлы обновления…')
        def work():
            try:self.events.put(('update_staged',updater.stage(BASE,offer)))
            except Exception as e:self.events.put(('update_error',str(e)))
        threading.Thread(target=work,daemon=True,name='update-download').start()
    def setup_tray(self):
        if os.name!='nt':return
        def run():
            try:
                import pystray
                from PIL import Image,ImageDraw
                im=Image.new('RGBA',(64,64),BG);d=ImageDraw.Draw(im);d.ellipse((8,8,56,56),outline=GOLD,width=4);d.ellipse((30,2,63,34),fill=BG);d.ellipse((46,9,54,17),fill='#ffe3a2')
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
        self.closing=True;self.listener.stop();self.speaker.close();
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
                    self.gate.arm();self.status.configure(text='Слушаю команду');self.root.bell()
                elif k=='calibration_step':
                    self.log('Система',f'Принято {payload}/3. '+('Повтори «Нокс».' if payload<3 else 'Сравниваю образцы…'))
                elif k=='calibration_retry':self.log('Система',payload)
                elif k=='calibration_failed':self.log('Система',payload)
                elif k=='calibration_done':
                    self.cfg['wake_profile']=payload;self.persist();self.log('Система','Имя обучено. Скажи «Нокс», дождись сигнала, затем произнеси команду.');self.root.bell()
                elif k=='heard':
                    if self.speaker.busy.is_set() or self.listener.calibrating:continue
                    text,alternatives,guess=payload
                    mode,cmd=self.gate.accept(text)
                    if mode=='armed':self.listener.arm_command();self.status.configure(text='Слушаю команду');self.root.bell()
                    elif mode=='command':self.listener.disarm_command();self.handle(cmd,alternatives,guess)
                elif k=='mic_error':self.log('Система','Микрофон: '+payload);self.disable_mic()
                elif k=='mic_stopped':self.disable_mic()
            elif k=='voice_progress':
                done,total=v;self.log('Система',f'Голос: загружено {done//1_000_000} МБ'+(f' из {total//1_000_000} МБ' if total else ''))
            elif k=='voice_downloaded':
                self.voice_downloading=False;self.activate_voice(v)
                if self.voice_refresh:self.voice_refresh()
            elif k=='voice_download_error':
                self.voice_downloading=False;self.log('Система','Голос не загружен: '+v);self.show()
                if self.voice_refresh:self.voice_refresh()
            elif k=='voice_ready':self.log('Система','Голос: '+v)
            elif k=='voice_error':self.log('Система',v);self.voice_var.set(False);self.change_voice()
            elif k=='search_result':self.results(*v)
            elif k=='update_offer':self.offer_update(v)
            elif k=='update_error':
                self.updating=False;self.log('Система','Обновление не удалось: '+v);self.show()
                messagebox.showerror('Обновления','Не удалось получить обновление. Нокс остаётся установленным.\n'+v,parent=self.root)
            elif k=='update_staged':
                try:updater.launch(BASE,v,os.getpid())
                except Exception as e:self.updating=False;messagebox.showerror('Обновления',str(e),parent=self.root)
                else:self.quit();return
            elif k=='show':self.show()
            elif k=='toggle_mic':self.toggle_mic()
            elif k=='exit':self.quit();return
            elif k=='tray_ready':self.tray_ready=True
            elif k=='tray_error':self.tray_ready=False;self.log('Система','Значок трея недоступен. Окно можно свернуть обычным способом.')
        self.root.after(70,self.poll)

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
        root=tk.Tk();NoxApp(root);root.mainloop()
    finally: kernel.CloseHandle(mutex)
if __name__=='__main__':
    try:main()
    except Exception:
        DATA.mkdir(parents=True,exist_ok=True);(DATA/'error.log').write_text(traceback.format_exc(),encoding='utf-8');raise
