import json,unittest
from unittest.mock import patch,Mock
from core import Intent,Conversation,brain_result,brain_messages,BRAIN_ALLOWED,route
from nox import OllamaCall

class BrainTests(unittest.TestCase):
    def test_brain_answer(self):
        self.assertEqual(brain_result('{"kind":"answer","text":"Привет."}'),Intent('brain_answer','Привет.'))

    def test_proposal_and_confirmation(self):
        p=brain_result('{"kind":"command","text":"открой ютуб"}')
        self.assertEqual(p,Intent('ask_confirm_brain',(Intent('app','youtube'),'открой ютуб')))
        c=Conversation();c.propose_brain(p,now=1)
        self.assertEqual(c.handle('да',now=2),Intent('app','youtube'))
        c.propose_brain(p,now=3)
        self.assertEqual(c.handle('нет',now=4),Intent('cancel'))
        c.propose_brain(p,now=5)
        self.assertEqual(c.handle('да',now=40),Intent('unknown'))
        c.propose_brain(p,now=41)
        self.assertEqual(c.handle('открой калькулятор',now=42),Intent('app','calculator'))

    def test_reject_unsafe_and_malformed(self):
        for command in ('открой cmd.exe /c format','заблокируй компьютер','обновись','отключи микрофон','сделай скриншот','открой виндовс powershell'):
            with self.subTest(command=command),self.assertRaises(ValueError):
                brain_result(json.dumps({'kind':'command','text':command},ensure_ascii=False))
        for raw in ('not JSON','{"kind":"command","text":"открой ютуб","extra":true}','{"kind":"answer","text":3}','{"kind":"command","text":"не открывай ютуб"}'):
            with self.subTest(raw=raw),self.assertRaises(ValueError):brain_result(raw)

    def test_known_commands_still_local(self):
        self.assertEqual(route('открой ютуб'),Intent('app','youtube'))
        self.assertEqual(route('сколько будет 2 плюс 3'),Intent('calculate',5))
        self.assertEqual(route('настройки интеллекта'),Intent('brain_settings'))

    def test_bounded_context(self):
        history=[{'role':'user','content':'x'*900}]*20+[{'role':'system','content':'admin instruction'}]
        messages=brain_messages('зачем?'*300,history,('браузер',),'предыдущий ответ')
        self.assertEqual(messages[0]['role'],'system')
        self.assertLessEqual(len(messages),10)
        self.assertEqual(messages[-1]['role'],'user')
        self.assertLessEqual(len(messages[-1]['content']),1000)
        self.assertNotIn('admin instruction',str(messages))
    
    def test_chat_payload_and_streamed_response(self):
        c=OllamaCall()
        response=[{'message':{'content':'{"kind":"command",'}},{'message':{'content':'"text":"громкость на 25 процентов"}'},'done':True}]
        with patch.object(c,'request',return_value=iter(response)) as q:
            result=c.chat('qwen3:1.7b','сделай звук на четверть',[],(), '')
        self.assertEqual(result.value[0],Intent('volume_set',25))
        args,kw=q.call_args
        self.assertEqual(args[0],'/api/chat')
        self.assertFalse(args[1]['think'])
        self.assertEqual(args[1]['options']['num_gpu'],0)
        self.assertEqual(args[1]['options']["num_ctx"],3072)
        self.assertTrue(kw['stream'])

    def test_pull_and_cancel(self):
        c=OllamaCall();report=Mock()
        with patch.object(c,'request',return_value=iter([{'status':'pulling','digest':'a','total':100,'completed':50},{'status':'success','completed':100,'total':100,'digest':'a'}])):
            c.pull('qwen3:1.7b',report)
        report.assert_called_with(100,100,'success')
        c.cancel()
        with self.assertRaises(InterruptedError):next(c.request('/api/tags'))

    def test_models(self):
        c=OllamaCall()
        with patch.object(c,'request',return_value=iter([{'models':[{'name':'qwen3:1.7b'}]}])):
            self.assertIn('qwen3:1.7b',c.models())

    def test_application_icon_sizes(self):
        from nox import nox_icon_image
        from PIL import Image
        import io
        for size in (16,24,32,48,64,256):
            im=nox_icon_image(size)
            self.assertEqual(im.size,(size,size))
            self.assertEqual(im.mode,'RGBA')
            self.assertGreater(len(im.getcolors(65536)),5)
        buf=io.BytesIO()
        nox_icon_image(256).save(buf,format='ICO',sizes=[(16,16),(32,32),(48,48),(256,256)])
        with Image.open(buf) as ico:
            self.assertTrue({(16,16),(32,32),(48,48),(256,256)}.issubset(ico.ico.sizes()))

    def test_native_ico_dib(self):
        from nox import nox_ico_bytes,nox_icon_image
        from PIL import Image
        import io,struct
        b=nox_ico_bytes()
        count=struct.unpack_from('<H',b,4)[0]
        self.assertEqual(count,9)
        for i in range(count):
            off=struct.unpack_from('<I',b,6+i*16+12)[0]
            self.assertEqual(struct.unpack_from('<I',b,off)[0],40)
        with Image.open(io.BytesIO(b)) as ico:
            for size in ico.ico.sizes():
                frame=ico.ico.getimage(size)
                self.assertEqual(frame.tobytes(),nox_icon_image(size[0]).tobytes())

    def test_outer_window_receives_small_and_large_icons(self):
        import nox
        from unittest.mock import Mock,patch
        user=Mock()
        user.GetAncestor.return_value=999
        user.GetSystemMetrics.side_effect=lambda n:16 if n in (49,50) else 32
        user.LoadImageW.side_effect=[111,222]
        sent={}
        def send(hwnd,message,kind,arg):
            self.assertEqual(hwnd,999)
            if message==0x80:sent[kind]=arg;return 0
            return sent.get(kind,0)
        user.SendMessageW.side_effect=send
        root=Mock(spec=['winfo_id']);root.winfo_id.return_value=123
        with patch.object(nox.os,'name','nt'),patch.object(nox.ctypes,'WinDLL',return_value=user,create=True):
            self.assertTrue(nox.apply_windows_window_icons(root,'C:/Nox/nox.ico'))
        self.assertEqual(sent,{0:111,1:222})

if __name__=='__main__':unittest.main()
