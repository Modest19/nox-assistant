"""User-confirmed application updates from the public Nox GitHub repository.

Only known program paths are replaceable; user data, models and virtualenv are
never downloaded or removed. GitHub HTTPS transport is the trust boundary.
"""
from pathlib import Path
import hashlib, json, os, re, shutil, subprocess, sys, tempfile, time
from urllib.request import Request, urlopen

REPO = "Modest19/nox-assistant"
API = f"https://api.github.com/repos/{REPO}/commits/main"
RAW = f"https://raw.githubusercontent.com/{REPO}"
FILES = frozenset({"core.py","nox.py","orb.py","wake.py","updater.py","build_orb.py",
                  "setup_model.py","setup_voice.py","requirements.txt","install.cmd",
                  "start.cmd","README.md"})
LIMIT = 2_000_000

def digest(data):
    return hashlib.sha256(data).hexdigest()

def version_key(v):
    if not isinstance(v,str) or not re.fullmatch(r"\d{1,5}\.\d{1,5}\.\d{1,5}",v):
        raise ValueError("Некорректная версия обновления.")
    return tuple(map(int,v.split(".")))

def download(url,limit=LIMIT):
    req=Request(url,headers={"User-Agent":"Nox-local-updater","Accept":"application/json"} if url==API else {"User-Agent":"Nox-local-updater"})
    with urlopen(req,timeout=15) as result:
        if result.geturl().split("/")[2] not in ("api.github.com","raw.githubusercontent.com"):
            raise ValueError("Неожиданный адрес обновления.")
        data=result.read(limit+1)
    if len(data)>limit:raise ValueError("Файл обновления слишком большой.")
    return data

def parse_manifest(data):
    m=json.loads(data)
    if not isinstance(m,dict) or m.get("schema")!=1:raise ValueError("Неподдерживаемый манифест.")
    version_key(m["version"])
    files=m.get("files")
    if not isinstance(files,dict) or set(files)!=FILES:raise ValueError("Неподдерживаемый список файлов.")
    if any(not isinstance(x,str) or not re.fullmatch(r"[a-f0-9]{64}",x) for x in files.values()):
        raise ValueError("Некорректные контрольные суммы.")
    if not isinstance(m.get("notes"),str) or len(m["notes"])>3000:raise ValueError("Некорректное описание.")
    return m

def current_version(base):
    try:return parse_manifest((base/"version.json").read_bytes())["version"]
    except (OSError,ValueError,KeyError,TypeError):return "0.4.0"

def check(base):
    commit=json.loads(download(API,500_000))["sha"]
    if not re.fullmatch(r"[a-f0-9]{40}",commit):raise ValueError("Некорректный идентификатор GitHub.")
    raw=download(f"{RAW}/{commit}/version.json",80_000)
    m=parse_manifest(raw)
    if version_key(m["version"])<=version_key(current_version(base)):return None
    return commit,raw,m

def stage(base,offer):
    commit,raw,m=offer
    if not re.fullmatch(r"[a-f0-9]{40}",commit) or parse_manifest(raw)!=m:raise ValueError("Некорректное обновление.")
    directory=Path(tempfile.mkdtemp(prefix=".nox-update-",dir=base))
    try:
        for name,expected in m["files"].items():
            p=base/name
            # Reuse unchanged exact program files; download only the differences.
            data=p.read_bytes() if p.is_file() and not p.is_symlink() else b""
            if digest(data)!=expected:data=download(f"{RAW}/{commit}/{name}")
            if digest(data)!=expected:raise ValueError(f"Контрольная сумма не совпадает: {name}")
            if name.endswith(".py"):compile(data,name,"exec")
            (directory/name).write_bytes(data)
        (directory/"version.json").write_bytes(raw)
        shutil.copyfile(Path(__file__),directory/"runner.py")
        return directory
    except BaseException:
        shutil.rmtree(directory,ignore_errors=True)
        raise

def launch(base,directory,parent):
    python=Path(sys.executable).with_name("python.exe") if os.name=="nt" else Path(sys.executable)
    return subprocess.Popen([str(python),str(directory/"runner.py"),"--apply",str(base),str(directory),str(parent)],
                            cwd=base,creationflags=getattr(subprocess,"CREATE_NEW_CONSOLE",0))

