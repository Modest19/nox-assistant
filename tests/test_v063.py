import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
import numpy as np
from core import Intent, route, brain_result, command_evidence, refined_speech, greeting_alternative
from setup_model import WhisperRefiner

class SpeechTests(unittest.TestCase):
    def test_colloquial_greetings(self):
        for phrase in ('дарова','здарова','здорово','Нокс здаров','привет'):
            self.assertEqual(route(phrase),Intent('greet'))
        self.assertEqual(greeting_alternative('бюро',('дарова',)), 'дарова')
        self.assertEqual(greeting_alternative('открой калькулятор',('дарова',)), 'открой калькулятор')
        self.assertEqual(greeting_alternative('Нокс бюро',('дарова',)), 'нокс дарова')

    def test_prevent_hallucinated_command(self):
        raw=json.dumps({'kind':'command','text':'найди на ютубе музыку'},ensure_ascii=False)
        for phrase in ('бюро','дарова','здравствуйте','как дела','ты здесь?','нет','я люблю музыку','мы говорили про ютуб'):
            self.assertEqual(brain_result(raw,user_text=phrase).action,'brain_answer')
        self.assertEqual(brain_result(raw,user_text='хочу слушать музыку на ютубе').action,'ask_confirm_brain')
        self.assertTrue(command_evidence('сделай звук на четверть',Intent('volume_set',25)))

    def test_refined_speech(self):
        self.assertEqual(refined_speech('бюро','Здарова!'),('здарова',True))
        self.assertEqual(refined_speech('Нокс бюро','Здарова!'),('нокс здарова',True))
        self.assertEqual(refined_speech('бюро','Нокс, здарова!'),('здарова',True))
        self.assertEqual(refined_speech('бюро','заблокируй компьютер'),('бюро',False))
        self.assertEqual(refined_speech('бюро',''),('бюро',False))

    def test_whisper_audio_trim_and_confidence_fallback(self):
        model=Mock()
        model.transcribe.return_value=([SimpleNamespace(text=' Здарова',no_speech_prob=.05,avg_logprob=-.2,compression_ratio=1.1)],None)
        r=WhisperRefiner(model)
        # 48 kHz mono voice-sized signal with silence at both ends.
        pcm=np.concatenate([np.zeros(48000),np.ones(24000)*3000,np.zeros(48000)]).astype(np.int16).tobytes()
        self.assertEqual(r.transcribe(pcm,48000),'Здарова')
        samples=model.transcribe.call_args.args[0]
        self.assertLess(len(samples),16000*1.1)
        self.assertEqual(samples.dtype,np.float32)
        self.assertEqual(model.transcribe.call_args.kwargs['language'],'ru')
        model.transcribe.reset_mock()
        self.assertEqual(r.transcribe(np.zeros(48000,dtype=np.int16).tobytes(),48000),'')
        model.transcribe.assert_not_called()
        model.transcribe.return_value=([SimpleNamespace(text='Спам',no_speech_prob=.9,avg_logprob=-.2,compression_ratio=1.1)],None)
        self.assertEqual(r.transcribe(pcm,48000),'')

if __name__=='__main__':unittest.main()
