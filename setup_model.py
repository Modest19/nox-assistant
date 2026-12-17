"""Fetch only the published Russian Vosk model, once, at explicit install time."""
from pathlib import Path
import shutil, tempfile, urllib.request, zipfile
BASE=Path(__file__).resolve().parent
NAME='vosk-model-small-ru-0.22'
ROOT=BASE/'models'
MODEL=ROOT/NAME
URL=f'https://alphacephei.com/vosk/models/{NAME}.zip'

def main():
    if (MODEL/'am'/'final.mdl').is_file() and (MODEL/'conf'/'model.conf').is_file():
        print('Russian speech model already installed.'); return
    ROOT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT) as td:
        temp=Path(td); archive=temp/'model.zip'
        print(f'Downloading Russian speech model (~45 MB) from {URL} ...',flush=True)
        with urllib.request.urlopen(URL,timeout=60) as res, archive.open('wb') as out:
            shutil.copyfileobj(res,out)
        with zipfile.ZipFile(archive) as z:
            for i in z.infolist():
                path=(temp/i.filename).resolve()
                if not path.is_relative_to(temp.resolve()): raise RuntimeError('Unsafe archive entry')
            z.extractall(temp)
        candidate=temp/NAME
        if not (candidate/'am'/'final.mdl').is_file() or not (candidate/'conf'/'model.conf').is_file():
            raise RuntimeError('Unexpected model layout')
        if MODEL.exists():
            # Never silently remove a user's existing model.
            raise RuntimeError(f'Model directory incomplete: {MODEL}. Rename it and retry.')
        candidate.rename(MODEL)
    print('Russian speech model ready.')
if __name__=='__main__': main()

# The optional second-pass recognizer uses local inference, not an online speech API.
WHISPER_SIZE='base'
WHISPER_ROOT=ROOT/'whisper-cache'

def prepare_whisper(report=lambda _:None):
    """Install only into Nox's virtualenv and load the public multilingual model."""
    import os, sys, subprocess, importlib, importlib.util
    os.environ.setdefault('HF_HUB_DISABLE_TELEMETRY','1')
    os.environ.setdefault('HF_HUB_DISABLE_IMPLICIT_TOKEN','1')
    if importlib.util.find_spec('faster_whisper') is None:
        if sys.prefix==sys.base_prefix:raise RuntimeError('Для автоустановки нужна виртуальная среда Нокса.')
        report('Установка распознавания Whisper…')
        python=Path(sys.executable)
        if os.name=='nt' and python.name.lower()=='pythonw.exe':python=python.with_name('python.exe')
        opts={'creationflags':getattr(subprocess,'CREATE_NO_WINDOW',0)} if os.name=='nt' else {}
        result=subprocess.run([str(python),'-m','pip','--isolated','install','--disable-pip-version-check','--no-input','--index-url','https://pypi.org/simple','faster-whisper==1.2.1'],
            stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=600,**opts)
        if result.returncode:raise RuntimeError('Не удалось установить Whisper. Проверь интернет и свободное место.')
        importlib.invalidate_caches()
    from faster_whisper import WhisperModel
    WHISPER_ROOT.mkdir(parents=True,exist_ok=True)
    # Try the cached model first; network is only used to fetch missing model files.
    report('Загрузка русского распознавания Whisper (~148 МБ)…')
    args=dict(device='cpu',compute_type='int8',cpu_threads=2,num_workers=1,download_root=str(WHISPER_ROOT))
    try:model=WhisperModel(WHISPER_SIZE,local_files_only=True,**args)
    except Exception:model=WhisperModel(WHISPER_SIZE,**args)
    return WhisperRefiner(model)

class WhisperRefiner:
    def __init__(self,model):self.model=model

    def transcribe(self,pcm,rate):
        import numpy as np
        samples=np.frombuffer(pcm,dtype=np.int16).astype(np.float32)/32768
        frame=max(1,int(rate*.02));n=len(samples)//frame
        if n<6:return ''
        # Trim long leading/trailing silence; keep 200 ms around the voiced signal.
        power=np.sqrt(np.mean(samples[:n*frame].reshape(n,frame)**2,axis=1))
        threshold=max(.003,min(.025,float(np.max(power))*.075))
        voiced=np.flatnonzero(power>threshold)
        if len(voiced)<4:return ''
        a=max(0,(int(voiced[0])-10)*frame);b=min(len(samples),(int(voiced[-1])+11)*frame)
        samples=samples[a:b]
        if rate!=16000:
            count=int(len(samples)*16000/rate)
            samples=np.interp(np.arange(count)*rate/16000,np.arange(len(samples)),samples).astype(np.float32)
        if len(samples)<2000:return ''
        segments,_=self.model.transcribe(samples,language='ru',beam_size=3,temperature=0.0,
            condition_on_previous_text=False,without_timestamps=True,vad_filter=False,
            no_speech_threshold=.6,log_prob_threshold=-1.0,compression_ratio_threshold=2.4)
        parts=[]
        for seg in segments:
            if seg.no_speech_prob>.6 or seg.avg_logprob<-1.0 or seg.compression_ratio>2.4:continue
            parts.append(seg.text.strip())
        return ' '.join(x for x in parts if x).strip()
