import json
import tempfile
import unittest
from pathlib import Path
from backend.integrations.subtitles import clean_caption, write_subtitle_files, prepare_cues
from backend.modules.contracts import SubtitleStyle
from backend.integrations.subtitle_burn import render_burn_ass


class PlayerSubtitleTests(unittest.TestCase):
    def test_punctuation_and_protected_tokens(self):
        self.assertEqual(clean_caption("《你好》，世界！ 3.14 don't well-known. Hello,world!"), "你好世界 3.14 don't well-known Hello world")

    def test_word_timestamps_and_all_export_formats(self):
        cues = [{"start": 1, "end": 4, "text": "你好，世界！", "words": [{"word": "你好，", "start": 1, "end": 2}, {"word": "世界！", "start": 3, "end": 4}]}]
        with tempfile.TemporaryDirectory() as directory:
            paths = write_subtitle_files(Path(directory)/'audio.wav', cues)
            payload = json.loads(paths['json'].read_text(encoding='utf-8'))
            self.assertEqual(payload['text'], '你好世界')
            self.assertEqual([(s['start'], s['end']) for s in payload['segments']], [(1, 2), (3, 4)])
            self.assertEqual(payload['segments'][0]['words'][0]['word'], '你好')
            self.assertNotIn('，', paths['srt'].read_text(encoding='utf-8'))
            self.assertEqual(paths['txt'].read_text(encoding='utf-8'), '你好\n世界\n')

    def test_blank_tokens_removed_and_legacy_span_preserved(self):
        cues = prepare_cues([{'start': 0, 'end': 1, 'text': '！？'}, {'start': 2, 'end': 10, 'text': '这是需要分成若干短句的历史字幕内容用于验证原有时间范围保持完整'}])
        self.assertEqual(cues[0]['start'], 2)
        self.assertEqual(cues[-1]['end'], 10)
        self.assertTrue(all(len(cue['text']) <= 16 for cue in cues))

    def test_caption_anchors_are_inside_separate_regions(self):
        for width, height, position in [(1920,1080,'960,825'), (1080,1920,'540,1290'), (1080,1440,'540,975'), (1440,1080,'720,810')]:
            ass = render_burn_ass('1\n00:00:01,000 --> 00:00:02,000\n你好，世界！\n',width,height,'Source Han Serif SC',SubtitleStyle().model_dump())
            self.assertIn('{' + '\\pos(' + position + ')}你好世界', ass)
            self.assertNotIn('{{', ass)

    def test_all_player_regions_fit_new_ratio_templates(self):
        from backend.integrations.player import layout
        from backend.integrations.video import VIDEO_DIMENSIONS
        from backend.modules.contracts import SubtitlePreview
        for orientation in ('portrait', 'landscape', '3:4', '4:3'):
            self.assertEqual(SubtitlePreview(orientation=orientation).orientation, orientation)
            width, height = VIDEO_DIMENSIONS[orientation]
            boxes = layout(width, height)
            for key in ('cover', 'disc', 'caption', 'wave'):
                x,y,w,*rest = boxes[key]
                h = rest[0] if rest else w
                self.assertGreaterEqual(x, 0)
                self.assertGreaterEqual(y, 0)
                self.assertLessEqual(x+w, width)
                self.assertLessEqual(y+h, height)
            self.assertLess(boxes['footer']+2, height)
            cx, cy, size = boxes['cover']
            dx, dy, disc_size = boxes['disc']
            self.assertEqual((cx+dx+disc_size)/2, width/2)
            x,y,w,h = boxes['caption']
            self.assertEqual(x+w/2, width/2)
            self.assertGreater(y, max(cy+size,dy+disc_size))
            self.assertGreater(boxes['wave'][1], y+h)
            self.assertGreater(boxes['footer']-42, boxes['wave'][1]+boxes['wave'][3])

    def test_clean_voice_drives_spectrum_while_output_keeps_mixed_audio(self):
        from unittest.mock import patch
        from backend.integrations.player import layout, player_command
        with patch('backend.integrations.player.artwork', return_value=layout(1080,1920)):
            command = player_command('ffmpeg',Path('cover.png'),Path('mixed.wav'),Path('out.mp4'),spectrum_audio=Path('voice.wav'),duration=10)
        graph = command[command.index('-filter_complex')+1]
        self.assertIn('[1:a]anull[aout]', graph)
        self.assertIn('[4:a]anull[spectrum]', graph)
        self.assertIn('rotate=2*PI*t/40', graph)
        self.assertIn('averaging=6', graph)
        self.assertNotIn('eq=brightness', graph)
        self.assertEqual(command[command.index('-map')+3], '[aout]')
        self.assertIn('voice.wav', command)

    def test_short_last_subtitle_line_is_balanced_without_losing_text(self):
        from backend.integrations.subtitle_burn import wrap_subtitle_text, text_units
        text = '欢迎来到小琳爱读书的三百六十五天'
        lines = wrap_subtitle_text(text,15)
        self.assertEqual(''.join(lines),text)
        self.assertEqual(len(lines),2)
        self.assertGreaterEqual(min(map(text_units,lines)),6)
        self.assertLessEqual(max(map(text_units,lines)),15)
