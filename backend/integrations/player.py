"""Shared record-player artwork and FFmpeg composition."""
from pathlib import Path
import math
import os
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
from backend.integrations.fonts import FONTS_DIR


def layout(width, height):
    if (width, height) == (1440, 1080):
        return dict(cover=(345, 210, 430), disc=(645, 200, 450), caption=(240, 690, 960, 240), wave=(520, 945, 400, 28), footer=1025)
    if (width, height) == (1080, 1440):
        return dict(cover=(175, 320, 420), disc=(465, 310, 440), caption=(100, 855, 880, 240), wave=(320, 1235, 440, 32), footer=1315)
    if width > height:
        return dict(cover=(545, 180, 480), disc=(875, 170, 500), caption=(420, 710, 1080, 230), wave=(744, 945, 432, 28), footer=1020)
    return dict(cover=(125, 510, 480), disc=(455, 500, 500), caption=(100, 1170, 880, 240), wave=(300, 1665, 480, 32), footer=1745)


def artwork(cover: Path, output: Path, width: int, height: int, background_cover: Path | None = None, record_label_image_id: str | None = None):
    box = layout(width, height)
    with Image.open(cover) as source:
        source = source.convert('RGB')
        with Image.open(background_cover or cover) as bg_source:
            background = ImageOps.fit(bg_source.convert('RGB'), (width, height))
        layer = Image.new('RGBA', (width, height))
        x, y, size = box['cover']
        panel = Image.new('RGB', (size, size), '#e9e4d6')
        fitted = ImageOps.contain(source, (size, size))
        panel.paste(fitted, ((size-fitted.width)//2, (size-fitted.height)//2))
        mask = Image.new('L', (size,size)); ImageDraw.Draw(mask).rounded_rectangle((0,0,size-1,size-1),radius=12,fill=255)
        disc_size = box['disc'][2]
        disc = Image.new('RGBA', (disc_size, disc_size))
        light = Image.new('RGBA', (disc_size, disc_size))
        dp, lp = disc.load(), light.load()
        center = disc_size / 2
        for py in range(disc_size):
            for px in range(disc_size):
                rx, ry = px-center, py-center
                radius = math.hypot(rx, ry) / center
                if radius >= 1:
                    continue
                theta = math.atan2(ry, rx)
                groove = 5 * math.sin(radius * disc_size * 2.8)
                shade = int(15 + 14 * (1-radius) + groove)
                dp[px, py] = (shade, shade+1, shade+4, min(255, int((1-radius)*center*255)))
                reflection = max(0, math.cos(theta + .65)) ** 18 + .4 * max(0, math.cos(theta - 2.2)) ** 32
                lp[px, py] = (175, 191, 210, int(reflection * 65 * radius))
        disc = Image.alpha_composite(disc, light)
        texture = ImageDraw.Draw(disc)
        for inset, start, end in ((12, 18, 76), (21, 24, 65), (34, 155, 197), (42, 161, 188), (58, 280, 307)):
            texture.arc((inset, inset, disc_size-inset-1, disc_size-inset-1), start, end, fill=(66, 72, 82, 255), width=2)
        dx, dy, _ = box['disc']
        shadow = Image.new('RGBA', layer.size)
        ImageDraw.Draw(shadow).ellipse((dx+4,dy+12,dx+disc_size+4,dy+disc_size+12),fill=(0,0,0,100))
        # Keep the shadow behind the rotating disc.
        background = Image.alpha_composite(background.convert('RGBA'), shadow.filter(ImageFilter.GaussianBlur(12))).convert('RGB')
        from backend.integrations.record_labels import label_path
        label_size = round(disc_size * .34)
        with Image.open(label_path(record_label_image_id)) as original:
            label = ImageOps.fit(original.convert('RGBA'), (label_size,label_size))
        from PIL import ImageChops
        circle=Image.new('L',label.size)
        ImageDraw.Draw(circle).ellipse((0,0,label_size-1,label_size-1),fill=255)
        label.putalpha(ImageChops.multiply(label.getchannel('A'),circle))
        layer.alpha_composite(label,(dx+(disc_size-label_size)//2,dy+(disc_size-label_size)//2))
        cover_shadow = Image.new('RGBA', layer.size)
        ImageDraw.Draw(cover_shadow).rounded_rectangle((x+6,y+12,x+size+6,y+size+12),radius=12,fill=(28,40,29,55))
        layer = Image.alpha_composite(cover_shadow.filter(ImageFilter.GaussianBlur(14)), layer)
        layer.paste(panel,(x,y),mask)
    background.save(output.with_suffix('.background.png'))
    layer.save(output.with_suffix('.layer.png'));disc.save(output.with_suffix('.disc.png'))
    return box


def player_command(ffmpeg, cover, narration, output, *, orientation='portrait', stock_manifest=None, subtitles=None, subtitle_style=None, background_overlay_enabled=True, background_overlay_opacity=.25, background_blur_enabled=False, background_blur_strength=20, duration=None, background_cover=None, record_label_image_id=None, spectrum_audio=None, chapters=None, **kwargs):
    from backend.integrations.video import probe_audio_duration, VIDEO_DIMENSIONS
    from backend.integrations.subtitle_burn import burn_subtitle_filter
    duration=duration or probe_audio_duration(narration)
    if not duration or duration<=0:raise RuntimeError('无法读取配音时长')
    w,h=VIDEO_DIMENSIONS[orientation]
    b=artwork(cover,output,w,h,background_cover,record_label_image_id)
    command=[ffmpeg,'-y','-filter_complex_threads',str(min(8, os.cpu_count() or 1))]
    if stock_manifest:command+=['-stream_loop','-1','-f','concat','-safe','0','-i',str(stock_manifest)]
    else:command+=['-loop','1','-framerate','30','-i',str(output.with_suffix('.background.png'))]
    command+=['-i',str(narration),'-loop','1','-framerate','30','-i',str(output.with_suffix('.disc.png')),'-loop','1','-framerate','30','-i',str(output.with_suffix('.layer.png'))]
    separate_spectrum = spectrum_audio is not None and spectrum_audio != narration
    if separate_spectrum:
        command+=['-i',str(spectrum_audio)]
    filters=[]
    base=f'[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1'
    if stock_manifest:base+=',eq=saturation=0.5,colorbalance=bs=0.15'
    if not stock_manifest and background_blur_enabled and background_blur_strength > 0:
        base += f',gblur=sigma={background_blur_strength * .3:g}'
    if not stock_manifest and background_overlay_enabled:
        brightness = 1 - background_overlay_opacity
        base += f',lutrgb=r=val*{brightness}:g=val*{brightness}:b=val*{brightness}'
    filters.append(base+'[bg]')
    dx,dy,ds=b['disc'];wx,wy,ww,wh=b['wave']
    filters+=['[2:v]format=rgba,rotate=2*PI*t/40:c=none[disc]',f'[bg][disc]overlay={dx}:{dy}:shortest=1[record]','[record][3:v]overlay=0:0:shortest=1[art]']
    filters += ['[1:a]anull[aout]', '[4:a]anull[spectrum]'] if separate_spectrum else ['[1:a]asplit=2[aout][spectrum]']
    filters += [f"[spectrum]aformat=channel_layouts=mono,showfreqs=s={ww}x{wh}:r=30:mode=bar:ascale=log:fscale=log:win_size=1024:averaging=6:colors=white,format=rgba,colorkey=black:0.04:0.1,geq=r=255:g=255:b=255:a='if(lt(mod(X,8),3),0,alpha(X,Y))',split[wave][wave_shadow]", '[wave_shadow]colorchannelmixer=rr=0:gg=0:bb=0:aa=0.5[shadow]',f'[art][shadow]overlay={wx+1}:{wy+2}:shortest=1[shadowed]',f'[shadowed][wave]overlay={wx}:{wy}:shortest=1[visual]']
    bar=b['footer'];track_width=round(min(w*.60,min(w,h)*.85));left=(w-track_width)//2
    filters += [f'[visual]drawbox=x={left-1}:y={bar-1}:w={track_width+2}:h=6:color=black@0.2:t=fill,drawbox=x={left}:y={bar}:w={track_width}:h=4:color=white@0.3:t=fill[track]', f"color=c=white:s={track_width}x4:r=30,format=rgba,geq=r=255:g=255:b=255:a='if(lt(X,min(T/{duration},1)*W),255,0)'[progress]", f'[track][progress]overlay={left}:{bar}:shortest=1[timed]']
    from backend.integrations.subtitle_burn import escape_ffmpeg_filter_path
    font=escape_ffmpeg_filter_path(FONTS_DIR/'Inter-Regular.otf')
    total=f'{int(duration)//60:02d}\\:{int(duration)%60:02d}'
    filters.append(f"[timed]drawtext=fontfile={font}:text='%{{pts\\:gmtime\\:0\\:%M\\\\\\:%S}} / {total}':x=(w-tw)/2:y={bar-40}:fontsize=24:fontcolor=white:shadowcolor=black@0.65:shadowx=1:shadowy=2[clock]")
    tail='[clock]'
    if chapters:
        from backend.integrations.chapters import chapters_for_duration
        chapters = chapters_for_duration(chapters, duration)
        chapter_font_path = FONTS_DIR/'NotoSansCJKsc-Regular.otf'
        chapter_font = escape_ffmpeg_filter_path(chapter_font_path)
        label_font = ImageFont.truetype(str(chapter_font_path), 26)
        chapter_left, chapter_top = round(w*.06), round(h*.035)
        chapter_width, chapter_height = w-2*chapter_left, 64
        filters.append(tail+f'drawbox=x={chapter_left}:y={chapter_top}:w={chapter_width}:h={chapter_height}:color=black@0.55:t=fill[chapter_banner]')
        tail = '[chapter_banner]'
        for index, chapter in enumerate(chapters):
            start = chapter['start']
            end = chapters[index+1]['start'] if index+1 < len(chapters) else duration
            text = output.with_suffix(f'.chapter-{index+1}.txt')
            text.write_text(chapter['title'], encoding='utf-8')
            x = chapter_left+round(index*chapter_width/len(chapters))
            segment_width = chapter_left+round((index+1)*chapter_width/len(chapters))-x
            font_size = min(26, int(26*(segment_width-24)/max(1, label_font.getlength(chapter['title']))))
            filters.append(f"color=c=white:s={segment_width}x{chapter_height}:r=30,format=rgba,geq=r=255:g=255:b=255:a='if(lt(X,max(0,min((T-{start})/{end-start},1))*W),40,0)'[chapter_progress{index}]")
            filters.append(tail+f'[chapter_progress{index}]overlay={x}:{chapter_top}:shortest=1[chapter{index}]')
            filters.append(f"[chapter{index}]drawtext=fontfile={chapter_font}:textfile={escape_ffmpeg_filter_path(text)}:expansion=none:x={x}+({segment_width}-tw)/2:y={chapter_top}+({chapter_height}-th)/2:fontsize={font_size}:fontcolor=white:shadowcolor=black@0.4:shadowx=1:shadowy=1[chapter_track{index}]")
            tail = f'[chapter_track{index}]'
        separators = ','.join(f'drawbox=x={chapter_left+round(index*chapter_width/len(chapters))-1}:y={chapter_top+20}:w=2:h=24:color=white@0.55:t=fill' for index in range(1,len(chapters)))
        if separators:
            filters.append(tail+separators+'[chapter_dividers]')
            tail = '[chapter_dividers]'
    if subtitles:
        filters.append(tail+burn_subtitle_filter(subtitles,output,w,h,style=subtitle_style)+'[captioned]');tail='[captioned]'
    filters.append(tail+'format=yuv420p[vout]')
    return command+['-filter_complex',';'.join(filters),'-map','[vout]','-map','[aout]','-t',str(duration),'-r','30','-c:v','libx264','-threads:v',str(min(4, os.cpu_count() or 1)),'-preset','veryfast','-crf','23','-c:a','aac','-b:a','128k','-movflags','+faststart',str(output)]
