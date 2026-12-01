import asyncio
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from PIL import Image

from backend.integrations.chapters import generate_chapters
from backend.integrations.player import player_command
from backend.integrations.video import VIDEO_DIMENSIONS
from backend.modules.prompts.singletons import DEFAULT_SINGLETONS


class ChapterGenerationTests(unittest.TestCase):
    def test_custom_chapter_prompt_is_sent_to_the_model(self):
        with tempfile.TemporaryDirectory() as directory:
            srt = Path(directory)/'narration.srt'
            srt.write_text('1\n00:00:00,000 --> 00:00:01,000\n解说内容\n',encoding='utf-8')
            llm = AsyncMock(return_value='{"chapters":[{"title":"开篇","start_index":0}]}')
            asyncio.run(generate_chapters(srt,{},llm,prompt='按主题变化提炼简短章节标题'))
            self.assertEqual(llm.await_args.args[0][0]['content'],'按主题变化提炼简短章节标题')

    def test_zero_duration_cues_are_not_offered_as_chapter_boundaries(self):
        with tempfile.TemporaryDirectory() as directory:
            srt = Path(directory)/'narration.srt'
            srt.write_text('1\n00:00:00,000 --> 00:00:00,000\n无效开头\n\n2\n00:00:00,200 --> 00:00:01,500\n故事开场\n\n3\n00:00:01,500 --> 00:00:01,500\n无效中段\n\n4\n00:00:02,750 --> 00:00:04,000\n权力转移\n\n5\n00:00:04,000 --> 00:00:04,000\n无效结尾\n',encoding='utf-8')
            llm = AsyncMock(return_value='{"chapters":[{"title":"开篇","start_index":0},{"title":"转折","start_index":1}]}')
            chapters = asyncio.run(generate_chapters(srt, {}, llm))
            self.assertEqual(json.loads(llm.await_args.args[0][1]['content']), [{'index':0,'text':'故事开场'}, {'index':1,'text':'权力转移'}])
            self.assertEqual(chapters, [{'title':'开篇','start':0}, {'title':'转折','start':2.75}])

    def test_chapter_times_come_from_subtitles_and_invalid_model_output_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            srt = Path(directory)/'narration.srt'
            srt.write_text('1\n00:00:00,200 --> 00:00:01,500\n故事开场\n\n2\n00:00:02,750 --> 00:00:04,000\n权力转移\n', encoding='utf-8')
            entries = [{'title': '开篇', 'start_index': 0}, {'title': '权力转移', 'start_index': 1}]
            llm = AsyncMock(return_value='```json\n'+json.dumps({'chapters': entries})+'\n```')
            chapters = asyncio.run(generate_chapters(srt, {}, llm))
            self.assertEqual(chapters, [{'title': '开篇', 'start': 0.0}, {'title': '权力转移', 'start': 2.75}])
            prompt = json.loads(llm.await_args.args[0][1]['content'])
            self.assertEqual(prompt[1], {'index': 1, 'text': '权力转移'})
            self.assertEqual(llm.await_args.args[2], '章节生成')
            self.assertEqual(llm.await_args.args[0][0]['content'],DEFAULT_SINGLETONS['chapter_generation'])
            for invalid in ([], entries*3, [entries[1]], [entries[0], entries[0]],
                            [{'title': '', 'start_index': 0}], [{'title': '序', 'start_index': 0}], [{'title': 'a'*7, 'start_index': 0}],
                            [{'title': '换\n行', 'start_index': 0}], [{'title': '开篇', 'start_index': True}],
                            [entries[0], {'title': '结语', 'start_index': 99}]):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    asyncio.run(generate_chapters(srt, {}, AsyncMock(return_value=json.dumps({'chapters': invalid}))))
            for invalid in (None, '', 'not json', '[]', '{}', '{"chapters":null}'):
                with self.subTest(response=invalid), self.assertRaises(ValueError):
                    asyncio.run(generate_chapters(srt, {}, AsyncMock(return_value=invalid)))


