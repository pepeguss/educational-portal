import json
from django.conf import settings
from django.contrib import messages

from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse, FileResponse, HttpResponse, Http404
from django.utils.translation import override
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods, require_POST
from django.views.decorators.clickjacking import xframe_options_exempt
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from .presentations import presentation_pdf
from .media import media_response
from .validators import validate_yandex_form_url
from django.db import IntegrityError, transaction
from django.db.models import Max, Count
from django.urls import reverse
from users.exports import accounts_workbook
from users.forms import AccountCreationForm, AccountEditForm
from users.models import Department, User
from .models import Section, Lecture, LectureFile, VIDEO_TYPES

@login_required
@xframe_options_exempt  
def serve_file(request, file_id):
    obj = get_object_or_404(
        LectureFile.objects.filter(lecture__in=Lecture.objects.visible_to(request.user)),
        id=file_id,
    )

    if obj.video_status == 'converting' and request.GET.get('source') != 'original':
        return HttpResponse(status=202)
    if obj.type in VIDEO_TYPES and obj.preview and not (
        obj.type == 'mp4' and request.GET.get('source') == 'original'
    ):
        obj.file = obj.preview
        obj.name = obj.name.rsplit('.', 1)[0] + '.mp4'
        obj.type = 'mp4'
    if obj.type in VIDEO_TYPES and obj.type != 'mp4':
        return HttpResponse(status=422 if obj.video_status == 'failed' else 202)
    if obj.type in ('mp4', 'mp3'):
        response = media_response(request, obj)
        response['X-Video-Source'] = 'preview' if obj.preview and obj.file == obj.preview else 'original'
        if obj.type == 'mp4' and not obj.video_status:
            response['X-Video-Pending'] = '1'
        response['Cache-Control'] = 'private, no-store'
        return response
    if obj.type == 'pptx':
        if not obj.preview:
            return JsonResponse({'error': 'Предпросмотр отсутствует. Загрузите презентацию заново.'}, status=404)
        return FileResponse(obj.preview.open('rb'), content_type='application/pdf', filename='slides.pdf')
    response = FileResponse(obj.file.open('rb'), content_type='application/pdf' if obj.type == 'pdf' else None, filename=obj.name)
    return response


@login_required
def serve_media(request, path):
    obj = get_object_or_404(
        LectureFile.objects.filter(lecture__in=Lecture.objects.visible_to(request.user)),
        file=path,
    )
    return serve_file(request, obj.pk)


def learning_sections(user):
    return Section.objects.visible_to(user).filter(lectures__isnull=False).distinct().prefetch_related('lectures')


@login_required
def index_view(request):
    sections = list(learning_sections(request.user))

    def ordered(group, public):
        rank = {pk: i for i, pk in enumerate(request.user.section_order.get(group, []))}
        return sorted((sec for sec in sections if sec.is_public == public),
                      key=lambda sec: rank.get(sec.pk, len(rank)))

    return render(request, 'player/index.html', {
        'sections': ordered('public', True), 'personal': ordered('personal', False), 'home': True,
    })


@login_required
@require_POST
@transaction.atomic
def reorder_sections(request):
    group = request.POST.get('group')
    if group == 'global':
        if request.user.role != 'admin':
            return JsonResponse({'error': 'Forbidden'}, status=403)
        sections = Section.objects.all()
    elif group in ('public', 'personal'):
        sections = learning_sections(request.user).filter(is_public=group == 'public')
    else:
        return JsonResponse({'error': 'Неизвестная группа'}, status=400)
    items = {section.pk: section for section in sections}
    try:
        ids = [int(value) for value in request.POST.getlist('ids')]
        if len(ids) != len(items) or set(ids) != items.keys():
            raise ValueError
    except ValueError:
        return JsonResponse({'error': 'Состав разделов изменился. Обновите страницу.'}, status=409)
    if group == 'global':
        for position, pk in enumerate(ids):
            items[pk].order = position
        Section.objects.bulk_update(items.values(), ['order'])
    else:
        user = User.objects.select_for_update().get(pk=request.user.pk)
        user.section_order[group] = ids
        user.save(update_fields=['section_order'])
    return JsonResponse({'ok': True})


@login_required
def about_view(request):
    return render(request, 'player/about.html', {'sections': learning_sections(request.user)})


@login_required
def contacts_view(request):
    return render(request, 'player/contacts.html', {'sections': learning_sections(request.user)})

@login_required
def lecture_view(request, lecture_id):
    lecture = get_object_or_404(
        Lecture.objects.visible_to(request.user).prefetch_related('files'), id=lecture_id,
    )
    return render(request, 'player/lecture.html', {'lecture': lecture, 'offline_mode': settings.OFFLINE_MODE})

