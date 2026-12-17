"""Install one selected local Piper voice; no voice packs are downloaded automatically."""
from pathlib import Path
import hashlib, json, os, sys, tempfile, urllib.request

BASE=Path(__file__).resolve().parent
ROOT=BASE/'models'/'voice'
# Official model revisions and published SHA-256 values.
VOICES={
    'dmitri':('Дмитрий · мужской','2f358b6a560e3a913ebf509b2f3344f20b367f94','9ed9941bac7373f2ec1be36627e0e71a349a59ca5522d4363fd50701db05193a'),
    'denis':('Денис · мужской','cf910fb59f1d79ab3b625a63993a108751c6c25d','879bc365cb14d1380e3f5ed6044162ccf54c99f6161871569b7f830aec3ce841'),
    'ruslan':('Руслан · мужской','3aa81dc90fa03bbac332095ba85e1f705d495d13','0e1ca670683224328d07a6b28d45295dd00de18f50d4b94b62882b8e39681ffa'),
    'igm3804':('Igm3804 · мужской','affecdceb9b2ff3e5e2f7bfdfe1461b7a617bcc0','083551f346303f76872eb5f1d324683ee6aa4e948f6cc28526a6c35aa60abb63'),
    'sushkov-v4':('Sushkov V4 · мужской','affecdceb9b2ff3e5e2f7bfdfe1461b7a617bcc0','5f0a226b4069a7c70fcbc01db9eb24ae5a791915e5d4b4e0af610d4c2e76e9b6'),
    'dict':('Dict · мужской','affecdceb9b2ff3e5e2f7bfdfe1461b7a617bcc0','86913b1f9a78a99175189bbcf04b0b999e280fb7655b5b45e809fd609679e3a2'),
    'pvo240':('Pvo240 · мужской','affecdceb9b2ff3e5e2f7bfdfe1461b7a617bcc0','b35a9b2f38315d963b9905af0c471c40c78891c7bffc0cab8c9656cdb377f74f'),
    'nara426':('Nara426 · мужской','affecdceb9b2ff3e5e2f7bfdfe1461b7a617bcc0','a312f04cab83449fad0b92a8ec4b50271be264dc28568f34a58a86431b691a09'),
    'puriso':('Puriso · личное некоммерческое использование','4f826cf39157118a2854f0b825917c1f83a342e7','7297a037d662068bcd23008df83455a6590891f8538a43dbddd6030592b75f95'),
}
COMMUNITY_FILES={
    'igm3804':'ru_RU-igm3804-medium.onnx',
    'sushkov-v4':'ru_RU-sushkov_v4-medium.onnx',
    'dict':'ru_RU-dict-medium_epoch3874.onnx',
    'pvo240':'ru_RU-pvo240-medium.onnx',
    'nara426':'ru_RU-nara426-medium.onnx',
}
DEFAULT_VOICE='dmitri'
MAX_MODEL=80_000_000

def model_path(voice):
    if voice not in VOICES:raise ValueError('Неизвестный голос')
    return ROOT/f'ru_RU-{voice}-medium.onnx'

def config_path(voice):
    return Path(str(model_path(voice))+'.json')

def config_valid(path):
    try:
        if path.stat().st_size>100_000:return False
        data=json.loads(path.read_text(encoding='utf-8'))
        return isinstance(data,dict) and 'audio' in data and 'phoneme_id_map' in data
    except (OSError,ValueError):return False

def installed(voice):
    try:return 10_000_000<=model_path(voice).stat().st_size<=MAX_MODEL and config_valid(config_path(voice))
    except (OSError,ValueError):return False

def model_valid(voice,path):
    try:
        if not 10_000_000<=path.stat().st_size<=MAX_MODEL:return False
        sha=hashlib.sha256()
        with path.open('rb') as f:
            for b in iter(lambda:f.read(1024*1024),b''):sha.update(b)
        return sha.hexdigest()==VOICES[voice][2]
    except OSError:return False

def sample_url(voice):
    if voice not in VOICES:raise ValueError('Неизвестный голос')
    return f'https://piperhub.org/model/{voice}-russian-ru-medium/'

def model_url(voice):
    if voice not in VOICES:raise ValueError('Неизвестный голос')
    rev=VOICES[voice][1]
    if voice in COMMUNITY_FILES:return f'https://huggingface.co/rraaww/ru_piper/resolve/{rev}/{COMMUNITY_FILES[voice]}'
    if voice=='puriso':return f'https://huggingface.co/dhammagift/piper-ru-puriso/resolve/{rev}/ru_puriso2-medium.onnx'
    return f'https://huggingface.co/rhasspy/piper-voices/resolve/{rev}/ru/ru_RU/{voice}/medium/ru_RU-{voice}-medium.onnx'

def install_voice(voice,progress=lambda done,total:None):
    if voice not in VOICES:raise ValueError('Неизвестный голос')
    ROOT.mkdir(parents=True,exist_ok=True)
    model=model_path(voice);config=config_path(voice)
    if model_valid(voice,model) and config_valid(config):return model
    url=model_url(voice)
    # Do not touch the previous active voice while fetching a different one.
    with tempfile.TemporaryDirectory(prefix='.voice-download-',dir=ROOT) as td:
        tmp=Path(td)
        for dest,limit in ((model,MAX_MODEL),(config,100_000)):
            if dest==model and model_valid(voice,dest):continue
            p=tmp/dest.name
            with urllib.request.urlopen(urllib.request.Request(url if dest==model else url+'.json',headers={'User-Agent':'Nox-voice-installer'}),timeout=75) as r,p.open('wb') as w:
                total=int(r.headers.get('Content-Length') or 0);done=0
                if total>limit:raise ValueError('Файл голоса слишком большой.')
                while True:
                    chunk=r.read(128*1024)
                    if not chunk:break
                    done+=len(chunk)
                    if done>limit:raise ValueError('Файл голоса слишком большой.')
                    w.write(chunk)
                    if dest==model:progress(done,total)
            if dest==model and not model_valid(voice,p):raise ValueError('Контрольная сумма модели голоса не совпала.')
            if dest==config and not config_valid(p):raise ValueError('Некорректная конфигурация голоса.')
        # Commit only after both required files have been validated.
        for dest in (model,config):
            p=tmp/dest.name
            if p.exists():os.replace(p,dest)
    return model

if __name__=='__main__':
    # Existing 0.4.0 updater invokes this script after a source-only update.
    # No extra model should be downloaded in that case.
    if '--install' in sys.argv:
        voice=next((v for v in VOICES if installed(v)),DEFAULT_VOICE)
        if not installed(voice):install_voice(voice,lambda done,total:None)
        print('Local voice ready:',voice)
    else:print('Voice selection is available in Nox settings.')
