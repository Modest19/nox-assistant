import io,struct,unittest,zipfile
from core import Intent,route,calculate,learned_app,format_duration
import nox

class NewCommands(unittest.TestCase):
    def test_numeric(self):
        for phrase,intent in {
            'сколько будет двенадцать умножить на семнадцать':Intent('calculate',204),
            'посчитай 2 в квадрате плюс 3':Intent('calculate',7),
            'громкость на тридцать процентов':Intent('volume_set',30),
            'громкость на 0 процентов':Intent('volume_set',0),
            'установи громкость на 100%':Intent('volume_set',100),
            'увеличь громкость на десять процентов':Intent('volume_delta',10),
            'уменьши звук на пятнадцать процентов':Intent('volume_delta',-15),
            'уменьши громкость до 25 процентов':Intent('volume_set',25),
            'какая громкость':Intent('volume_get'),
            'сколько оперативной памяти':Intent('system_status'),
            'открой настройки нокса':Intent('nox_settings'),
            'повтори ответ':Intent('repeat_reply'),
            'открой еще раз':Intent('repeat_app'),
        }.items():
            with self.subTest(phrase=phrase):self.assertEqual(route(phrase),intent)
    def test_arithmetic_limits(self):
        for expr in ('1 / 0','2 ** 1000','__import__("os")','1 + [2]','9'*101,'(-1) ** 0.5'):
            self.assertIsNone(calculate(expr))
        self.assertNotEqual(route('громкость на 101 процентов').action,'volume_set')
        self.assertEqual(format_duration(61),'1 минуту 1 секунду')
    def test_correction(self):
        aliases={'включи топ':'youtube','не открывай топ':'youtube','открой калькулятор':'youtube','открой ерунду':'dangerous'}
        self.assertEqual(learned_app('включи топ',aliases),Intent('app','youtube'))
        for command in ('не открывай топ','открой калькулятор','открой ерунду','топ'):
            self.assertIsNone(learned_app(command,aliases))
    def test_launcher(self):
        b=nox.make_launcher_bytes();pe=struct.unpack_from('<I',b,60)[0]
        self.assertEqual(b[:2],b'MZ');self.assertEqual(b[pe:pe+4],b'PE\x00\x00')
        self.assertEqual(struct.unpack_from('<H',b,pe+4)[0],0x8664)
        self.assertEqual(struct.unpack_from('<H',b,pe+24+68)[0],2)
        self.assertIn(br'#!<launcher_dir>\.venv\Scripts\pythonw.exe'+b'\n',b)
        with zipfile.ZipFile(io.BytesIO(b)) as z:
            self.assertIsNone(z.testzip())
            self.assertIn('LICENSE-distlib.txt',z.namelist())
            compile(z.read('__main__.py'),'__main__.py','exec')

    def test_launcher_license_metadata_and_fallback(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch,Mock
        from importlib import metadata
        import pip._vendor.distlib as distlib
        original=Path(distlib.__file__).parent/'LICENSE.txt'
        expected=nox.distlib_license(original.parent)
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            resource=root/'pip'/'_vendor'/'distlib'
            resource.mkdir(parents=True)
            meta=Path('pip-25.0.1.dist-info/licenses/src/pip/_vendor/distlib/LICENSE.txt')
            (root/meta).parent.mkdir(parents=True)
            (root/meta).write_bytes(expected)
            stub=Path(distlib.__file__).parent/'w64.exe'
            (resource/'w64.exe').write_bytes(stub.read_bytes())
            wheel=Mock(files=[meta])
            wheel.locate_file.side_effect=lambda p:root/p
            with patch.object(distlib,'__file__',str(resource/'__init__.py')),patch('importlib.metadata.distribution',return_value=wheel):
                with zipfile.ZipFile(io.BytesIO(nox.make_launcher_bytes())) as z:
                    self.assertEqual(z.read('LICENSE-distlib.txt'),expected)
            # Even without wheel metadata, a complete copy of the license is included.
            with patch.object(distlib,'__file__',str(resource/'__init__.py')),patch('importlib.metadata.distribution',side_effect=metadata.PackageNotFoundError):
                with zipfile.ZipFile(io.BytesIO(nox.make_launcher_bytes())) as z:
                    self.assertEqual(z.read('LICENSE-distlib.txt'),expected)