class ChapterTimingTests(unittest.TestCase):
    def test_out_of_range_and_non_increasing_chapters_are_still_rejected(self):
        from backend.integrations.chapters import chapters_for_duration
        for starts in ((0,-.1), (0,1.1), (0,.8,.7), (0,1,.5), (0,.5,.5), (0,float('nan')), (0,float('inf'))):
            with self.subTest(starts=starts), self.assertRaises(ValueError):
                chapters_for_duration([{'title':'章节','start':start} for start in starts],1)

    def test_chapter_at_audio_endpoint_is_ignored_without_mutating_saved_chapters(self):
        from unittest.mock import patch
        from backend.integrations.player import layout
        chapters = [{'title':'正文','start':0}, {'title':'结尾','start':1}]
        with tempfile.TemporaryDirectory() as directory, patch('backend.integrations.player.artwork',return_value=layout(1080,1920)):
            output = Path(directory)/'render.mp4'
            command = player_command('ffmpeg',Path('cover.png'),Path('audio.wav'),output,duration=1,chapters=chapters)
            graph = command[command.index('-filter_complex')+1]
            self.assertIn('chapter_track0',graph)
            self.assertNotIn('chapter_progress1',graph)
            self.assertEqual(output.with_suffix('.chapter-1.txt').read_text(encoding='utf-8'),'正文')
            self.assertFalse(output.with_suffix('.chapter-2.txt').exists())
        self.assertEqual(len(chapters),2)


@unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg required')
class ChapterRenderTests(unittest.TestCase):
    def test_all_titles_and_dividers_stay_visible_on_translucent_banner_in_all_ratios(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cover, audio = root/'cover.png', root/'audio.wav'
            Image.new('RGB', (1080,1080), '#8090a0').save(cover)
            subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','sine=frequency=440:duration=2',str(audio)],check=True,capture_output=True)
            titles = ['故事从此开始', '理想中的规则', '权力如何变化', '承诺为何失效', '回望最初愿望']
            chapters = [{'title':title,'start':index*.4} for index,title in enumerate(titles)]
            for orientation, (width,height) in VIDEO_DIMENSIONS.items():
                with self.subTest(orientation=orientation):
                    output = root/f'{orientation.replace(":", "-")}.mp4'
                    command = player_command('ffmpeg', cover, audio, output, orientation=orientation, duration=2, chapters=chapters, background_overlay_enabled=False)
                    subprocess.run(command,check=True,capture_output=True,timeout=30)
                    frames = []
                    for time in (.1,.9):
                        result = subprocess.run(['ffmpeg','-v','error','-ss',str(time),'-i',str(output),'-frames:v','1','-f','image2pipe','-vcodec','png','pipe:1'],check=True,capture_output=True,timeout=10)
                        frames.append(Image.open(io.BytesIO(result.stdout)).convert('RGB'))
                    left, top = round(width*.06), round(height*.035)
                    banner_width = width-2*left
                    for index,title in enumerate(titles):
                        x = left+round(index*banner_width/5)
                        right = left+round((index+1)*banner_width/5)
                        self.assertEqual(output.with_suffix(f'.chapter-{index+1}.txt').read_text(encoding='utf-8'),title)
                        for frame in frames:
                            self.assertTrue(any(min(rgb)>230 for rgb in frame.crop((x+10,top+12,right-10,top+52)).getdata()),title)
                        if index:
                            divider = frames[0].getpixel((x,top+30))
                            adjacent = frames[0].getpixel((x+5,top+30))
                            self.assertGreater(min(divider),max(adjacent)+40)
                    first = left+round(banner_width*.15)
                    early = frames[0].getpixel((first,top+58))
                    played = frames[1].getpixel((first,top+58))
                    self.assertGreater(min(played),min(early)+15)
                    unplayed = frames[0].getpixel((left+banner_width-8,top+58))
                    background = frames[0].getpixel((left+banner_width-8,top-5))
                    self.assertGreater(min(unplayed),25)
                    self.assertLess(max(unplayed),min(background)*.75)
            command = player_command('ffmpeg',cover,audio,root/'disabled.mp4',duration=2)
            self.assertNotIn('chapter_track', command[command.index('-filter_complex')+1])
            self.assertFalse((root/'disabled.chapter-1.txt').exists())

    def test_legacy_long_titles_are_preserved_and_fit_their_cells(self):
        from unittest.mock import patch
        from backend.integrations.player import layout
        with tempfile.TemporaryDirectory() as directory, patch('backend.integrations.player.artwork',return_value=layout(1080,1920)):
            output = Path(directory)/'legacy.mp4'
            title = "开篇: 100% '选择'"
            chapters = [{'title':title,'start':index} for index in range(6)]
            command = player_command('ffmpeg',Path('cover.png'),Path('audio.wav'),output,duration=6,chapters=chapters)
            graph = command[command.index('-filter_complex')+1]
            self.assertNotIn('fontsize=26:',graph)
            self.assertIn('expansion=none',graph)
            self.assertEqual(output.with_suffix('.chapter-6.txt').read_text(encoding='utf-8'),title)