@login_required
def admin_view(request):
    if request.user.role != 'admin':
        return redirect('player:index')
    sections = Section.objects.prefetch_related('lectures__files', 'departments').all()
    return render(request, 'player/admin.html', {
        'sections': sections,
        'departments': Department.objects.annotate(user_count=Count('users')),
        'portal_users': User.objects.prefetch_related('departments').order_by('full_name', 'username'),
    })

@login_required
@require_http_methods(['GET', 'POST'])
@never_cache
@sensitive_post_parameters('password')
@sensitive_variables('columns', 'forms', 'accounts', 'workbook', 'password')
def admin_user_create(request):
    if request.user.role != 'admin':
        return JsonResponse({'error': 'Доступно только администраторам.'}, status=403)
    batch_limit = 50
    fields = ('full_name', 'username', 'password')
    if request.method == 'GET':
        return render(request, 'player/admin_user_create.html', {'batch_limit': batch_limit})

    columns = [request.POST.getlist(field) for field in fields]
    count = len(columns[0])
    if not 1 <= count <= batch_limit or any(len(column) != count for column in columns):
        return JsonResponse({'error': f'Заполните от 1 до {batch_limit} строк.'}, status=400)

    forms = [AccountCreationForm(dict(zip(fields, row))) for row in zip(*columns)]
    seen = set()
    errors = {}
    with override('ru'):
        for index, form in enumerate(forms, start=1):
            form.is_valid()
            username = form.cleaned_data.get('username')
            if username in seen:
                form.add_error('username', 'Этот логин уже указан в другой строке.')
            elif username:
                seen.add(username)
            if form.errors:
                errors[index] = [
                    f'{form[field].label} — {message}'
                    for field in fields
                    for message in form[field].errors
                ] + list(form.non_field_errors())
    if errors:
        return JsonResponse({'error': 'Проверьте данные в указанных строках.', 'rows': errors}, status=400)

    accounts = []
    new_users = []
    for form in forms:
        user = form.save(commit=False)
        password = form.cleaned_data['password']
        user.set_password(password)
        new_users.append(user)
        accounts.append((user.full_name, user.username, password))
    workbook = accounts_workbook(accounts)
    try:
        User.objects.bulk_create(new_users)
    except IntegrityError:
        return JsonResponse({'error': 'Один из логинов уже занят. Измените его и повторите создание.'}, status=409)

    response = HttpResponse(
        workbook, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', status=201,
    )
    response['Content-Disposition'] = 'attachment; filename="portal-accounts.xlsx"'
    return response


@login_required
@require_http_methods(['GET', 'POST'])
@never_cache
@sensitive_post_parameters('password')
@sensitive_variables('form', 'password')
def admin_user_edit(request, user_id):
    if request.user.role != 'admin':
        return JsonResponse({'error': 'Доступно только администраторам.'}, status=403)
    user = get_object_or_404(User, pk=user_id)
    users_url = reverse('player:admin_panel', query={'users': '1'})
    with override('ru'):
        form = AccountEditForm(request.POST if request.method == 'POST' else None, instance=user)
        if form.is_valid():
            user = form.save(commit=False)
            password = form.cleaned_data['password']
            fields = [field for field in ('full_name', 'username') if field in form.changed_data]
            if password:
                user.set_password(password)
                fields.append('password')
            try:
                if fields:
                    with transaction.atomic():
                        user.save(update_fields=fields)
            except User.NotUpdated:
                raise Http404 from None
            except IntegrityError:
                form.add_error('username', 'Этот логин уже занят.')
            else:
                if password and user.pk == request.user.pk:
                    update_session_auth_hash(request, user)
                messages.success(request, 'Данные пользователя сохранены.')
                return redirect(users_url)

        return render(request, 'player/admin_user_edit.html', {'form': form, 'users_url': users_url})


# --- API для админки (AJAX) ---
@login_required
@require_POST
def api_user_delete(request, user_id):
    if request.user.role != 'admin':
        return JsonResponse({'error': 'Forbidden'}, status=403)
    if user_id == request.user.pk:
        return JsonResponse({'error': 'Нельзя удалить свой аккаунт администратора.'}, status=400)
    user = get_object_or_404(User, pk=user_id)
    user.delete()
    return JsonResponse({'ok': True})


@login_required
@require_POST
def api_department_create(request):
    if request.user.role != 'admin':
        return JsonResponse({'error': 'Forbidden'}, status=403)
    name = request.POST.get('title', '').strip()
    if not name or len(name) > 200:
        return JsonResponse({'error': 'Введите название отдела длиной от 1 до 200 символов.'}, status=400)
    try:
        with transaction.atomic():
            if any(existing.casefold() == name.casefold()
                   for existing in Department.objects.values_list('name', flat=True)):
                return JsonResponse({'error': 'Отдел с таким названием уже существует.'}, status=400)
            department = Department.objects.create(name=name)
    except IntegrityError:
        return JsonResponse({'error': 'Отдел с таким названием уже существует.'}, status=400)
    return JsonResponse({'id': department.pk, 'name': department.name})


