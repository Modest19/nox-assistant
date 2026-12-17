"""Download the explicitly selected Piper Russian male voice at installation time."""
from pathlib import Path
import hashlib, json, shutil, urllib.request
BASE=Path(__file__).resolve().parent
ROOT=BASE/'models'/'voice'
NAME='ru_RU-dmitri-medium.onnx'
URL='https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU/dmitri/medium/'

def fetch(name,validator):
    dest=ROOT/name;part=ROOT/(name+'.part')
    if dest.exists() and validator(dest):return
    print('Downloading:',name,flush=True)
    try:
        with urllib.request.urlopen(URL+name,timeout=90) as r,part.open('wb') as w:shutil.copyfileobj(r,w)
        if not validator(part):raise RuntimeError('Voice download incomplete or invalid: '+name)
        part.replace(dest)
    finally:part.unlink(missing_ok=True)

def model_valid(path):
    # Released model size is 63.2 MB. ONNX is verified via the pinned published SHA256.
    sha=hashlib.sha256()
    if path.stat().st_size!=63221984:return False
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):sha.update(b)
    return sha.hexdigest()=='9ed9941bac7373f2ec1be36627e0e71a349a59ca5522d4363fd50701db05193a'

def config_valid(path):
    try:
        data=json.loads(path.read_text(encoding='utf-8'));return isinstance(data,dict) and 'audio' in data and 'phoneme_id_map' in data
    except (OSError,ValueError):return False
if __name__=='__main__':
    ROOT.mkdir(parents=True,exist_ok=True)
    fetch(NAME,model_valid);fetch(NAME+'.json',config_valid);print('Male voice (Dmitri) ready.')
