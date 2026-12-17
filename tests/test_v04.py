import unittest, tempfile, json
from pathlib import Path
from unittest.mock import patch
from core import route, Intent, Conversation
import updater

class IntentTests(unittest.TestCase):
    def test_variants(self):
        examples={
            'Нокс, можешь, пожалуйста, открыть ютубчик?':('app','youtube'),
            'давай зайдем на ютуб':('app','youtube'),
            'не открывай ютуб':('cancel',None),
            'а ты можешь открыть мне сайт ютуб?':('app','youtube'),
            'зайди в гугл':('app','google'),
            'покажи мне настройки виндовс':('app','settings'),
            'скажи, сколько сейчас времени':('time',None),
            'сколько у меня процентов батареи':('battery',None),
            'найди на ютубе саундтрек аркейн':('youtube_search','саундтрек аркейн'),
            'найди музыку на ютубе':('youtube_search','музыку'),
            'поищи погоду в интернете':('web_search','погоду'),
            'загугли как приготовить кофе':('web_search','как приготовить кофе'),
            'найди мне файл механика':('search','механика'),
            'найди механика':('ask_scope','механика'),
            'поставь мне таймер на 1,5 минуты':('timer',90),
            'засеки десять минут':('timer',600),
            'сделай чуть громче':('media','volume_up'),
            'поставь музыку на паузу':('media','play_pause'),
            'спасибо тебе':('thanks',None),
            'проверь обновления':('update',None),
            'открой cmd.exe /c format':('unknown_app','cmd.exe /c format'),
        }
        for phrase,(action,value) in examples.items():
            with self.subTest(phrase=phrase):self.assertEqual(route(phrase),Intent(action,value))
    def test_clarify(self):
        c=Conversation()
        self.assertEqual(c.handle('открой',now=10).action,'ask_app')
        self.assertEqual(c.handle('блокнот',now=11),Intent('app','notepad'))
        self.assertEqual(c.handle('таймер',now=12).action,'ask_timer')
        self.assertEqual(c.handle('пять минут',now=13),Intent('timer',300))
        self.assertEqual(c.handle('найди музыку',now=20).action,'ask_scope')
        self.assertEqual(c.handle('на ютубе',now=21),Intent('youtube_search','музыку'))
        c.handle('найди файл',now=30)
        self.assertEqual(c.handle('механика',now=61),Intent('unknown'))

class UpdateTests(unittest.TestCase):
    def fixture(self,base,version):
        files={name:updater.digest((base/name).read_bytes()) for name in updater.FILES}
        return json.dumps(dict(schema=1,version=version,notes='тест',files=files)).encode()
    def test_update_and_preservation(self):
        source=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);base=root/'nox';base.mkdir();stage=root/'stage';stage.mkdir()
            for name in updater.FILES:
                data=(source/name).read_bytes();(base/name).write_bytes(data);(stage/name).write_bytes(data)
            (base/'version.json').write_bytes(self.fixture(base,'0.4.0'))
            (base/'settings.json').write_text('private')
            (base/'models').mkdir();(base/'models'/'local').write_text('speech')
            (stage/'core.py').write_bytes((stage/'core.py').read_bytes()+b'\n# test update\n')
            (stage/'version.json').write_bytes(self.fixture(stage,'0.4.1'))
            old=(base/'core.py').read_bytes()
            backup=updater.apply(base,stage,run_setup=False)
            self.assertEqual(updater.current_version(base),'0.4.1')
            self.assertEqual((backup/'core.py').read_bytes(),old)
            self.assertEqual((base/'settings.json').read_text(),'private')
            self.assertEqual((base/'models'/'local').read_text(),'speech')
            (stage/'version.json').write_bytes(self.fixture(stage,'0.4.2'))
            (stage/'core.py').write_bytes(b'broken')
            with self.assertRaises(ValueError):updater.apply(base,stage,run_setup=False)
            self.assertEqual(updater.current_version(base),'0.4.1')
    def test_traversal(self):
        source=Path(__file__).resolve().parents[1]
        m=json.loads(self.fixture(source,'0.4.1'))
        m['files']['../settings.json']='0'*64
        with self.assertRaises(ValueError):updater.parse_manifest(json.dumps(m).encode())
