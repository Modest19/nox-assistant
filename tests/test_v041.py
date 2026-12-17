import unittest, tempfile, hashlib
from pathlib import Path
from unittest.mock import patch
from core import speech_alternatives, speech_proposal, grammar_phrases, Intent, Conversation, route
import setup_voice as voices

class SpeechTests(unittest.TestCase):
    def test_vosk_formats(self):
        self.assertEqual(speech_alternatives({'text':'включи топ'}),('включи топ',))
        self.assertEqual(speech_alternatives({'alternatives':[{'text':'включи топ','confidence':5},{'text':'включи ютуб'},{'text':''}]}),('включи топ','включи ютуб'))
    def test_propose_no_execution(self):
        self.assertEqual(route('включи топ'),Intent('unknown_app','топ'))
        p=speech_proposal('нокс включи топ',('включи ютуб',),'включи ютуб')
        self.assertEqual(p,Intent('ask_confirm_app','youtube'))
        c=Conversation();c.propose(p,now=1)
        self.assertEqual(c.handle('да',now=2),Intent('app','youtube'))
        c.propose(p,now=3)
        self.assertEqual(c.handle('нет',now=4),Intent('cancel'))
        c.propose(p,now=5)
        self.assertNotEqual(c.handle('да',now=40),Intent('app','youtube'))
        self.assertIsNone(speech_proposal('не включи топ',('включи ютуб',),'включи ютуб'))
        self.assertIsNone(speech_proposal('включи топ',('включи ютуб','включи гугл')))
        self.assertIsNone(speech_proposal('включи топ',(),'',('топ',)))
        self.assertIsNone(speech_proposal('включи обогреватель',(), 'включи ютуб'))
        self.assertIn('[unk]',grammar_phrases())
    def test_additional_alternative(self):
        self.assertEqual(speech_proposal('открой кальку',('открой калькулятор',)),Intent('ask_confirm_app','calculator'))
        self.assertEqual(speech_proposal('запусти блокно',(), 'запусти блокнот'),Intent('ask_confirm_app','notepad'))

class VoiceTests(unittest.TestCase):
    def test_catalog(self):
        self.assertIn('igm3804',voices.VOICES);self.assertNotIn('irina',voices.VOICES)
        for key in voices.VOICES:
            self.assertEqual(len(voices.VOICES[key][2]),64)
            self.assertTrue(voices.model_url(key).startswith('https://huggingface.co/'))
            self.assertTrue(voices.model_url(key).endswith('.onnx'))
            self.assertTrue(str(voices.config_path(key)).endswith('.onnx.json'))
        self.assertIn('ru_RU-igm3804-medium.onnx',voices.model_url('igm3804'))
        self.assertIn('ru_RU-dict-medium_epoch3874.onnx',voices.model_url('dict'))
        self.assertIn('ru_RU-sushkov_v4-medium.onnx',voices.model_url('sushkov-v4'))
        with self.assertRaises(ValueError):voices.model_path('../private')
    def test_install_failure_leaves_old_voice(self):
        with tempfile.TemporaryDirectory() as td, patch.object(voices,'ROOT',Path(td)):
            old=voices.model_path('dmitri');old.write_bytes(b'old voice')
            with patch.object(voices.urllib.request,'urlopen',side_effect=OSError('offline')):
                with self.assertRaises(OSError):voices.install_voice('igm3804')
            self.assertEqual(old.read_bytes(),b'old voice')
            self.assertFalse(voices.model_path('igm3804').exists())
            self.assertEqual(list(Path(td).iterdir()),[old])