def wait_parent(pid):
    if os.name=="nt":
        import ctypes
        from ctypes import wintypes
        k=ctypes.WinDLL("kernel32",use_last_error=True)
        k.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];k.OpenProcess.restype=wintypes.HANDLE
        k.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD];k.WaitForSingleObject.restype=wintypes.DWORD
        k.CloseHandle.argtypes=[wintypes.HANDLE]
        h=k.OpenProcess(0x00100000,False,pid)
        if not h:
            if ctypes.get_last_error()==87:return
            raise OSError("Не удалось дождаться завершения Нокса.")
        try:
            if k.WaitForSingleObject(h,30000)!=0:raise TimeoutError("Нокс не завершился.")
        finally:k.CloseHandle(h)
    else:
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            try:os.kill(pid,0)
            except ProcessLookupError:return
            time.sleep(.2)
        raise TimeoutError("Nox did not exit.")

def apply(base,directory,run_setup=True):
    # All staged files are checked before touching the installation.
    raw=(directory/"version.json").read_bytes();m=parse_manifest(raw)
    if version_key(m["version"])<=version_key(current_version(base)):raise ValueError("Версия не новее установленной.")
    for name,expected in m["files"].items():
        data=(directory/name).read_bytes()
        if digest(data)!=expected:raise ValueError(f"Повреждён файл {name}.")
        if name.endswith(".py"):compile(data,name,"exec")
    changed=[n for n,h in m["files"].items() if not (base/n).is_file() or digest((base/n).read_bytes())!=h]
    changed.append("version.json")
    atlas=base/"assets"/"orb-atlas.png"
    rebuild=run_setup and ("build_orb.py" in changed or not atlas.exists())
    backup=Path(tempfile.mkdtemp(prefix=".nox-backup-",dir=base))
    replace_names=changed+(["assets/orb-atlas.png"] if rebuild else [])
    for name in replace_names:
        dest=base/name
        if dest.is_symlink() or any(p.is_symlink() for p in dest.parents if p!=base.parent):raise ValueError("Небезопасный путь установки.")
        if dest.exists():
            b=backup/name;b.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(dest,b)
    # Backups stay on disk; program files roll back if setup fails.
    try:
        for name in changed:
            dest=base/name;tmp=base/(name+".nox-tmp");shutil.copyfile(directory/name,tmp);os.replace(tmp,dest)
        if run_setup:
            def run(args):subprocess.run([sys.executable,*args],cwd=base,check=True)
            if "requirements.txt" in changed:run(["-m","pip","install","-r","requirements.txt"])
            if "setup_model.py" in changed:run(["setup_model.py"])
            if "setup_voice.py" in changed:run(["setup_voice.py"])
            if rebuild:run(["build_orb.py"])
    except BaseException:
        for name in replace_names:
            dest=base/name;b=backup/name
            if b.is_file():
                dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(b,dest)
            else:dest.unlink(missing_ok=True)
        raise
    return backup

def restart(base):
    python=Path(sys.executable).with_name("pythonw.exe") if os.name=="nt" else Path(sys.executable)
    subprocess.Popen([str(python),str(base/"nox.py")],cwd=base)

if __name__=="__main__":
    if len(sys.argv)==5 and sys.argv[1]=="--apply":
        base,directory=Path(sys.argv[2]).resolve(),Path(sys.argv[3]).resolve()
        try:
            wait_parent(int(sys.argv[4]));backup=apply(base,directory)
            print(f"Готово. Версия {current_version(base)}. Резервная копия: {backup}",flush=True)
            restart(base);shutil.rmtree(directory,ignore_errors=True)
        except Exception as exc:
            print(f"Ошибка обновления: {exc}\nРезервная копия сохранена, если замена началась. Запусти start.cmd.",flush=True)
            input("Enter — закрыть окно.")
            sys.exit(1)
    else:
        print("Используй кнопку проверки обновлений в Ноксе.")
