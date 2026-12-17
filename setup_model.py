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