@login_required
@require_POST
def api_department_delete(request, department_id):
    if request.user.role != 'admin':
        return JsonResponse({'error': 'Forbidden'}, status=403)
    department = get_object_or_404(Department, pk=department_id)
    # User.department uses SET_NULL: delete only the department, keep its members.
    department.delete()
    return JsonResponse({'ok': True})


@login_required
@require_POST
def api_user_department_update(request, user_id):
    if request.user.role != 'admin':
        return JsonResponse({'error': 'Forbidden'}, status=403)
    user = get_object_or_404(User, pk=user_id)
    if 'department' not in request.POST:
        return JsonResponse({'error': 'Выберите отдел или «Без отдела».'}, status=400)
    department_id = request.POST['department']
    department = None
    if department_id:
        try:
            department = Department.objects.get(pk=int(department_id))
        except (ValueError, OverflowError, Department.DoesNotExist):
            return JsonResponse({'error': 'Выбранный отдел не существует.'}, status=400)
    user.departments.set([department] if department else [])
    return JsonResponse({'ok': True})


@login_required
@require_POST
def api_user_departments_update(request):
    if request.user.role != 'admin':
        return JsonResponse({'error': 'Forbidden'}, status=403)
    try:
        changes = json.loads(request.POST.get('changes', ''))
        if not isinstance(changes, list) or not changes:
            raise ValueError
        assignments = {}
        roles = {}
        for change in changes:
            if not isinstance(change, dict):
                raise ValueError
            user_id = change.get('user_id')
            department_id = change.get('department_id')
            if type(user_id) is not int or not 0 < user_id <= 2**63 - 1 or user_id in assignments:
                raise ValueError
            if 'department_ids' in change:
                ids = change['department_ids']
            elif 'department_id' in change:
                ids = [] if department_id is None else [department_id]
            else:
                raise ValueError
            if not isinstance(ids, list) or any(type(pk) is not int or not 0 < pk < 2**63 for pk in ids):
                raise ValueError
            assignments[user_id] = ids
            if 'role' in change:
                if change['role'] not in ('user', 'admin'):
                    raise ValueError
                if user_id == request.user.pk and change['role'] != 'admin':
                    return JsonResponse({'error': 'Нельзя снять роль администратора у своего аккаунта.'}, status=400)
                roles[user_id] = change['role']
    except (ValueError, TypeError):
        return JsonResponse({'error': 'Некорректный список отделов или ролей пользователей.'}, status=400)

    try:
        with transaction.atomic():
            users = list(User.objects.select_for_update().filter(pk__in=assignments))
            department_ids = {pk for ids in assignments.values() for pk in ids}
            if len(users) != len(assignments) or Department.objects.filter(pk__in=department_ids).count() != len(department_ids):
                return JsonResponse({'error': 'Пользователь или отдел больше не существует. Обновите страницу.'}, status=400)
            for user in users:
                user.departments.set(assignments[user.pk])
            role_users = [user for user in users if user.pk in roles]
            for user in role_users:
                user.role = roles[user.pk]
            if role_users:
                User.objects.bulk_update(role_users, ['role'], batch_size=200)
    except IntegrityError:
        return JsonResponse({'error': 'Состав отделов изменился. Обновите страницу и повторите сохранение.'}, status=400)
    return JsonResponse({'ok': True, 'updated': len(users)})


def section_access(request, section=None):
    visibility = request.POST.get('visibility')
    if visibility is None:
        if section is None:
            return True, []
        return section.is_public, list(section.departments.all())
    if visibility == 'all':
        return True, []
    if visibility != 'departments':
        raise ValidationError('Выберите, кому доступен раздел.')
    try:
        ids = {int(value) for value in request.POST.getlist('departments')}
        departments = list(Department.objects.filter(pk__in=ids))
    except (ValueError, OverflowError):
        raise ValidationError('Выберите существующие отделы.')
    if not ids or len(departments) != len(ids):
        raise ValidationError('Выберите хотя бы один существующий отдел.')
    return False, departments


def lecture_test_url(request, default=''):
    if 'has_test' not in request.POST:
        return default
    if request.POST.get('has_test') != '1':
        return ''
    url = request.POST.get('test_url', '').strip()
    if not url:
        raise ValidationError('Укажите ссылку на тест.')
    if len(url) > 2000:
        raise ValidationError('Ссылка на тест должна быть не длиннее 2000 символов.')
    validate_yandex_form_url(url)
    return url


