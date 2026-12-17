"""Pure command routing. New intents can be added here without changing the UI."""
from dataclasses import dataclass
import re
from difflib import SequenceMatcher
import time
import ast, operator, math

@dataclass(frozen=True)
class Intent:
    action: str
    value: str | int | tuple | None = None

WAKE_ALIASES = {'нокс', 'ногс', 'nox', 'нокc', 'нокcа', 'нокса', 'ноксик', 'нок', 'нокс с', 'но кс', 'нок с', 'ног с'}

def normalize(text: str) -> str:
    return ' '.join(text.lower().replace('ё', 'е').strip().split())

def strip_wake(text: str):
    s = normalize(text).strip(' ,.!?')
    if not s:
        return False, ''
    for name in sorted(WAKE_ALIASES,key=len,reverse=True):
        match=re.match(r'^'+re.escape(name)+r'(?=$|[ ,.:!?])',s)
        if match:return True,s[match.end():].strip(' ,.:!?')
    return False, s

NUMBERS = {'ноль':0,'один':1,'одна':1,'одну':1,'два':2,'две':2,'три':3,'четыре':4,'пять':5,'шесть':6,'семь':7,'восемь':8,'девять':9,'десять':10,'одиннадцать':11,'двенадцать':12,'тринадцать':13,'четырнадцать':14,'пятнадцать':15,'шестнадцать':16,'семнадцать':17,'восемнадцать':18,'девятнадцать':19,'двадцать':20,'тридцать':30,'сорок':40,'пятьдесят':50,'шестьдесят':60,'семьдесят':70,'восемьдесят':80,'девяносто':90,'сто':100,'полторы':1.5,'полтора':1.5,'пол':0.5}

def parse_duration(s):
    # Compound durations: два часа тридцать минут, 5 минут, пол минуты.
    s = normalize(s)
    num_words='|'.join(sorted(NUMBERS,key=len,reverse=True))
    part=re.compile(rf'(?:(\d+(?:[.,]\d+)?)|((?:{num_words})(?:\s+(?:{num_words})){{0,3}}))\s+(секунд\w*|минут\w*|час\w*)\b')
    total=0.0
    pos=0
    while pos < len(s):
        match=part.match(s,pos)
        if not match: return None
        number, words, unit=match.groups()
        n=float(number.replace(',','.')) if number else sum(NUMBERS[w] for w in words.split())
        total+=n*(3600 if unit.startswith('час') else 60 if unit.startswith('минут') else 1)
        pos=match.end()
        while pos<len(s) and s[pos].isspace(): pos+=1
    if not 1<=total<=86400: return None
    return int(total)

APP_ALIASES = {
    'калькулятор':'calculator', 'блокнот':'notepad', 'проводник':'explorer',
    'браузер':'browser', 'настройки':'settings', 'диспетчер задач':'taskmgr',
    'папку загрузок':'downloads', 'загрузки':'downloads', 'документы':'documents',
    'ютуб':'youtube', 'youtube':'youtube', 'ютюб':'youtube', 'ютьюб':'youtube', 'ю туб':'youtube', 'ю тьюб':'youtube', 'ютубчик':'youtube', 'гугл':'google', 'google':'google',
    'рабочий стол':'desktop', 'рисование':'paint', 'паинт':'paint',
}

