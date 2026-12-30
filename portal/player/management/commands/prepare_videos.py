import json
import logging
from pathlib import Path
import subprocess
import time
from uuid import uuid4

from django.core.management.base import BaseCommand
from django.db import close_old_connections, transaction
from django.db.models import Q
from player.models import LectureFile, VIDEO_TYPES

logger = logging.getLogger(__name__)


def fast_start(path):
    # Walk top-level ISO BMFF boxes only, skipping their payload even on large files.
    with open(path, 'rb') as stream:
        for _ in range(128):
            header = stream.read(8)
            if len(header) != 8 or header[4:] == b'mdat':
                return False
            if header[4:] == b'moov':
                return True
            length = int.from_bytes(header[:4], 'big')
            consumed = 8
            if length == 1:
                length = int.from_bytes(stream.read(8), 'big')
                consumed = 16
            if length < consumed:
                return False
            stream.seek(length - consumed, 1)
    return False


def probe_media(source):
    probe = subprocess.run(
        ['ffprobe', '-v', 'error', *source, '-show_entries',
         'format=duration:stream=codec_type,codec_name,pix_fmt', '-of', 'json'],
        capture_output=True, check=True, timeout=90,
    )
    data = json.loads(probe.stdout)
    video = next(s for s in data['streams'] if s['codec_type'] == 'video')
    audio = next((s for s in data['streams'] if s['codec_type'] == 'audio'), None)
    return video, audio, float(data['format']['duration'])


def verify_output(path, duration, has_audio):
    source = ['-protocol_whitelist', 'file', '-format_whitelist', 'mov', '-i', str(path)]
    video, audio, length = probe_media(source)
    if not (fast_start(path) and video['codec_name'] == 'h264'
            and video.get('pix_fmt') == 'yuv420p'
            and (not has_audio or (audio and audio['codec_name'] == 'aac'))
            and length > 0 and duration > 0
            and abs(length - duration) <= min(2, duration * 0.02 + 0.1)):
        raise ValueError('Invalid converted video or duration mismatch')
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-threads', '2',
                    *source, '-map', '0:v:0', '-map', '0:a:0?', '-f', 'null', '-'],
                   check=True, timeout=86400)


def promote(obj, name):
    original = obj.file.name
    storage = obj.file.storage

    def remove_original():
        if not LectureFile.objects.filter(Q(file=original) | Q(preview=original)).exists():
            storage.delete(original)

    with transaction.atomic():
        changed = LectureFile.objects.filter(
            pk=obj.pk, file=original, preview=obj.preview.name, video_status=obj.video_status,
        ).update(file=name, preview='', type='mp4', video_status='ready',
                 name=obj.name.rsplit('.', 1)[0][:251] + '.mp4')
        if changed:
            transaction.on_commit(remove_original, robust=True)
    return changed


def prepare(obj):
    source = ['-protocol_whitelist', 'file', '-format_whitelist', 'mov,avi,asf,matroska,webm',
              '-i', obj.file.path]
    video, audio, duration = probe_media(source)
    if obj.preview:
        verify_output(obj.preview.path, duration, bool(audio))
        promote(obj, obj.preview.name)
        return
    copy_video = video['codec_name'] == 'h264' and video.get('pix_fmt') == 'yuv420p'
    copy_audio = not audio or audio['codec_name'] == 'aac'
    logger.info('Video %s: %s, %s', obj.pk, video, audio)
    if obj.type == 'mp4' and copy_video and copy_audio and fast_start(obj.file.path):
        LectureFile.objects.filter(pk=obj.pk).update(video_status='native')
        return

    if obj.type == 'mp4' and not (copy_video and copy_audio):
        LectureFile.objects.filter(pk=obj.pk).update(video_status='converting')
        obj.video_status = 'converting'
    name = f'lectures/video/{uuid4().hex}.mp4'
    output = Path(obj.preview.storage.path(name))
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_suffix('.part.mp4')
    temp.unlink(missing_ok=True)
    codec = ['-c:v', 'copy'] if copy_video else [
        '-vf', 'pad=ceil(iw/2)*2:ceil(ih/2)*2', '-c:v', 'libx264', '-preset', 'veryfast',
        '-threads', '2', '-crf', '22', '-pix_fmt', 'yuv420p',
    ]
    try:
        subprocess.run([
            'ffmpeg', '-nostdin', '-v', 'error', *source, '-map', '0:v:0', '-map', '0:a:0?',
            *codec, '-c:a', 'copy' if copy_audio else 'aac', '-movflags', '+faststart', str(temp),
        ], check=True, timeout=86400)
        verify_output(temp, duration, bool(audio))
        temp.replace(output)
        try:
            changed = promote(obj, name)
        except Exception:
            if not LectureFile.objects.filter(Q(file=name) | Q(preview=name)).exists():
                output.unlink(missing_ok=True)
            raise
        if not changed:
            output.unlink(missing_ok=True)
    finally:
        temp.unlink(missing_ok=True)


class Command(BaseCommand):
    help = 'Подготовить видео для браузеров. Один обработчик на базу данных.'

    def add_arguments(self, parser):
        parser.add_argument('--watch', action='store_true')

    def handle(self, *args, **options):
        while True:
            try:
                close_old_connections()
                pending = LectureFile.objects.filter(type__in=VIDEO_TYPES).filter(
                    Q(preview='', video_status__in=['', 'converting']) |
                    (Q(video_status='ready') & ~Q(preview=''))
                )
                for obj in list(pending.order_by('pk')):
                    try:
                        prepare(obj)
                    except Exception:
                        logger.exception('Не удалось подготовить видео %s', obj.pk)
                        pending.filter(pk=obj.pk).update(video_status='retained' if obj.preview else 'failed')
            except Exception:
                if not options['watch']:
                    raise
                logger.exception('Ошибка очереди видео')
            if not options['watch']:
                return
            time.sleep(5)