@login_required
@require_POST
def api_section_create(request):
    if request.user.role != 'admin':
        return JsonResponse({'error': 'Forbidden'}, status=403)
    title = request.POST.get('title', '').strip()
    if not title:
        return JsonResponse({'error': 'Пустой заголовок'}, status=400)
    sec = Section(title=title, order=(Section.objects.aggregate(last=Max('order'))['last'] or 0) + 1)
    error = save_section(request, sec)
    if error:
        return error
    return JsonResponse({'id': sec.id, 'title': sec.title})

@login_required
@require_POST
def api_section_update(request, section_id):
    if request.user.role != 'admin':
        return JsonResponse({'error': 'Forbidden'}, status=403)
    sec = get_object_or_404(Section, id=section_id)
    sec.title = request.POST.get('title', sec.title).strip()
    return save_section(request, sec) or JsonResponse({'ok': True})


@transaction.atomic
def save_section(request, sec):
    if not 1 <= len(sec.title) <= 200:
        return JsonResponse({'error': 'Введите название до 200 символов.'}, status=400)
    try:
        sec.is_public, departments = section_access(request, sec if sec.pk else None)
    except ValidationError as error:
        return JsonResponse({'error': error.messages[0]}, status=400)
    sec.save()
    sec.departments.set(departments)

@login_required
@require_POST
def api_section_delete(request, section_id):
    if request.user.role != 'admin':
        return JsonResponse({'error': 'Forbidden'}, status=403)
    Section.objects.filter(id=section_id).delete()
    return JsonResponse({'ok': True})

@login_required
@require_POST
def api_lecture_create(request, section_id):
    if request.user.role != 'admin':
        return JsonResponse({'error': 'Forbidden'}, status=403)
    if 'visibility' in request.POST or 'departments' in request.POST:
        return JsonResponse({'error': 'Права задаются в разделе. Обновите страницу.'}, status=400)
    sec = get_object_or_404(Section, id=section_id)
    title = request.POST.get('title', '').strip()
    desc = request.POST.get('description', '').strip()
    try:
        test_url = lecture_test_url(request)
    except ValidationError as error:
        return JsonResponse({'error': error.messages[0]}, status=400)
    with transaction.atomic():
        lec = Lecture.objects.create(
            section=sec, title=title, description=desc, test_url=test_url,
        )
    return JsonResponse({'id': lec.id, 'title': lec.title})

@login_required
@require_POST
def api_lecture_update(request, lecture_id):
    if request.user.role != 'admin':
        return JsonResponse({'error': 'Forbidden'}, status=403)
    if 'visibility' in request.POST or 'departments' in request.POST:
        return JsonResponse({'error': 'Права задаются в разделе. Обновите страницу.'}, status=400)
    lec = get_object_or_404(Lecture, id=lecture_id)
    try:
        lec.test_url = lecture_test_url(request, lec.test_url)
    except ValidationError as error:
        return JsonResponse({'error': error.messages[0]}, status=400)
    lec.title = request.POST.get('title', lec.title).strip()
    lec.description = request.POST.get('description', lec.description).strip()
    with transaction.atomic():
        lec.save()
    return JsonResponse({'ok': True})

@login_required
@require_POST
def api_lecture_delete(request, lecture_id):
    if request.user.role != 'admin':
        return JsonResponse({'error': 'Forbidden'}, status=403)
    Lecture.objects.filter(id=lecture_id).delete()
    return JsonResponse({'ok': True})

@login_required
@require_POST
def api_file_upload(request, lecture_id):
    if request.user.role != 'admin':
        return JsonResponse({'error': 'Forbidden'}, status=403)
    lec = get_object_or_404(Lecture, id=lecture_id)
    f = request.FILES.get('file')
    if not f:
        return JsonResponse({'error': 'Нет файла'}, status=400)
    ext = f.name.rsplit('.', 1)[-1].lower()
    if ext not in dict(LectureFile.TYPE_CHOICES):
        return JsonResponse({'error': 'Недопустимый формат'}, status=400)
    preview = None
    if ext == 'pptx':
        try:
            preview = presentation_pdf(f)
        except ValidationError as error:
            return JsonResponse({'error': error.messages[0]}, status=400)
    obj = LectureFile(lecture=lec, name=f.name, file=f, type=ext)
    if preview is not None:
        obj.preview.save('slides.pdf', ContentFile(preview), save=False)
    obj.save()
    return JsonResponse({'id': obj.id, 'name': obj.name, 'type': obj.type,
                         'url': reverse('player:serve_file', args=[obj.pk])})

@login_required
@require_POST
def api_file_delete(request, file_id):
    if request.user.role != 'admin':
        return JsonResponse({'error': 'Forbidden'}, status=403)
    LectureFile.objects.filter(id=file_id).delete()
    return JsonResponse({'ok': True})