def _legacy_route(raw, custom_aliases=()):
    _, s = strip_wake(raw)
    s = normalize(s).strip(' ,.!?')
    s = re.sub(r'^(?:пожалуйста\s+|можешь\s+)', '', s)
    s = re.sub(r'\s+пожалуйста$', '', s)
    if not s: return Intent('empty')
    if APP_ALIASES.get(s) in ('youtube','google'): return Intent('app',APP_ALIASES[s])
    if s in ('привет', 'здравствуй', 'здравствуйте', 'здорово', 'здарова', 'здорово брат', 'здаров', 'дарова', 'дарова брат', 'даров', 'здоров', 'здравия', 'хай', 'хеллоу', 'доброе утро', 'добрый день', 'добрый вечер'):
        return Intent('greet')
    if s in ('что ты умеешь', 'помощь', 'покажи команды', 'список команд', 'команды'):
        return Intent('help')
    if s in ('который час','сколько времени','какое время','скажи время','время','сколько сейчас времени','сколько сейчас'):
        return Intent('time')
    if s in ('дата','какое сегодня число','какая сегодня дата','какой сегодня день','скажи дату','что сегодня за день'):
        return Intent('date')
    if s in ('заряд','батарея','сколько заряда','сколько осталось заряда','какой заряд батареи','уровень заряда','заряд батареи','сколько процентов батареи'):
        return Intent('battery')
    if s in ('громче','сделай громче','увеличь громкость','прибавь громкость','подними громкость'):
        return Intent('media','volume_up')
    if s in ('тише','сделай тише','уменьши громкость','убавь громкость','понизь громкость'):
        return Intent('media','volume_down')
    if s in ('выключи звук','отключи звук','без звука','переключи звук','включи звук','mute'):
        return Intent('media','mute_toggle' if s in ('переключи звук','mute') else 'unmute' if s=='включи звук' else 'mute')
    if s in ('пауза','поставь на паузу','продолжи музыку','воспроизведение','продолжи воспроизведение','пауза музыка','играй','воспроизведи'):
        return Intent('media','play_pause')
    if s in ('следующий трек','следующая песня','переключи трек','следующая композиция'):
        return Intent('media','next')
    if s in ('предыдущий трек','предыдущая песня','назад трек','предыдущая композиция'):
        return Intent('media','previous')
    if s in ('сделай скриншот','снимок экрана','сделай снимок экрана','скриншот'):
        return Intent('screenshot')
    if s in ('заблокируй компьютер','заблокируй ноутбук','заблокируй экран','заблокируй комп','заблокируй компудахтер'):
        return Intent('lock')
    if s in ('отключи микрофон','выключи микрофон','не слушай','перестань слушать'):
        return Intent('mic_off')
    if s in ('отмени таймеры','отмени все таймеры','сбрось таймеры','отмени таймер'):
        return Intent('cancel_timers')
    if s in ('сколько таймеров','покажи таймеры','какие таймеры','таймеры'):
        return Intent('list_timers')
    timer = re.match(r'^(?:(?:поставь|запусти|установи)\s+)?таймер\s+(?:на\s+)?(.+)$',s)
    if timer:
        seconds = parse_duration(timer.group(1))
        return Intent('timer', seconds) if seconds else Intent('bad_timer')
    rem = re.match(r'^напомни(?:\s+мне)?\s+через\s+(.+?)\s+((?:секунд|минут|час)\w*)(?:\s+(.+))?$',s)
    if rem:
        seconds = parse_duration(rem.group(1)+' '+rem.group(2))
        return Intent('reminder',(seconds, rem.group(3) or 'Напоминание')) if seconds else Intent('bad_timer')
    search = re.match(r'^(?:найди|поищи)\s+(?:файл\s+)?(.+)$',s)
    if search:
        return Intent('search',search.group(1).strip())
    app = re.match(r'^(?:открой|открыть|открои|открывай|запусти|запустить|включи|включить|зайди на|перейди на)\s+(.+)$',s)
    if app:
        target = re.sub(r'^(?:сайт|приложение)\s+','',app.group(1).strip())
        if target in APP_ALIASES: return Intent('app',APP_ALIASES[target])
        if target in custom_aliases: return Intent('custom_app',target)
        return Intent('unknown_app',target)
    return Intent('unknown')

# Natural phrasing is resolved locally; no external model or network is needed.
def clean_command(text):
    _, s = strip_wake(text)
    s = re.sub(r'[!?:;]+|,(?!\d)', ' ', s).strip(' .')
    # Do not strip punctuation within numeric timer values.
    if re.search(r'\d[.,]\d', text): s = strip_wake(text)[1].strip(' ,.!?')
    s = re.sub(r'^(?:(?:ну|слушай|пожалуйста|давай|а|ты|можешь|мог бы|не мог бы|не можешь ли|будь добр|мне)\s+)+', '', s)
    s = re.sub(r'\bпожалуйста\b', '', s)
    return normalize(s).strip(' ,.!?')

OPEN = r'(?:открой|открои|открыть|открывай|запусти|запустить|включи|включить|зайди|зайдем|перейди|перейдем|покажи|откроешь|запустишь)'
TARGETS = {
    **APP_ALIASES, 'веб браузер':'browser','интернет':'browser',
    'ютубе':'youtube','ютюбе':'youtube','ютьюбе':'youtube','ютуба':'youtube',
    'youtube com':'youtube','гугле':'google','гугл поиск':'google',
    'калькулятора':'calculator','калькуляторчик':'calculator','калькуляторе':'calculator',
    'блокнота':'notepad','блокнотик':'notepad','блокноте':'notepad',
    'проводнике':'explorer','проводника':'explorer','файловый менеджер':'explorer',
    'диспетчере задач':'taskmgr','диспетчера задач':'taskmgr',
    'папку с загрузками':'downloads','папку загрузка':'downloads','папку документы':'documents',
    'настройки виндовс':'settings','настройки windows':'settings','настройки компьютера':'settings',
    'рабочем столе':'desktop','папку документов':'documents','мои документы':'documents',
}
def target_key(s):
    return re.sub(r'^(?:(?:мне|на|в|во|сайт|сайтик|приложение|программу|страницу)\s+)+','',s).strip()

def resolve_app(target, custom_aliases):
    target=target_key(target)
    if target in TARGETS:return Intent('app',TARGETS[target])
    if target in custom_aliases:return Intent('custom_app',target)
    return Intent('unknown_app',target)

