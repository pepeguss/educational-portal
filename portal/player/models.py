from django.db import models
from django.core.exceptions import ValidationError
from .validators import validate_yandex_form_url
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import re

class SectionQuerySet(models.QuerySet):
    def visible_to(self, user):
        if not user.is_authenticated:
            return self.none()
        if user.role == 'admin':
            return self
        return self.filter(models.Q(is_public=True) | models.Q(departments__in=user.departments.all())).distinct()


class Section(models.Model):
    objects = SectionQuerySet.as_manager()
    is_public = models.BooleanField('Доступен всем пользователям', default=True)
    departments = models.ManyToManyField(
        'users.Department', blank=True, related_name='sections', verbose_name='Доступен отделам',
    )


    title = models.CharField('Название раздела', max_length=200)
    order = models.PositiveIntegerField('Порядок', default=0)

    class Meta:
        verbose_name = 'Раздел'
        verbose_name_plural = 'Разделы'
        ordering = ['order', 'id']

    @property
    def lecture_count_label(self):
        count = self.lectures.count()
        last = count % 10
        if 11 <= count % 100 <= 14:
            word = 'лекций'
        elif last == 1:
            word = 'лекция'
        elif 2 <= last <= 4:
            word = 'лекции'
        else:
            word = 'лекций'
        return f'{count} {word}'

    def __str__(self):
        return self.title

class LectureQuerySet(models.QuerySet):
    def visible_to(self, user):
        if not user.is_authenticated:
            return self.none()
        if user.role == 'admin':
            return self
        return self.filter(section__in=Section.objects.visible_to(user))


class Lecture(models.Model):
    section = models.ForeignKey(Section, on_delete=models.CASCADE, related_name='lectures', verbose_name='Раздел')
    title = models.CharField('Название лекции', max_length=200)
    description = models.TextField('Описание', blank=True)
    test_url = models.URLField('Ссылка на тест для оценки знаний', max_length=2000, blank=True, validators=[validate_yandex_form_url])
    has_practice = models.BooleanField('Есть практическое задание', default=False)
    practice_task = models.TextField('Практическое задание', blank=True, default='')
    order = models.PositiveIntegerField('Порядок', default=0)
    objects = LectureQuerySet.as_manager()

    class Meta:
        verbose_name = 'Лекция'
        verbose_name_plural = 'Лекции'
        ordering = ['order', 'id']

    def __str__(self):
        return self.title

    @property
    def test_embed(self):
        if not self.test_url:
            return None
        try:
            validate_yandex_form_url(self.test_url)
        except ValidationError:
            return None
        parts = urlsplit(self.test_url)
        form = re.fullmatch(r'/(?:cloud/)?u/([a-zA-Z0-9_-]+)/?', parts.path)
        if parts.hostname in ('forms.yandex.ru', 'forms.yandex.com') and form:
            query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True)
                     if key != 'iframe']
            query.append(('iframe', '1'))
            return {
                'url': urlunsplit(('https', parts.hostname, parts.path, urlencode(query), parts.fragment)),
                'name': f'ya-form-{form.group(1)}',
                'script': f'https://{parts.hostname}/_static/embed.js',
            }
        return None

VIDEO_TYPES = ("mp4", "avi", "wmv", "mov", "mkv", "webm", "m4v")


class LectureFile(models.Model):
    TYPE_CHOICES = (
        ('pdf',  'PDF'),
        ('docx', 'DOCX'),
        ('pptx', 'PPTX'),
        *((ext, ext.upper()) for ext in VIDEO_TYPES),
        ('mp3',  'MP3'),
    )
    lecture = models.ForeignKey(Lecture, on_delete=models.CASCADE, related_name='files', verbose_name='Лекция')
    name = models.CharField('Имя файла', max_length=255)
    file = models.FileField('Файл', upload_to='lectures/%Y/%m/')
    video_status = models.CharField(max_length=12, blank=True)
    preview = models.FileField('Предпросмотр презентации', upload_to='previews/%Y/%m/', blank=True)
    type = models.CharField('Тип', max_length=5, choices=TYPE_CHOICES)

    @property
    def is_video(self):
        return self.type in VIDEO_TYPES

    class Meta:
        verbose_name = 'Файл лекции'
        verbose_name_plural = 'Файлы лекций'

    def __str__(self):
        return self.name
