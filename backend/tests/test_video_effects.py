"""Video settings compatibility and real FFmpeg composition checks."""
import io
import shutil
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw, ImageStat
from pydantic import ValidationError
from backend.core.database import connection, initialize_schema
from backend.modules.contracts import SettingsPayload, SubtitlePreview
from backend.modules.settings.service import load_settings, save_settings
from backend.integrations.player import player_command, layout


class OverlaySettingsTests(unittest.TestCase):
    def test_local_background_only_uses_configured_effects_and_has_no_heading(self):
        from backend.integrations.video import VIDEO_DIMENSIONS
        for orientation, size in VIDEO_DIMENSIONS.items():
            with self.subTest(orientation=orientation), patch('backend.integrations.player.artwork', return_value=layout(*size)):
                command=player_command('ffmpeg',Path('cover.png'),Path('audio.wav'),Path('out.mp4'),orientation=orientation,duration=2,background_overlay_enabled=False,background_blur_enabled=False,background_blur_strength=100)
                graph=command[command.index('-filter_complex')+1]
                self.assertNotIn('gblur=',graph)
                self.assertNotIn('lutrgb=',graph)
                self.assertNotIn(',eq=',graph)
                self.assertNotIn('小琳爱读书的365天',graph)
                self.assertEqual(graph.count('drawtext='),1)
                command=player_command('ffmpeg',Path('cover.png'),Path('audio.wav'),Path('out.mp4'),orientation=orientation,duration=2,background_overlay_enabled=True,background_overlay_opacity=.25,background_blur_enabled=True,background_blur_strength=20)
                graph=command[command.index('-filter_complex')+1]
                self.assertIn('gblur=sigma=6',graph)
                self.assertIn('lutrgb=r=val*0.75:g=val*0.75:b=val*0.75',graph)

    def test_artwork_preserves_background_detail_and_color_in_all_ratios(self):
        from backend.integrations.player import artwork
        from backend.integrations.video import VIDEO_DIMENSIONS
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            cover=root/'cover.png'
            Image.new('RGB',(1080,1080),'navy').save(cover)
            for orientation,(width,height) in VIDEO_DIMENSIONS.items():
                with self.subTest(orientation=orientation):
                    background=Image.new('RGB',(width,height),'#356f98')
                    draw=ImageDraw.Draw(background)
                    for x in range(0,256,16):
                        draw.rectangle((x,0,x+7,159),fill='#c84936')
                    path=root/'background.png';background.save(path)
                    output=root/'out.mp4'
                    artwork(cover,output,width,height,path)
                    with Image.open(output.with_suffix('.background.png')) as image:
                        self.assertIsNone(ImageChops.difference(background.crop((0,0,256,160)),image.convert('RGB').crop((0,0,256,160))).getbbox())

    def test_stock_background_ignores_overlay_and_blur(self):
        with patch('backend.integrations.player.artwork', return_value=layout(1080,1920)):
            command=player_command('ffmpeg',Path('cover.png'),Path('audio.wav'),Path('out.mp4'),duration=2,stock_manifest=Path('stock.ffconcat'),background_overlay_enabled=True,background_overlay_opacity=1,background_blur_enabled=True,background_blur_strength=100)
        graph=command[command.index('-filter_complex')+1]
        self.assertNotIn('gblur=',graph)
        self.assertNotIn('lutrgb=',graph)

    def test_stock_preview_suppresses_local_effects(self):
        from backend.integrations.subtitle_preview import render_preview
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        command = MagicMock(return_value=['ffmpeg','out.mp4'])
        with patch('backend.integrations.player.player_command', command), patch('backend.integrations.local_covers.render_local_cover'), patch('backend.integrations.subtitle_preview.subprocess.run', return_value=SimpleNamespace(returncode=0,stdout=b'png',stderr=b'')):
            self.assertEqual(render_preview(SubtitlePreview(video_generation_method='stock',background_overlay_enabled=True,background_blur_enabled=True)),b'png')
        self.assertFalse(command.call_args.kwargs['background_overlay_enabled'])
        self.assertFalse(command.call_args.kwargs['background_blur_enabled'])

    def test_blur_defaults_and_validation(self):
        for model in (SettingsPayload, SubtitlePreview):
            self.assertFalse(model().background_blur_enabled)
            self.assertEqual(model().background_blur_strength, 20)
            for strength in (0, 20, 100):
                self.assertEqual(model(background_blur_strength=strength).background_blur_strength, strength)
            for strength in (-1, 101, float('nan'), float('inf')):
                with self.assertRaises(ValidationError):
                    model(background_blur_strength=strength)

    def test_defaults_and_validation(self):
        for model in (SettingsPayload, SubtitlePreview):
            self.assertTrue(model().background_overlay_enabled)
            self.assertEqual(model().background_overlay_opacity, .25)
            for opacity in (0, .25, 1):
                self.assertEqual(model(background_overlay_opacity=opacity).background_overlay_opacity, opacity)
            for opacity in (-.01, 1.01, float('nan')):
                with self.assertRaises(ValidationError):
                    model(background_overlay_opacity=opacity)

    def test_legacy_and_omitted_fields_preserve_saved_preferences(self):
        with tempfile.TemporaryDirectory() as directory:
            db = lambda: connection(Path(directory) / 'test.db')
            initialize_schema(db)
            settings = load_settings(db, SettingsPayload().model_dump())
            self.assertEqual(settings['background_overlay_opacity'], .25)
            self.assertFalse(settings['background_blur_enabled'])
            self.assertEqual(settings['background_blur_strength'], 20)
            saved = save_settings(db, settings, SettingsPayload(background_overlay_enabled=False, background_overlay_opacity=.63, background_blur_enabled=True, background_blur_strength=73))
            saved = save_settings(db, saved, SettingsPayload())
            loaded = load_settings(db, SettingsPayload().model_dump())
            self.assertFalse(loaded['background_overlay_enabled'])
            self.assertEqual(loaded['background_overlay_opacity'], .63)
            self.assertTrue(loaded['background_blur_enabled'])
            self.assertEqual(loaded['background_blur_strength'], 73)


@unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg required')
class PlayerRenderTests(unittest.TestCase):
    def test_white_controls_and_progress_advance_in_all_ratios(self):
        from backend.integrations.video import VIDEO_DIMENSIONS
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cover, audio = root/'cover.png', root/'audio.wav'
            Image.new('RGB', (1080,1080), 'black').save(cover)
            subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','sine=frequency=440:duration=1',str(audio)],check=True,capture_output=True)
            for orientation, (width,height) in VIDEO_DIMENSIONS.items():
                with self.subTest(orientation=orientation):
                    output = root/'render.mp4'
                    command = player_command('ffmpeg',cover,audio,output,orientation=orientation,duration=1)
                    subprocess.run(command,check=True,capture_output=True,timeout=30)
                    frames = []
                    for time in (0,.5):
                        result = subprocess.run(['ffmpeg','-v','error','-ss',str(time),'-i',str(output),'-frames:v','1','-f','image2pipe','-vcodec','png','pipe:1'],check=True,capture_output=True,timeout=10)
                        frames.append(Image.open(io.BytesIO(result.stdout)).convert('RGB'))
                    boxes = layout(width,height)
                    bar = boxes['footer']
                    track_width = round(min(width*.60,min(width,height)*.85))
                    left = (width-track_width)//2
                    for frame in frames:
                        x,y,w,h = boxes['wave']
                        # Inspect above the baseline to require visible white bars.
                        self.assertTrue(any(min(rgb)>230 for rgb in frame.crop((x,y,x+w,y+h-4)).getdata()))
                        self.assertTrue(any(min(rgb)>230 for rgb in frame.crop((left,bar-40,left+track_width,bar-10)).getdata()))
                    early = frames[0].getpixel((left+track_width//4,bar+1))
                    played = frames[1].getpixel((left+track_width//4,bar+1))
                    unplayed = frames[1].getpixel((left+track_width*3//4,bar+1))
                    self.assertGreater(min(played),230)
                    self.assertLess(max(played)-min(played),5)
                    self.assertGreater(min(played),max(early)+100)
                    self.assertGreater(min(played),max(unplayed)+100)

    def test_blur_strength_affects_only_local_backgrounds(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cover = root / 'cover.png'
            Image.new('RGB', (1080, 1080), (220, 180, 140)).save(cover)
            background = root / 'background.png'
            image = Image.new('RGB', (1920, 1920), 'white')
            draw = ImageDraw.Draw(image)
            for x in range(0, 1920, 384):
                draw.rectangle((x, 0, x + 191, 1919), fill='black')
            image.save(background)
            audio = root / 'audio.wav'
            with wave.open(str(audio), 'wb') as wav:
                wav.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))
                wav.writeframes(bytes(24000 * 2))
            stock = root / 'stock.mkv'
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-loop', '1', '-i', str(background), '-t', '1', '-c:v', 'ffv1', str(stock)], check=True, capture_output=True)
            manifest = root / 'stock.ffconcat'
            manifest.write_text("file '" + stock.as_posix() + "'\n", encoding='utf-8')
            for orientation in ('portrait', 'landscape'):
                for source in (None, manifest):
                    with self.subTest(orientation=orientation, stock=bool(source)):
                        frames = []
                        for enabled, strength in ((False, 100), (True, 0), (True, 20), (True, 100)):
                            output = root / 'render.mp4'
                            command = player_command('ffmpeg', cover, audio, output, orientation=orientation, stock_manifest=source, background_cover=background, duration=1, background_overlay_enabled=False, background_blur_enabled=enabled, background_blur_strength=strength)
                            png = root / 'frame.png'
                            subprocess.run(command[:-1] + ['-frames:v', '1', '-an', '-c:v', 'png', '-f', 'image2', str(png)], check=True, capture_output=True, timeout=30)
                            with Image.open(png) as frame:
                                frames.append(frame.convert('RGB'))
                        self.assertIsNone(ImageChops.difference(frames[0], frames[1]).getbbox())
                        contrasts = [sum(ImageStat.Stat(frame.crop((32, 32, 256, 256))).stddev) for frame in frames]
                        if source:
                            for frame in frames[1:]:
                                self.assertIsNone(ImageChops.difference(frames[0],frame).getbbox())
                            continue
                        self.assertGreater(contrasts[0], contrasts[2])
                        self.assertGreater(contrasts[2], contrasts[3])
                        x, y, _ = layout(*frames[0].size)['cover']
                        foreground = (x + 50, y + 50, x + 100, y + 100)
                        self.assertIsNone(ImageChops.difference(frames[0].crop(foreground), frames[3].crop(foreground)).getbbox())

    def test_real_background_mask_rotation_and_fixed_foreground(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cover = root / 'cover.png'
            Image.new('RGB', (1080,1080), (220,180,140)).save(cover)
            audio = root / 'audio.wav'
            with wave.open(str(audio), 'wb') as wav:
                wav.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))
                wav.writeframes(bytes(24000 * 2 * 2))
            stock = root / 'stock.mp4'
            subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','color=white:s=1920x1080:r=30','-t','2','-c:v','libx264','-pix_fmt','yuv420p',str(stock)], check=True, capture_output=True)
            manifest = root / 'stock.ffconcat'
            manifest.write_text("file '" + stock.as_posix() + "'\n", encoding='utf-8')
            for orientation in ('portrait', 'landscape'):
                for source in (None, manifest):
                    frames = []
                    for enabled, opacity in ((False,.63),(True,0),(True,.25),(True,1)):
                        output = root / 'render.mp4'
                        command = player_command('ffmpeg',cover,audio,output,orientation=orientation,stock_manifest=source,duration=2,background_overlay_enabled=enabled,background_overlay_opacity=opacity)
                        png = root / 'frame.png'
                        subprocess.run(command[:-1]+['-frames:v','1','-an','-c:v','png','-f','image2',str(png)], check=True, capture_output=True, timeout=30)
                        frames.append(Image.open(png).convert('RGB'))
                    self.assertLessEqual(max(abs(a-b) for a,b in zip(frames[0].getpixel((30,30)),frames[1].getpixel((30,30)))),3)
                    if source:
                        for frame in frames[1:]:
                            self.assertIsNone(ImageChops.difference(frames[0],frame).getbbox())
                        continue
                    bright = frames[1].getpixel((30,30))[0]
                    self.assertAlmostEqual(frames[2].getpixel((30,30))[0], bright*.75, delta=4)
                    self.assertLess(frames[3].getpixel((30,30))[0],4)
                    w,h=frames[0].size
                    x,y,size=layout(w,h)['cover']
                    self.assertLessEqual(max(abs(a-b) for a,b in zip(frames[0].getpixel((x+50,y+50)),frames[3].getpixel((x+50,y+50)))),3)
                command = player_command('ffmpeg',cover,audio,root/'motion.mp4',orientation=orientation,duration=2)
                subprocess.run(command,check=True,capture_output=True,timeout=45)
                images=[]
                for time in ('0','1'):
                    result=subprocess.run(['ffmpeg','-v','error','-ss',time,'-i',str(root/'motion.mp4'),'-frames:v','1','-f','image2pipe','-vcodec','png','pipe:1'],check=True,capture_output=True)
                    images.append(Image.open(io.BytesIO(result.stdout)).convert('RGB'))
                dx,dy,ds=layout(*images[0].size)['disc']
                region=(dx+int(ds*.78),dy+int(ds*.30),dx+int(ds*.92),dy+int(ds*.60))
                self.assertGreater(sum(ImageStat.Stat(ImageChops.difference(images[0].crop(region),images[1].crop(region))).mean),1)
                center=(dx+ds//2,dy+ds//2)
                self.assertLess(sum(abs(a-b) for a,b in zip(images[0].getpixel(center),images[1].getpixel(center))),12)
                with Image.open((root/'motion.mp4').with_suffix('.layer.png')) as layer:
                    self.assertIsNone(layer.crop((0,0,layer.width,round(layer.height*.10))).getbbox())
                    self.assertIsNone(layer.crop((0,layer.height-120,layer.width,layer.height)).getbbox())

    def test_silent_clean_voice_keeps_spectrum_quiet_over_playing_music(self):
        import math, struct
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cover = root/'cover.png'
            Image.new('RGB',(1080,1080),'#d9dcc4').save(cover)
            mixed, voice = root/'mixed.wav', root/'voice.wav'
            for path, silent in ((mixed,False),(voice,True)):
                with wave.open(str(path),'wb') as audio:
                    audio.setparams((1,2,24000,0,'NONE','not compressed'))
                    audio.writeframes(bytes(48000) if silent else b''.join(struct.pack('<h',int(18000*math.sin(2*math.pi*440*i/24000))) for i in range(24000)))
            frames=[]
            for source in (voice,None):
                output=root/('voice.mp4' if source else 'mixed.mp4')
                command=player_command('ffmpeg',cover,mixed,output,duration=1,spectrum_audio=source)
                png=output.with_suffix('.png')
                subprocess.run(command[:-1]+['-frames:v','1','-an','-c:v','png','-f','image2',str(png)],check=True,capture_output=True,timeout=30)
                with Image.open(png) as image:
                    x,y,w,h=layout(*image.size)['wave']
                    frames.append(image.convert('RGB').crop((x,y,x+w,y+h)))
            self.assertGreater(sum(ImageStat.Stat(ImageChops.difference(*frames)).mean),1)