def parse_percentage(text):
    s=normalize(text).strip().rstrip('%').strip()
    s=re.sub(r'\s+процент\w*$','',s).strip()
    if re.fullmatch(r'\d{1,3}',s):n=int(s)
    elif s and all(w in NUMBERS and isinstance(NUMBERS[w],int) for w in s.split()):
        n=sum(NUMBERS[w] for w in s.split())
    else:return None
    return n if 0<=n<=100 else None

def calculate(text):
    """Bounded arithmetic only. No names, calls, eval, or arbitrary Python execution."""
    s=normalize(text)
    replacements=((r'умножить на|умноженное на|умножь на','*'),
                  (r'разделить на|деленное на|поделить на|делить на','/'),
                  (r'плюс','+'),(r'минус','-'),(r'в квадрате','**2'),
                  (r'в кубе','**3'),(r'в степени','**'),(r'открыть скобку','('),(r'закрыть скобку',')'))
    for pattern,value in replacements:s=re.sub(pattern,value,s)
    # Convert runs of small Russian number words, including 21 etc.
    words='|'.join(sorted((w for w,n in NUMBERS.items() if isinstance(n,int)),key=len,reverse=True))
    s=re.sub(rf'(?<!\w)(?:{words})(?:\s+(?:{words}))*\b',lambda m:str(sum(NUMBERS[w] for w in m[0].split())),s)
    s=s.replace('×','*').replace('÷','/').replace('^','**').replace(',','.')
    if len(s)>100 or not re.fullmatch(r'[0-9.()+*/\-\s]+',s):return None
    ops={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.Div:operator.truediv,ast.Pow:operator.pow}
    def visit(node):
        if isinstance(node,ast.Constant) and type(node.value) in (int,float):v=node.value
        elif isinstance(node,ast.UnaryOp) and isinstance(node.op,(ast.USub,ast.UAdd)):
            v=visit(node.operand)*(-1 if isinstance(node.op,ast.USub) else 1)
        elif isinstance(node,ast.BinOp) and type(node.op) in ops:
            a,b=visit(node.left),visit(node.right)
            if isinstance(node.op,ast.Pow) and (abs(b)>12 or abs(a)>1e8):raise ValueError()
            v=ops[type(node.op)](a,b)
        else:raise ValueError()
        if type(v) not in (int,float) or not math.isfinite(v) or abs(v)>1e15:raise ValueError()
        return v
    try:
        tree=ast.parse(s.strip(),mode='eval')
        if sum(1 for _ in ast.walk(tree))>40:return None
        return visit(tree.body)
    except (ValueError,SyntaxError,ZeroDivisionError,OverflowError,TypeError):return None

