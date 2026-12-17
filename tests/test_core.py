import unittest
from core import Intent, route, parse_duration, WakeGate, strip_wake

class Commands(unittest.TestCase):
    def test_examples(self):
        cases={
            'Нокс, открой калькулятор':Intent('app','calculator'),
            'запусти блокнот':Intent('app','notepad'),
            'Открой Ведьмака':Intent('custom_app','ведьмака'),
            'открой несуществующую программу':Intent('unknown_app','несуществующую программу'),
            'сколько времени':Intent('time'),
            'какое сегодня число':Intent('date'),
            'заряд батареи':Intent('battery'),
            'громче':Intent('media','volume_up'),
            'тише':Intent('media','volume_down'),
            'отключи звук':Intent('media','mute'),
            'включи звук':Intent('media','unmute'),
            'пауза':Intent('media','play_pause'),
            'следующий трек':Intent('media','next'),
            'таймер на пять минут':Intent('timer',300),
            'таймер на два часа тридцать минут':Intent('timer',9000),
            'напомни через 10 минут сделать перерыв':Intent('reminder',(600,'сделать перерыв')),
            'найди файл механика':Intent('search','механика'),
            'сделай скриншот':Intent('screenshot'),
            'заблокируй компудахтер':Intent('lock'),
            'отключи микрофон':Intent('mic_off'),
            'отмени таймеры':Intent('cancel_timers'),
            'скажи что-нибудь':Intent('unknown'),
            'запусти cmd.exe /c format':Intent('unknown_app','cmd.exe /c format'),
        }
        for command,expected in cases.items():
            with self.subTest(command=command):self.assertEqual(route(command,('ведьмака',)),expected)
    def test_duration(self):
        for s,expected in [('5 минут',300),('два часа тридцать минут',9000),('пять минут двадцать секунд',320),('двадцать пять секунд',25),('1,5 минуты',90),('одна минута',60),('2 часа 10 минут',7800),('99 часов',None),('-1 минута',None),('0 секунд',None),('пять минут абракадабра',None),('не пять минут',None)]:
            with self.subTest(s=s):self.assertEqual(parse_duration(s),expected)
    def test_wake_gate(self):
        gate=WakeGate(timeout=12)
        self.assertEqual(gate.accept('открой блокнот',100),('ignored',''))
        self.assertEqual(gate.accept('нокс',100),('armed',''))
        self.assertEqual(gate.accept('открой блокнот',105),('command','открой блокнот'))
        self.assertEqual(gate.accept('громче',106),('ignored',''))
        self.assertEqual(gate.accept('нокс громче',107),('command','громче'))
        gate.arm(200)
        self.assertEqual(gate.accept('громче',213),('ignored',''))
        gate.arm(220);gate.cancel();self.assertEqual(gate.accept('громче',221),('ignored',''))
    def test_wake_word_boundary(self):
        self.assertEqual(strip_wake('Нокс, открой браузер'),(True,'открой браузер'))
        self.assertEqual(strip_wake('пожалуйста нокс'),(False,'пожалуйста нокс'))
        self.assertEqual(strip_wake('ноксач'),(False,'ноксач'))
if __name__=='__main__':unittest.main()
