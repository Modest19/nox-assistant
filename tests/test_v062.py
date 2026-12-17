import queue
import threading
import unittest
from unittest.mock import Mock, patch
from core import VoiceDialogue, WakeGate, Conversation, Intent, DIALOGUE_TIMEOUT
from nox import NoxApp

class DialogueTests(unittest.TestCase):
    def test_wait_for_speech_and_expire(self):
        d=VoiceDialogue()
        d.begin_turn()
        self.assertIsNone(d.advance(100))
        d.answered()
        self.assertIsNone(d.advance(105,busy=True))
        self.assertIsNone(d.advance(110))
        self.assertIsNone(d.advance(110.2))
        self.assertEqual(d.advance(110.3),'arm')
        self.assertAlmostEqual(d.deadline,150.3)
        self.assertIsNone(d.advance(150))
        self.assertEqual(d.advance(151),'expired')
        self.assertFalse(d.active)

    def test_followup_gate_is_one_shot(self):
        g=WakeGate()
        self.assertEqual(g.accept('Нокс, привет',100),('command','привет'))
        self.assertEqual(g.accept('а почему',101)[0],'ignored')
        g.arm(102,seconds=DIALOGUE_TIMEOUT)
        self.assertEqual(g.accept('а почему',140),('command','а почему'))
        self.assertEqual(g.accept('и еще',141)[0],'ignored')
        g.arm(150,seconds=DIALOGUE_TIMEOUT)
        self.assertEqual(g.accept('привет',191)[0],'ignored')

    def test_voice_turns_and_memory(self):
        a=NoxApp.__new__(NoxApp)
        a.cfg={'continuous_dialogue':True,'brain_enabled':True,'custom_apps':{},'speech_aliases':{}}
        a.events=queue.Queue();a.closing=False;a.mic_ready=True;a.mic_on=True
        a.dialogue=VoiceDialogue();a.gate=WakeGate();a.conversation=Conversation()
        a.listener=Mock();a.listener.generation=1;a.listener.calibrating=False
        a.speaker=Mock();a.speaker.busy=threading.Event()
        a.arm_button=Mock();a.root=Mock();a.status=Mock()
        a.voice_var=Mock();a.voice_var.get.return_value=False
        a.log=Mock();a.clear_clarification=Mock();a.pending_correction=None
        a.brain_call=None;a.brain_history=[];a.reply_seq=0;a.last_reply=''
        a.followup=False
        def heard(text,now):
            a.events.put(('heard',(1,(text,(),''))))
            with patch('nox.time.monotonic',return_value=now):a.poll()
        def advance(now):
            with patch('nox.time.monotonic',return_value=now):a.advance_dialogue()
        heard('Нокс сколько будет 2 плюс 3',100)
        self.assertEqual(a.last_reply,'Получается 5.')
        self.assertFalse(a.gate.active(100))
        a.speaker.busy.set();advance(101)
        self.assertFalse(a.gate.active(101))
        a.speaker.busy.clear();advance(102);advance(102.3)
        self.assertTrue(a.gate.active(103))
        heard('сколько будет 5 плюс 2',103)
        self.assertEqual(a.last_reply,'Получается 7.')
        self.assertEqual(len(a.brain_history),4)
        advance(104);advance(104.3)
        # A natural follow-up uses Ollama, not a second wake word.
        a.start_brain=Mock()
        heard('а как ты это посчитал',105)
        a.start_brain.assert_called_once_with('а как ты это посчитал')
        self.assertFalse(a.gate.active(105))
        call=Mock();a.brain_call=call
        a.finish_brain(call,'а как ты это посчитал',Intent('brain_answer','Я сложил числа.'),None)
        advance(106);advance(106.3)
        self.assertTrue(a.gate.active(107))
        heard('хватит',107)
        self.assertFalse(a.dialogue.active)
        self.assertFalse(a.gate.active(108))
        a.start_brain.reset_mock()
        heard('что еще',108)
        a.start_brain.assert_not_called()
        self.assertEqual(len(a.brain_history),6)

if __name__=='__main__':unittest.main()