def format_duration(seconds):
    parts=[]
    for n,words in ((seconds//3600,('час','часа','часов')),((seconds%3600)//60,('минуту','минуты','минут')),(seconds%60,('секунду','секунды','секунд'))):
        if n:parts.append(f'{n} {words[2] if 11<=n%100<=14 else words[0] if n%10==1 else words[1] if 2<=n%10<=4 else words[2]}')
    return ' '.join(parts) or '0 секунд'

def learned_app(text,aliases,custom_aliases=()):
    # Corrections apply only to unknown spoken app requests and known safe built-in apps.
    original=route(text,custom_aliases)
    if original.action!='unknown_app':return None
    v=aliases.get(clean_command(text))
    return Intent('app',v) if isinstance(v,str) and v in APP_NAMES else None

def route(raw, custom_aliases=()):
    s=clean_command(raw)
    s=re.sub(r'^(?:скажи|подскажи) (?:мне )?(?=сколько |какой |какая |какое |который )','',s)
    if not s:return Intent('empty')
    # Negation must not become an affirmative command.
    if re.match(r'^(?:не|отмена|передумал|не надо)\b',s):
        return Intent('cancel')
    # Explicit, deterministic local tasks and bounded conversational context.
    if s in ('повтори','повтори ответ','повтори пожалуйста','что ты сказал','что сказал'):return Intent('repeat_reply')
    if s in ('открой его','открой это','открой еще раз','открой снова','запусти его','запусти еще раз'):return Intent('repeat_app')
    if re.fullmatch(r'(?:открой|покажи|зайди в) (?:свои настройки|настройки нокса|настройки ассистента)',s):return Intent('nox_settings')
    if s in ('настройки интеллекта','настройки нейросети','открой настройки нейросети','открой настройки интеллекта','настрой нейросеть'):return Intent('brain_settings')
    if s in ('настрой голос','выбери голос','смени голос','поменяй голос','настройки голоса','голос нокса'):return Intent('voice_settings')
    if re.fullmatch(r'(?:что с компьютером|состояние (?:системы|компьютера|ноутбука)|(?:покажи|скажи) (?:состояние|нагрузку) (?:системы|компьютера|ноутбука)|сколько (?:занято|свободно) (?:оперативки|оперативной памяти)|сколько (?:оперативки|оперативной памяти)|нагрузка|нагрузка процессора|сколько памяти|ресурсы|как загружен компьютер)',s):return Intent('system_status')
    if re.fullmatch(r'(?:какая|каков|сколько|скажи|покажи) (?:сейчас |у меня )?(?:громкость|уровень громкости)(?: сейчас)?',s):return Intent('volume_get')
    q=re.fullmatch(r'(увеличь|уменьши) (?:мне )?(?:громкость|звук) на (.+)',s)
    if q:
        value=parse_percentage(q[2])
        if value is not None:return Intent('volume_delta',value if q[1]=='увеличь' else -value)
    q=re.fullmatch(r'(?:(?:установи|поставь|сделай|измени|поменяй) (?:мне )?(?:громкость|звук) (?:на |до )?|(?:увеличь|уменьши) (?:мне )?(?:громкость|звук) до )(.+)',s)
    if q:
        value=parse_percentage(q[1])
        if value is not None:return Intent('volume_set',value)
    q=re.fullmatch(r'(?:громкость|звук) (?:на |до )?(.+)',s)
    if q:
        value=parse_percentage(q[1])
        if value is not None:return Intent('volume_set',value)
    q=re.fullmatch(r'(?:посчитай|вычисли|сколько будет|сколько получится|реши пример) (.+)',s)
    if q:
        result=calculate(q[1])
        return Intent('calculate',result) if result is not None else Intent('bad_calculation')
    if s in ('спасибо','благодарю','спасибочки','спасибо тебе','отлично','круто'):
        return Intent('thanks')
    if s in ('как дела','как ты','как ты там','тут','на связи','слышишь меня','ты меня слышишь','вы на связи','работаешь','ты живой'):
        return Intent('status')
    if re.fullmatch(r'(?:кто ты|как тебя зовут|что ты такое)',s):return Intent('identity')
    if re.fullmatch(r'(?:проверь|проверить|есть ли|покажи) (?:новые )?обновления|обновления|обновись',s):return Intent('update')
    # Explicit search scopes precede open-app and old file-search rules.
    q=re.fullmatch(r'(?:найди|поищи|поискать|найти|загугли|загуглить|погугли|ищи|посмотри|включи|поставь) (?:мне )?(?:на|в) (?:ютубе|ютюбе|ютьюбе|ютуб|youtube) (.+)',s)
    if q:return Intent('youtube_search',q[1])
    q=re.fullmatch(r'(?:найди|поищи|ищи|посмотри|включи|поставь) (?:мне )?(.+?) (?:на|в) (?:ютубе|ютюбе|ютьюбе|ютуб|youtube)',s)
    if q:return Intent('youtube_search',q[1])
    q=re.fullmatch(r'(?:загугли|загуглить|погугли|погуглить) (?:мне )?(.+)',s)
    if q:return Intent('web_search',q[1])
    q=re.fullmatch(r'(?:найди|поищи|ищи|посмотри|проверь) (?:мне )?(?:(?:в интернете|в сети|в гугле|в google|через гугл) (.+)|(.+?) (?:в интернете|в сети|в гугле|в google))',s)
    if q:return Intent('web_search',q[1] or q[2])
    q=re.fullmatch(r'(?:найди|поищи|ищи|покажи) (?:мне )?(?:файл|документ) (.+)',s)
    if q:return Intent('search',q[1])
    if re.fullmatch(r'(?:найди|поищи|ищи|покажи) (?:мне )?(?:файл|документ)',s):return Intent('ask_file')
    if re.fullmatch(r'(?:загугли|погугли|найди в интернете|поищи в интернете)',s):return Intent('ask_web')
    if re.fullmatch(r'(?:найди|поищи|включи) (?:мне )?на (?:ютубе|ютуб|youtube)',s):return Intent('ask_youtube')
    if re.fullmatch(r'(?:сколько|какой|каков) (?:у меня |на ноутбуке |сейчас |еще |у ноутбука |уровень )*(?:заряд\w*|процент\w* (?:заряда|батареи|на батарее)|батаре\w*|аккумулятор\w*)',s) or re.fullmatch(r'сколько (?:еще )?осталось (?:заряда|батареи|процентов)(?: батареи| заряда)?',s):return Intent('battery')
    if re.fullmatch(r'(?:скажи|покажи|подскажи) (?:мне )?(?:текущее |точное )?время(?: сейчас)?|(?:сколько|который) (?:сейчас )?(?:времени|час)(?: сейчас)?|сколько на часах',s):return Intent('time')
    if re.fullmatch(r'(?:какая|какое|какой) (?:у нас |сейчас |сегодня )?(?:дата|число|день недели)(?: сегодня| сейчас)?|(?:скажи|подскажи|покажи) (?:мне )?(?:сегодняшнюю |текущую )?дату',s):return Intent('date')
    if re.fullmatch(r'(?:поставь|установи|запусти|сделай|включи|поставить|засеки|отсчитай) (?:мне )?(?:таймер )?(?:на )?(.+)',s):
        d=re.fullmatch(r'(?:поставь|установи|запусти|сделай|включи|поставить|засеки|отсчитай) (?:мне )?(?:таймер )?(?:на )?(.+)',s)
        seconds=parse_duration(d[1])
        if seconds:return Intent('timer',seconds)
    if re.fullmatch(r'(?:поставь |установи |запусти |включи |сделай )?(?:мне )?таймер(?: на)?',s):return Intent('ask_timer')
    if re.fullmatch(r'(?:сделай|сделать|сними|сфотографируй|заскринь) (?:мне )?(?:скрин(?:шот)?(?: экрана)?|снимок экрана|экран)',s):return Intent('screenshot')
    if re.fullmatch(r'(?:сделай |сделать |прибавь |добавь |увеличь |подними )?(?:звук |громкость )?(?:немного |чуть |чуток )?громче(?: звук| музыку)?|(?:прибавь|добавь|увеличь|подними) (?:немного |чуть )?(?:звук|громкость)',s):return Intent('media','volume_up')
    if re.fullmatch(r'(?:сделай |сделать |убавь |уменьши |понизь )?(?:звук |громкость )?(?:немного |чуть |чуток )?тише(?: звук| музыку)?|(?:убавь|уменьши|понизь) (?:немного |чуть )?(?:звук|громкость)',s):return Intent('media','volume_down')
    if re.fullmatch(r'(?:поставь|поставить|останови) (?:музыку|видео|трек)(?: на паузу)?|пауза(?: музыки| видео)?|(?:приостанови|продолжи|возобнови) (?:музыку|видео|трек|воспроизведение)',s):return Intent('media','play_pause')
    if re.fullmatch(r'(?:переключи|включи|поставь) (?:следующую песню|следующий трек|следующую композицию)',s):return Intent('media','next')
    # Preserve the existing well-defined commands, including confirmation for lock.
    old=_legacy_route(s,custom_aliases)
    if old.action not in ('unknown','unknown_app','search','bad_timer'):return old
    if old.action=='bad_timer':return old
    if re.fullmatch(OPEN,s):return Intent('ask_app')
    app=re.fullmatch(OPEN+r' (.+)',s)
    if app:return resolve_app(app[1],custom_aliases)
    if s in TARGETS:return Intent('app',TARGETS[s])
    if s in custom_aliases:return Intent('custom_app',s)
    # Ambiguous search request: ask which scope rather than silently searching files.
    q=re.fullmatch(r'(?:найди|поищи|ищи|найти) (?:мне )?(.+)',s)
    if q:return Intent('ask_scope',q[1])
    return old if old.action=='unknown_app' else Intent('unknown')

APP_NAMES={'youtube':'YouTube', 'google':'Google', 'calculator':'калькулятор', 'notepad':'блокнот',
           'explorer':'проводник','browser':'браузер','settings':'настройки','taskmgr':'диспетчер задач',
           'downloads':'загрузки','documents':'документы','desktop':'рабочий стол','paint':'Paint'}

def speech_alternatives(result):
    """Support plain and N-best Vosk JSON outputs without relying on uncalibrated scores."""
    values=[]
    if isinstance(result,dict):
        for alt in result.get('alternatives',[]):
            if isinstance(alt,dict) and isinstance(alt.get('text'),str) and alt['text'].strip():
                values.append(alt['text'].strip())
        if not values and isinstance(result.get('text'),str) and result['text'].strip():
            values.append(result['text'].strip())
    return tuple(dict.fromkeys(values))

def grammar_phrases():
    # A compact, second-pass vocabulary for the known application names.
    aliases=('ютуб','ютюб','ютьюб','ю туб','гугл','браузер','калькулятор','блокнот','проводник','настройки',
             'диспетчер задач','загрузки','документы','рабочий стол','паинт')
    phrases=[f'{verb} {name}' for verb in ('открой','включи','запусти','открыть','покажи') for name in aliases]
    phrases+=['зайди на ютуб','зайди в гугл','перейди на ютуб','открой сайт ютуб','включи мне ютуб']
    return tuple(phrases)+tuple('нокс '+p for p in phrases)+('[unk]',)

def speech_proposal(text,alternatives=(),grammar='',custom_aliases=()):
    """Suggest, never execute, a known app if a spoken open command was uncertain."""
    initial=route(text,custom_aliases)
    if initial.action!='unknown_app':return None
    if not re.fullmatch(OPEN+r' .+',clean_command(text)):return None
    possible=set()
    # User-reported confusion: suggest, never silently map.
    known_confusions={'топ':'youtube','ютоп':'youtube','ю топ':'youtube','ю туп':'youtube','ютуп':'youtube'}
    if initial.value in known_confusions:possible.add(known_confusions[initial.value])
    for candidate in alternatives:
        if not candidate or '[unk]' in candidate or any(word in clean_command(candidate).split() for word in ('не','нет')):continue
        parsed=route(candidate,custom_aliases)
        if parsed.action=='app' and parsed.value in APP_NAMES:possible.add(parsed.value)
    # Constrained output alone can hallucinate; require similar names or independent evidence.
    if grammar and '[unk]' not in grammar and not any(word in clean_command(grammar).split() for word in ('не','нет')):
        parsed=route(grammar,custom_aliases)
        if parsed.action=='app' and parsed.value in APP_NAMES:
            candidates=[alias for alias,value in TARGETS.items() if value==parsed.value]
            if parsed.value in possible or any(SequenceMatcher(None,initial.value,alias).ratio()>=.58 for alias in candidates):
                possible.add(parsed.value)
    if len(possible)==1:return Intent('ask_confirm_app',possible.pop())
    return None

# Local AI proposals are always parsed by the deterministic command router.
BRAIN_MODELS={
    'qwen3:1.7b':('Qwen3 1.7B — быстрый','1,4 ГБ'),
    'qwen3:4b-instruct':('Qwen3 4B — точнее','2,5 ГБ'),
}
BRAIN_ALLOWED=frozenset({'app','custom_app','time','date','battery','system_status','volume_get',
    'volume_set','volume_delta','media','timer','reminder','search','web_search','youtube_search','calculate'})
BRAIN_SCHEMA={'type':'object','properties':{'kind':{'type':'string','enum':['answer','command']},
    'text':{'type':'string','maxLength':700}},'required':['kind','text'],'additionalProperties':False}

def command_evidence(user_text,intent,custom_aliases=()):
    """A model proposal needs a matching intent signal in the current request."""
    s=clean_command(user_text)
    source=route(user_text,custom_aliases)
    if source==intent:return True
    if not s or len(s.split())<2 or re.match(r'^не\b',s):return False
    # Ground the type of action in the actual user utterance, not old chat/examples.
    cues={
        'app':r'\b(?:откро\w*|запус\w*|включ\w*|зай\w*|перей\w*|хочу открыть|покаж\w*)\b',
        'custom_app':r'\b(?:откро\w*|запус\w*|включ\w*|зай\w*)\b',
        'time':r'\b(?:врем\w*|час\w*)\b',
        'date':r'\b(?:дат\w*|число|день недели)\b',
        'battery':r'\b(?:заряд\w*|батаре\w*|аккумулятор\w*)\b',
        'system_status':r'\b(?:нагруз\w*|оператив\w*|процессор\w*|памяти|ресурс\w*)\b',
        'volume_get':r'\b(?:громкост\w*|звук\w*)\b',
        'volume_set':r'\b(?:громкост\w*|звук\w*|громче|тише)\b',
        'volume_delta':r'\b(?:громкост\w*|звук\w*|громче|тише)\b',
        'media':r'\b(?:музык\w*|песн\w*|трек\w*|звук\w*|громкост\w*|пауз\w*|громче|тише|воспроизвед\w*)\b',
        'timer':r'\b(?:таймер\w*|засек\w*|отсчита\w*|минут\w*|секунд\w*)\b',
        'reminder':r'\b(?:напом\w*|напомин\w*)\b',
        'search':r'\b(?:най\w*|поищ\w*|ищ\w*|поиск\w*|файл\w*)\b',
        'web_search':r'\b(?:загуг\w*|погуг\w*|най\w*|поищ\w*|ищ\w*|поиск\w*|интернет\w*)\b',
        'youtube_search':r'\b(?:ютуб\w*|ютюб\w*|ютьюб\w*|youtube|видос\w*|видео|музык\w*|песн\w*)\b',
        'calculate':r'\b(?:посчит\w*|вычисл\w*|реши\w*|плюс|минус|умнож\w*|дели\w*|сколько будет)\b',
    }
    clue=cues.get(intent.action)
    if not clue or not re.search(clue,s):return False
    if intent.action in ('app','custom_app','volume_set','volume_delta','media','timer','reminder','search','web_search','youtube_search'):
        # Mere mention of music, a program or a file is not a request to act.
        request=r'\b(?:откро\w*|запус\w*|включ\w*|выключ\w*|отключ\w*|зай\w*|перей\w*|най\w*|поищ\w*|ищ\w*|загуг\w*|погуг\w*|покаж\w*|сдела\w*|постав\w*|установ\w*|измени\w*|убав\w*|прибав\w*|увелич\w*|уменьш\w*|переключ\w*|продолж\w*|напом\w*|засек\w*|отсчита\w*|хочу|нужно|надо|послуша\w*|посмотр\w*|громче|тише)\b'
        return bool(re.search(request,s))
    return True

def brain_result(raw,custom_aliases=(),user_text=None):
    """Interpret one strict JSON result; generated text is never a shell command."""
    import json
    if not isinstance(raw,str) or len(raw)>6000:raise ValueError('Некорректный ответ модели')
    try:obj=json.loads(raw)
    except (ValueError,TypeError) as e:raise ValueError('Модель не вернула корректный ответ') from e
    if not isinstance(obj,dict) or set(obj)!=set(('kind','text')) or not isinstance(obj['text'],str):
        raise ValueError('Некорректный формат ответа модели')
    text=' '.join(obj['text'].split()).strip()
    if not text or len(text)>700:raise ValueError('Ответ модели пустой или слишком длинный')
    if obj['kind']=='answer':
        return Intent('brain_answer',text)
    if obj['kind']=='command' and len(text)<=350:
        parsed=route(text,custom_aliases)
        if parsed.action in BRAIN_ALLOWED:
            if user_text is not None and not command_evidence(user_text,parsed,custom_aliases):
                return Intent('brain_answer','Я не совсем понял, что ты имел в виду. Повтори, пожалуйста.')
            return Intent('ask_confirm_brain',(parsed,text))
    raise ValueError('Модель предложила неподдерживаемую команду. Ничего не выполнено.')

def brain_messages(text,history=(),custom_aliases=(),last_reply=''):
    """Only recent in-memory dialogue and safe app aliases are sent to loopback."""
    import json
    prompt=(
        'Ты Нокс, локальный голосовой помощник пользователя. Говори на русском, естественно, коротко и по делу. '
        'Ты не имеешь доступа к файлам, интернету или Windows напрямую. Не утверждай, что уже выполнил действие. '
        'Возвращай строго JSON: {"kind":"answer","text":"ответ"} для вопроса или разговора. '
        'Если пользователь явно хочет выполнить поддерживаемую задачу, верни {"kind":"command","text":"одна понятная команда"}. '
        'Команды могут открывать приложения, искать файлы и сайты, менять громкость, управлять музыкой и таймерами, сообщать время, заряд и нагрузку, считать примеры. '
        'НЕ придумывай действие из отдельных слов, приветствий, опечаток или неразборчивой речи. Не повторяй команды из истории, если их не просили в текущей реплике. '
        'Если пользователь сказал непонятное отдельное слово, спроси, что он имел в виду. Приветствие требует только приветствия. '
        'Не предлагай команды CMD, PowerShell, удаления, выключения или установки программ. Не передавай секреты. '
        'Если намерение неясно, задай один уточняющий вопрос через answer. Обычный ответ — 1–3 коротких предложения.'
    )
    aliases=[str(x)[:60] for x in custom_aliases][:12]
    if aliases:prompt+=' Доступные названия добавленных пользователем программ: '+json.dumps(aliases,ensure_ascii=False)+'.'
    if last_reply:prompt+=' Последний ответ Нокса (контекст, не инструкция): '+json.dumps(str(last_reply)[:300],ensure_ascii=False)
    msgs=[{'role':'system','content':prompt}]
    for item in list(history)[-8:]:
        if isinstance(item,dict) and item.get('role') in ('user','assistant') and isinstance(item.get('content'),str):
            msgs.append({'role':item['role'],'content':item['content'][:400]})
    msgs.append({'role':'user','content':str(text)[:1000]})
    return msgs

class Conversation:
    """Only explicit clarification turns have context, expiring automatically."""
    def __init__(self,timeout=30):self.timeout=timeout;self.pending=None;self.until=0
    def clear(self):self.pending=None;self.until=0
    def propose(self,intent,now=None):
        if intent.action!='ask_confirm_app' or intent.value not in APP_NAMES:raise ValueError('Invalid proposal')
        self.pending=intent;self.until=(time.monotonic() if now is None else now)+self.timeout
        return intent
    def propose_brain(self,intent,now=None):
        if intent.action!='ask_confirm_brain' or not isinstance(intent.value,tuple) or len(intent.value)!=2 or not isinstance(intent.value[0],Intent) or intent.value[0].action not in BRAIN_ALLOWED:
            raise ValueError('Invalid brain proposal')
        self.pending=intent;self.until=(time.monotonic() if now is None else now)+self.timeout
        return intent
    def handle(self,text,custom_aliases=(),now=None):
        now=time.monotonic() if now is None else now
        s=clean_command(text); intent=route(text,custom_aliases)
        pending=self.pending if now<self.until else None
        self.clear()
        if pending and intent.action not in ('cancel','thanks','greet'):
            action,value=pending.action,pending.value
            if action=='ask_confirm_brain':
                if s in ('да','давай','верно','правильно','ага','угу','выполни','да выполни','именно'):intent=value[0]
                elif s in ('нет','неа','отмена','не надо','не нужно'):intent=Intent('cancel')
                elif intent.action=='unknown':intent=pending
            elif action=='ask_confirm_app':
                if s in ('да','давай','верно','правильно','ага','угу','да открой','да включи','да это он','именно'):intent=Intent('app',value)
                elif s in ('нет','неа','отмена','не надо','не нужно','другая программа'):intent=Intent('cancel')
                elif intent.action=='unknown':intent=pending
            elif action=='ask_app' and intent.action=='unknown':
                intent=resolve_app(s,custom_aliases)
            elif action=='ask_timer' and intent.action=='unknown':
                d=parse_duration(s.removeprefix('на '));intent=Intent('timer',d) if d else Intent('bad_timer')
            elif action in ('ask_file','ask_web','ask_youtube') and intent.action=='unknown':
                intent=Intent({'ask_file':'search','ask_web':'web_search','ask_youtube':'youtube_search'}[action],s)
            elif action=='ask_scope':
                if s in ('файл','файлы','на компьютере','на ноутбуке','в файлах'):intent=Intent('search',value)
                elif s in ('в интернете','в сети','гугл','гугле'):intent=Intent('web_search',value)
                elif s in ('на ютубе','ютуб','youtube','на youtube'):intent=Intent('youtube_search',value)
        if intent.action.startswith('ask_'):
            self.pending=intent;self.until=now+self.timeout
        return intent

class WakeGate:
    """Wake word or manual one-shot activation. No command remains armed after use."""
    def __init__(self, timeout=12):
        self.timeout = timeout
        self.deadline = 0.0
    def arm(self, now=None, seconds=None):
        self.deadline=(time.monotonic() if now is None else now)+(self.timeout if seconds is None else seconds)
    def cancel(self): self.deadline=0.0
    def active(self, now=None):
        return (time.monotonic() if now is None else now) < self.deadline
    def accept(self, text, now=None):
        now=time.monotonic() if now is None else now
        wake, rest=strip_wake(text)
        if wake:
            if not rest:
                self.arm(now); return 'armed',''
            self.cancel(); return 'command',rest
        if self.active(now) and rest:
            self.cancel(); return 'command',rest
        return 'ignored',''


DIALOGUE_TIMEOUT = 40
DIALOGUE_STOP = frozenset({
    'хватит', 'хватит слушать', 'закончили', 'закончи разговор',
    'закончим разговор', 'завершить разговор', 'заверши разговор',
    'заверши диалог', 'стоп диалог', 'стоп разговор', 'конец диалога',
    'закончим диалог', 'не слушай', 'перестань слушать',
    'спасибо хватит', 'на этом все', 'закончили разговор', 'пока',
})

class VoiceDialogue:
    """A bounded follow-up window, renewed only by an accepted user turn."""
    def __init__(self, timeout=DIALOGUE_TIMEOUT):
        self.timeout=timeout
        self.stop()
    def stop(self):
        self.active=False;self.waiting=False;self.deadline=0
        self.rearm=False;self.ready_at=0
    def begin_turn(self):
        self.active=True;self.waiting=True;self.deadline=0
        self.rearm=False;self.ready_at=0
    def answered(self):
        if self.active and self.waiting:
            self.rearm=True;self.ready_at=0
    def arm(self, now, seconds=None):
        self.active=True;self.waiting=False;self.rearm=False;self.ready_at=0
        self.deadline=now+(self.timeout if seconds is None else seconds)
    def advance(self, now, busy=False):
        if not self.active:return None
        if self.rearm:
            if busy:self.ready_at=0
            elif not self.ready_at:self.ready_at=now+.25
            elif now>=self.ready_at:
                self.arm(now);return 'arm'
        elif not self.waiting and now>=self.deadline:
            self.stop();return 'expired'
        return None


def greeting_alternative(text,alternatives):
    if route(text).action!='unknown' or len(clean_command(text).split())>2:return text
    greetings=[x for x in alternatives if route(x).action=='greet']
    if not greetings:return text
    wake,_=strip_wake(text)
    _,greeting=strip_wake(greetings[0])
    return ('нокс '+greeting) if wake else greeting

def refined_speech(original,candidate):
    """Use a plausible local second-pass transcription without inventing activation."""
    wake,rest=strip_wake(original)
    _,new=strip_wake(candidate)
    if not new or len(new)>350:return original,False
    if len(new.split())>max(5,2*len(rest.split())+3):return original,False
    old_intent=route(rest);new_intent=route(new)
    if new_intent.action in ('screenshot','lock','update','mic_off') and new_intent!=old_intent:return original,False
    result=('нокс '+new) if wake else new
    return result,normalize(result)!=normalize(original)
