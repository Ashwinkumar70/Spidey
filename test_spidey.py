import assistant as app
import json, unittest
from unittest.mock import patch, MagicMock

class Tests(unittest.TestCase):
    def test_demo(self):
        with patch.object(app,'KEY',''):
            self.assertIn('வணக்கம்',app.answer('வணக்கம்','ta',False))
            self.assertIn('Demo',app.answer('Explain Java','en',True))
            self.assertIn('Local time',app.answer('Time','en',False))
    def test_api(self):
        response=MagicMock()
        response.__enter__.return_value.read.return_value=b'{"output":[{"content":[{"type":"output_text","text":"ok"}]}]}'
        with patch.object(app,'KEY','dummy'), patch('urllib.request.urlopen',return_value=response) as call:
            self.assertEqual(app.answer('Java na enna','ta',False),'ok')
            body=json.loads(call.call_args.args[0].data)
            self.assertIn('Reply in Tamil',body['instructions'])
            self.assertFalse(body['store'])
if __name__=='__main__': unittest.main()
