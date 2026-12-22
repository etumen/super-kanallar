import unittest
from unittest.mock import patch
import refresh as r

class Tests(unittest.TestCase):
    def setUp(self):
        self.text='#EXTM3U\n#EXTINF:-1,TV 1\nhttps://old.example/a\n#EXTINF:-1,TV 2\nhttps://old.example/b\n'
        self.src=r.parse(self.text.replace('old.', 'new.'))[1]

    def test_preserve(self):
        for state in ['TLS','HTTP 403','DNS','timeout','OK']:
            self.assertEqual(r.refresh(self.text,[self.src],lambda row:state)[0],self.text)

    def test_exact(self):
        out,stats,_=r.refresh(self.text,[self.src[:1]],lambda row:'OK' if 'new.' in row.link else 'DNS')
        self.assertIn('new.example/a',out)
        self.assertIn('old.example/b',out)
        self.assertEqual(stats['updated'],1)
        self.assertNotEqual(r.key('Tv8'),r.key('Tv8,5'))

    def test_per_entry(self):
        self.src[0].headers={'Origin':'https://media.example'}
        out=r.refresh(self.text,[self.src],lambda row:'OK' if row.headers else 'TLS')[0]
        a,b=r.parse(out)[1]
        self.assertEqual(a.headers,self.src[0].headers)
        self.assertFalse(b.headers)

    def test_empty(self):
        for text in ['','#EXTM3U','#EXTINF:-1,Only','<html>']:
            with self.assertRaises(ValueError):
                r.parse(text)

    def test_nonpublic(self):
        for host in ('127.0.0.1','::1','169.254.169.254','192.168.0.1'):
            with self.assertRaises(ValueError):
                r.address(host)

    def test_media(self):
        u='https://media.example/m.m3u8'
        for data,expected in [(b'<html>','not media'),((b'G'+b'\0'*187)*4,'OK')]:
            r.probe.cache_clear()
            with patch.object(r,'fetch',side_effect=[(u,b'#EXTM3U\n#EXTINF:1,\na.ts'),(u,data)]):
                self.assertEqual(r.probe(u,()),expected)

if __name__=='__main__':
    unittest.main()
