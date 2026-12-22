import unittest
from unittest.mock import patch
import sporb_fallback as f

TEXT = '#EXTM3U\n#EXT-X-REFERER:https://example.org\n\n#EXTINF:-1,Trt Spor\nhttps://example.org/a\n#EXTINF:-1,Gs Tv\nhttps://example.org/b\n'
URL = 'https://vavoo.to/live2/play/123.m3u8'


class Backup(unittest.TestCase):
    def test_filter(self):
        data = [dict(group='Turkey', name=name, url=URL) for name in
                ('GS TV HD', 'GS TV HD', 'GS TV MATCH TIME')]
        data.extend([dict(group='UK', name='Other', url=URL),
                     dict(group='Turkey', name='Fake', url=URL+'?secret=1')])
        self.assertEqual(f.directory(data), {'gstv': [URL]})
        self.assertNotEqual(f.channel('Tabii Spor 1'), f.channel('Tabii Spor 11'))

    def test_slots(self):
        for verdict in ('OK', 'no audio'):
            out, changes = f.fallback(TEXT, [1], lambda _: 'OK', lambda _: verdict,
                                      lambda: {'gstv': [URL]})
            self.assertEqual(bool(changes), verdict == 'OK')
            if changes:
                a, b = f.r.parse(out)[1]
                self.assertEqual(a, f.r.parse(TEXT)[1][0])
                self.assertEqual((b.link, b.headers['Referer']), (URL, ''))
            else:
                self.assertEqual(out, TEXT)

    def test_language(self):
        streams = [dict(codec_type='video', codec_name='h264'),
                   dict(codec_type='audio', codec_name='aac')]
        for lang in ('', 'eng', 'tur'):
            streams[1]['tags'] = {'language': lang}
            self.assertEqual(f.check_language(streams) == 'OK', lang == 'tur')

    def test_precedence(self):
        for first, second, expected in [('OK','OK',0), ('timeout','timeout',0),
                                         ('DNS','OK',0), ('DNS','DNS',1)]:
            with patch.object(f.r, 'status', side_effect=lambda row: first if row.link.endswith('/b') else 'OK'), \
                 patch.object(f.r.probe, '__wrapped__', return_value=second), \
                 patch.object(f, 'fallback', side_effect=lambda text, pending: (text, {})) as backup:
                out, stats, _ = f.renew(TEXT, [])
                self.assertEqual(len(backup.call_args.args[1]), expected)
                self.assertEqual(out, TEXT)
                fresh = f.r.parse(TEXT.replace('/b','/c'))[1]
                out, stats, _ = f.renew(TEXT, [fresh])
                self.assertFalse(backup.call_args.args[1])
                self.assertEqual(stats['updated'], expected)

    def test_outage(self):
        with patch.object(f.r, 'status', return_value='DNS'), \
             patch.object(f.r.probe, '__wrapped__', return_value='DNS'):
            self.assertRaises(ValueError, f.renew, TEXT, [])
        def offline():
            raise OSError()
        self.assertEqual(f.fallback(TEXT, [1], load=offline), (TEXT, {}))
