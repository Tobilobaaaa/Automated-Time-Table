from io import BytesIO

from django.db import IntegrityError
from django.db.models import ProtectedError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.contrib import messages
from openpyxl import Workbook
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from rest_framework import status, viewsets
from rest_framework.decorators import action, api_view
from rest_framework.response import Response

from .models import (
    Course,
    DayOfWeek,
    Lecturer,
    LecturerAvailability,
    Room,
    StudentGroup,
    TimeSlot,
    TimetableRun,
)
from .serializers import (
    CourseSerializer,
    GenerateTimetableSerializer,
    LecturerAvailabilitySerializer,
    LecturerSerializer,
    RoomSerializer,
    StudentGroupSerializer,
    TimeSlotSerializer,
    TimetableEntrySerializer,
    TimetableRunSerializer,
)
from .services import generate_timetable


def _safe_delete(request, model, pk, redirect_name, label='Item'):
    """Delete if the record exists; otherwise redirect with a notice (no 404 page)."""
    obj = model.objects.filter(pk=pk).first()
    if obj is None:
        messages.info(request, f'{label} was already removed or does not exist.')
        return redirect(redirect_name)
    try:
        obj.delete()
    except ProtectedError:
        messages.error(
            request,
            f'Cannot delete this {label.lower()}: it is still referenced by other records.',
        )
        return redirect(redirect_name)
    messages.success(request, f'{label} deleted.')
    return redirect(redirect_name)


# ---------------------------------------------------------------------------
# DRF API viewsets
# ---------------------------------------------------------------------------


class LecturerViewSet(viewsets.ModelViewSet):
    queryset = Lecturer.objects.all()
    serializer_class = LecturerSerializer


class RoomViewSet(viewsets.ModelViewSet):
    queryset = Room.objects.all()
    serializer_class = RoomSerializer


class StudentGroupViewSet(viewsets.ModelViewSet):
    queryset = StudentGroup.objects.all()
    serializer_class = StudentGroupSerializer


class TimeSlotViewSet(viewsets.ModelViewSet):
    queryset = TimeSlot.objects.all()
    serializer_class = TimeSlotSerializer


class CourseViewSet(viewsets.ModelViewSet):
    queryset = Course.objects.select_related('lecturer').prefetch_related('student_groups')
    serializer_class = CourseSerializer


class LecturerAvailabilityViewSet(viewsets.ModelViewSet):
    queryset = LecturerAvailability.objects.select_related('lecturer', 'time_slot')
    serializer_class = LecturerAvailabilitySerializer


class TimetableRunViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = TimetableRun.objects.all()
    serializer_class = TimetableRunSerializer

    @action(detail=True, methods=['get'])
    def entries(self, request, pk=None):
        run = self.get_object()
        qs = run.entries.select_related(
            'course', 'lecturer', 'room', 'time_slot', 'student_group'
        )
        return Response(TimetableEntrySerializer(qs, many=True).data)

    @action(detail=True, methods=['post'])
    def publish(self, request, pk=None):
        run = self.get_object()
        run.is_active = True
        run.save()
        return Response(TimetableRunSerializer(run).data)


@api_view(['POST'])
def api_generate(request):
    serializer = GenerateTimetableSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    try:
        run = generate_timetable(**serializer.validated_data)
    except Exception as exc:  # noqa: BLE001
        return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    return Response(TimetableRunSerializer(run).data, status=status.HTTP_201_CREATED)


# ---------------------------------------------------------------------------
# Browser UI views
# ---------------------------------------------------------------------------


def dashboard(request):
    active = TimetableRun.objects.filter(is_active=True).first()
    context = {
        'stats': {
            'lecturers': Lecturer.objects.count(),
            'courses': Course.objects.count(),
            'rooms': Room.objects.count(),
            'groups': StudentGroup.objects.count(),
            'slots': TimeSlot.objects.count(),
            'runs': TimetableRun.objects.count(),
        },
        'active_run': active,
        'recent_runs': TimetableRun.objects.all()[:5],
    }
    return render(request, 'scheduling/dashboard.html', context)


def lecturers_page(request):
    if request.method == 'POST':
        Lecturer.objects.create(
            name=request.POST.get('name', '').strip(),
            email=request.POST.get('email', '').strip(),
            department=request.POST.get('department', 'Computer Science').strip(),
        )
        messages.success(request, 'Lecturer added.')
        return redirect('lecturers')
    return render(
        request,
        'scheduling/lecturers.html',
        {'lecturers': Lecturer.objects.all()},
    )


def edit_lecturer(request, pk):
    lecturer = Lecturer.objects.filter(pk=pk).first()
    if lecturer is None:
        messages.info(request, 'Lecturer was already removed or does not exist.')
        return redirect('lecturers')
    if request.method == 'POST':
        lecturer.name = request.POST.get('name', '').strip()
        lecturer.email = request.POST.get('email', '').strip()
        lecturer.department = request.POST.get(
            'department', 'Computer Science'
        ).strip()
        lecturer.save()
        messages.success(request, f'{lecturer.name} updated.')
        return redirect('lecturers')
    return render(
        request,
        'scheduling/lecturers.html',
        {'lecturers': Lecturer.objects.all(), 'editing': lecturer},
    )


def delete_lecturer(request, pk):
    lecturer = Lecturer.objects.filter(pk=pk).first()
    if lecturer is None:
        messages.info(request, 'Lecturer was already removed or does not exist.')
        return redirect('lecturers')
    courses = list(lecturer.courses.values_list('code', flat=True))
    try:
        lecturer.delete()
    except ProtectedError:
        codes = ', '.join(courses) if courses else 'assigned courses'
        messages.error(
            request,
            f'Cannot delete {lecturer.name}: still assigned to {codes}. '
            'Reassign or delete those courses first.',
        )
        return redirect('lecturers')
    messages.success(request, 'Lecturer deleted.')
    return redirect('lecturers')


def rooms_page(request):
    if request.method == 'POST':
        try:
            Room.objects.create(
                name=request.POST.get('name', '').strip(),
                capacity=int(request.POST.get('capacity', 40)),
                room_type=request.POST.get('room_type', 'lecture'),
            )
        except IntegrityError:
            messages.error(request, 'A room with that name already exists.')
            return redirect('rooms')
        messages.success(request, 'Room added.')
        return redirect('rooms')
    return render(request, 'scheduling/rooms.html', {'rooms': Room.objects.all()})


def edit_room(request, pk):
    room = Room.objects.filter(pk=pk).first()
    if room is None:
        messages.info(request, 'Room was already removed or does not exist.')
        return redirect('rooms')
    if request.method == 'POST':
        room.name = request.POST.get('name', '').strip()
        room.capacity = int(request.POST.get('capacity', 40))
        room.room_type = request.POST.get('room_type', 'lecture')
        try:
            room.save()
        except IntegrityError:
            messages.error(request, 'A room with that name already exists.')
            return render(
                request,
                'scheduling/rooms.html',
                {'rooms': Room.objects.all(), 'editing': room},
            )
        messages.success(request, f'{room.name} updated.')
        return redirect('rooms')
    return render(
        request,
        'scheduling/rooms.html',
        {'rooms': Room.objects.all(), 'editing': room},
    )


def delete_room(request, pk):
    return _safe_delete(request, Room, pk, 'rooms', 'Room')


def groups_page(request):
    if request.method == 'POST':
        try:
            StudentGroup.objects.create(
                name=request.POST.get('name', '').strip(),
                level=int(request.POST.get('level', 100)),
                size=int(request.POST.get('size', 40)),
            )
        except IntegrityError:
            messages.error(request, 'A group with that name already exists.')
            return redirect('groups')
        messages.success(request, 'Student group added.')
        return redirect('groups')
    return render(
        request,
        'scheduling/groups.html',
        {'groups': StudentGroup.objects.all()},
    )


def edit_group(request, pk):
    group = StudentGroup.objects.filter(pk=pk).first()
    if group is None:
        messages.info(request, 'Student group was already removed or does not exist.')
        return redirect('groups')
    if request.method == 'POST':
        group.name = request.POST.get('name', '').strip()
        group.level = int(request.POST.get('level', 100))
        group.size = int(request.POST.get('size', 40))
        try:
            group.save()
        except IntegrityError:
            messages.error(request, 'A group with that name already exists.')
            return render(
                request,
                'scheduling/groups.html',
                {'groups': StudentGroup.objects.all(), 'editing': group},
            )
        messages.success(request, f'{group.name} updated.')
        return redirect('groups')
    return render(
        request,
        'scheduling/groups.html',
        {'groups': StudentGroup.objects.all(), 'editing': group},
    )


def delete_group(request, pk):
    return _safe_delete(request, StudentGroup, pk, 'groups', 'Student group')


def _apply_course_form(course, post):
    """Fill a Course from POST data. Returns an error message or None."""
    code = post.get('code', '').strip().upper()
    if not code:
        return 'Course code is required.'
    clash = Course.objects.filter(code=code)
    if course.pk:
        clash = clash.exclude(pk=course.pk)
    if clash.exists():
        return f'Course code "{code}" is already used. Choose a different code.'

    course.code = code
    course.title = post.get('title', '').strip()
    course.unit_load = int(post.get('unit_load', 2))
    course.level = int(post.get('level', 100))
    course.sessions_per_week = int(post.get('sessions_per_week', 1))
    course.requires_lab = post.get('requires_lab') == 'on'
    course.lecturer_id = int(post.get('lecturer'))
    course.department = post.get('department', 'Computer Science').strip()
    return None


def courses_page(request):
    if request.method == 'POST':
        course = Course()
        error = _apply_course_form(course, request.POST)
        if error:
            messages.error(request, error)
            return render(
                request,
                'scheduling/courses.html',
                _course_form_context(form_data=request.POST),
            )
        try:
            course.save()
        except IntegrityError:
            messages.error(
                request,
                f'Course code "{course.code}" is already used. Choose a different code.',
            )
            return render(
                request,
                'scheduling/courses.html',
                _course_form_context(form_data=request.POST),
            )
        course.student_groups.set(request.POST.getlist('student_groups'))
        messages.success(request, f'Course {course.code} added.')
        return redirect('courses')

    return render(request, 'scheduling/courses.html', _course_form_context())


def edit_course(request, pk):
    course = Course.objects.filter(pk=pk).select_related('lecturer').prefetch_related(
        'student_groups'
    ).first()
    if course is None:
        messages.info(request, 'Course was already removed or does not exist.')
        return redirect('courses')

    if request.method == 'POST':
        error = _apply_course_form(course, request.POST)
        if error:
            messages.error(request, error)
            return render(
                request,
                'scheduling/courses.html',
                _course_form_context(editing=course, form_data=request.POST),
            )
        try:
            course.save()
        except IntegrityError:
            messages.error(
                request,
                f'Course code "{course.code}" is already used. Choose a different code.',
            )
            return render(
                request,
                'scheduling/courses.html',
                _course_form_context(editing=course, form_data=request.POST),
            )
        course.student_groups.set(request.POST.getlist('student_groups'))
        messages.success(request, f'Course {course.code} updated.')
        return redirect('courses')

    return render(
        request,
        'scheduling/courses.html',
        _course_form_context(editing=course),
    )


def delete_course(request, pk):
    return _safe_delete(request, Course, pk, 'courses', 'Course')


def _course_form_context(editing=None, form_data=None):
    selected_ids = set()
    if form_data is not None:
        selected_ids = {int(x) for x in form_data.getlist('student_groups') if str(x).isdigit()}
    elif editing is not None:
        selected_ids = set(editing.student_groups.values_list('id', flat=True))
    return {
        'courses': Course.objects.select_related('lecturer').prefetch_related(
            'student_groups'
        ),
        'lecturers': Lecturer.objects.all(),
        'groups': StudentGroup.objects.all(),
        'editing': editing,
        'selected_group_ids': selected_ids,
        'form_data': form_data,
    }
def _parse_hhmm(value, fallback='08:00'):
    """Parse an HTML time input (HH:MM or HH:MM:SS) into hour, minute."""
    from datetime import time as dtime

    raw = (value or fallback).strip()
    parts = raw.split(':')
    hour = int(parts[0])
    minute = int(parts[1]) if len(parts) > 1 else 0
    return dtime(hour, minute)


def _slot_form_context(editing=None):
    return {
        'slots': TimeSlot.objects.all(),
        'days': DayOfWeek.choices,
        'editing': editing,
    }


def slots_page(request):
    if request.method == 'POST':
        day = request.POST.get('day')
        period = int(request.POST.get('period', 1))
        try:
            TimeSlot.objects.create(
                day=day,
                period=period,
                start_time=_parse_hhmm(request.POST.get('start_time'), '08:00'),
                end_time=_parse_hhmm(request.POST.get('end_time'), '09:00'),
            )
        except IntegrityError:
            messages.error(
                request,
                f'{day} period {period} already exists. Edit that slot or pick another period.',
            )
            return render(request, 'scheduling/slots.html', _slot_form_context())
        except (TypeError, ValueError, IndexError):
            messages.error(request, 'Invalid day, period, or time values.')
            return render(request, 'scheduling/slots.html', _slot_form_context())
        messages.success(request, 'Time slot added.')
        return redirect('slots')

    return render(request, 'scheduling/slots.html', _slot_form_context())


def edit_slot(request, pk):
    slot = TimeSlot.objects.filter(pk=pk).first()
    if slot is None:
        messages.info(request, 'Time slot was already removed or does not exist.')
        return redirect('slots')

    if request.method == 'POST':
        slot.day = request.POST.get('day')
        slot.period = int(request.POST.get('period', 1))
        try:
            slot.start_time = _parse_hhmm(request.POST.get('start_time'), '08:00')
            slot.end_time = _parse_hhmm(request.POST.get('end_time'), '09:00')
            slot.label = ''  # regenerate on save
            slot.save()
        except IntegrityError:
            messages.error(
                request,
                f'{slot.day} period {slot.period} already exists. Choose another day/period.',
            )
            return render(
                request, 'scheduling/slots.html', _slot_form_context(editing=slot)
            )
        except (TypeError, ValueError, IndexError):
            messages.error(request, 'Invalid day, period, or time values.')
            return render(
                request, 'scheduling/slots.html', _slot_form_context(editing=slot)
            )
        messages.success(request, 'Time slot updated.')
        return redirect('slots')

    return render(request, 'scheduling/slots.html', _slot_form_context(editing=slot))


def delete_slot(request, pk):
    return _safe_delete(request, TimeSlot, pk, 'slots', 'Time slot')


def availability_page(request):
    if request.method == 'POST':
        LecturerAvailability.objects.update_or_create(
            lecturer_id=int(request.POST.get('lecturer')),
            time_slot_id=int(request.POST.get('time_slot')),
            defaults={'is_preferred': request.POST.get('is_preferred') == 'on'},
        )
        messages.success(request, 'Availability preference saved.')
        return redirect('availability')

    return render(
        request,
        'scheduling/availability.html',
        _availability_form_context(),
    )


def edit_availability(request, pk):
    pref = LecturerAvailability.objects.filter(pk=pk).select_related(
        'lecturer', 'time_slot'
    ).first()
    if pref is None:
        messages.info(request, 'Preference was already removed or does not exist.')
        return redirect('availability')

    if request.method == 'POST':
        pref.lecturer_id = int(request.POST.get('lecturer'))
        pref.time_slot_id = int(request.POST.get('time_slot'))
        pref.is_preferred = request.POST.get('is_preferred') == 'on'
        try:
            pref.save()
        except IntegrityError:
            messages.error(
                request,
                'That lecturer already has a preference for this time slot.',
            )
            return render(
                request,
                'scheduling/availability.html',
                _availability_form_context(editing=pref),
            )
        messages.success(request, 'Availability preference updated.')
        return redirect('availability')

    return render(
        request,
        'scheduling/availability.html',
        _availability_form_context(editing=pref),
    )


def _availability_form_context(editing=None):
    return {
        'prefs': LecturerAvailability.objects.select_related('lecturer', 'time_slot'),
        'lecturers': Lecturer.objects.all(),
        'slots': TimeSlot.objects.all(),
        'editing': editing,
    }


def delete_availability(request, pk):
    return _safe_delete(
        request, LecturerAvailability, pk, 'availability', 'Preference'
    )

def generate_page(request):
    if request.method == 'POST':
        try:
            run = generate_timetable(
                name=request.POST.get('name', '').strip(),
                population_size=int(request.POST.get('population_size', 80)),
                max_generations=int(request.POST.get('max_generations', 200)),
                crossover_prob=float(request.POST.get('crossover_prob', 0.7)),
                mutation_prob=float(request.POST.get('mutation_prob', 0.2)),
                publish=request.POST.get('publish') == 'on',
            )
            if run.hard_violations == 0:
                messages.success(
                    request,
                    f'{run.name}: clash-free timetable in {run.generations_run} '
                    f'generations ({run.execution_seconds}s).',
                )
            else:
                messages.warning(
                    request,
                    f'{run.name}: finished with {run.hard_violations} hard and '
                    f'{run.soft_violations} soft violations.',
                )
            return redirect('timetable_detail', pk=run.pk)
        except Exception as exc:  # noqa: BLE001
            messages.error(request, f'Generation failed: {exc}')
            return redirect('generate')

    return render(
        request,
        'scheduling/generate.html',
        {
            'course_count': Course.objects.count(),
            'room_count': Room.objects.count(),
            'slot_count': TimeSlot.objects.count(),
            'runs': TimetableRun.objects.all()[:10],
        },
    )


def _grid_for_run(run: TimetableRun):
    entries = list(
        run.entries.select_related(
            'course', 'lecturer', 'room', 'time_slot', 'student_group'
        )
    )
    days = [d[0] for d in DayOfWeek.choices]
    all_periods = sorted(set(TimeSlot.objects.values_list('period', flat=True)))
    if not all_periods:
        all_periods = sorted({e.time_slot.period for e in entries}) or list(range(1, 9))

    grid = {day: {p: [] for p in all_periods} for day in days}
    for e in entries:
        grid[e.time_slot.day][e.time_slot.period].append(e)

    period_labels = {}
    for slot in TimeSlot.objects.all():
        if slot.period not in period_labels:
            period_labels[slot.period] = (
                f'{slot.start_time.strftime("%H:%M")}–{slot.end_time.strftime("%H:%M")}'
            )

    return {
        'days': days,
        'periods': all_periods,
        'period_labels': period_labels,
        'grid': grid,
        'entries': entries,
    }


def timetable_list(request):
    return render(
        request,
        'scheduling/timetable_list.html',
        {'runs': TimetableRun.objects.all()},
    )


def timetable_detail(request, pk):
    run = get_object_or_404(TimetableRun, pk=pk)
    context = {'run': run, **_grid_for_run(run)}
    return render(request, 'scheduling/timetable_detail.html', context)


def timetable_active(request):
    run = TimetableRun.objects.filter(is_active=True).first()
    if not run:
        messages.info(request, 'No published timetable yet. Generate one first.')
        return redirect('generate')
    context = {'run': run, **_grid_for_run(run)}
    return render(request, 'scheduling/timetable_detail.html', context)


def export_timetable(request, pk):
    run = get_object_or_404(TimetableRun, pk=pk)
    entries = run.entries.select_related(
        'course', 'lecturer', 'room', 'time_slot', 'student_group'
    ).order_by('time_slot__day', 'time_slot__period')

    wb = Workbook()
    ws = wb.active
    ws.title = 'Timetable'
    ws.append(
        [
            'Day',
            'Period',
            'Time',
            'Course Code',
            'Course Title',
            'Lecturer',
            'Room',
            'Student Group',
            'Session',
        ]
    )
    for e in entries:
        ws.append(
            [
                e.time_slot.day,
                e.time_slot.period,
                e.time_slot.label,
                e.course.code,
                e.course.title,
                e.lecturer.name,
                e.room.name,
                e.student_group.name if e.student_group else '',
                e.session_index,
            ]
        )

    response = HttpResponse(
        content_type=(
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
    )
    filename = (run.name or 'timetable').replace(' ', '_')
    response['Content-Disposition'] = f'attachment; filename="{filename}.xlsx"'
    wb.save(response)
    return response


def _pdf_text(value):
    text = '' if value is None else str(value)
    text = text.replace('\u2013', '-').replace('\u2014', '-').replace('\u00a0', ' ')
    text = text.encode('latin-1', 'replace').decode('latin-1')
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def _pdf_filename(run):
    raw = (run.name or 'timetable').strip() or 'timetable'
    safe = ''.join(ch if ch.isascii() and (ch.isalnum() or ch in '-_') else '_' for ch in raw)
    return f"{safe.strip('_') or 'timetable'}.pdf"


def _pdf_footer(canvas, doc):
    canvas.saveState()
    canvas.setFont('Helvetica', 8)
    canvas.setFillColor(colors.HexColor('#5c6b7a'))
    canvas.drawString(doc.leftMargin, 8 * mm, 'Automated Timetable')
    canvas.drawRightString(
        doc.pagesize[0] - doc.rightMargin,
        8 * mm,
        f'Page {doc.page}',
    )
    canvas.restoreState()


def export_timetable_pdf(request, pk):
    run = get_object_or_404(TimetableRun, pk=pk)
    grid = _grid_for_run(run)
    ink = colors.HexColor('#1a2332')
    muted = colors.HexColor('#5c6b7a')
    line = colors.HexColor('#d5dde6')
    header_bg = colors.HexColor('#0a5555')
    period_bg = colors.HexColor('#eef3f7')

    title_style = ParagraphStyle(
        'pdf-title',
        fontName='Helvetica-Bold',
        fontSize=16,
        leading=20,
        textColor=ink,
    )
    sub_style = ParagraphStyle(
        'pdf-sub',
        fontName='Helvetica',
        fontSize=9,
        leading=12,
        textColor=muted,
    )
    header_style = ParagraphStyle(
        'pdf-header',
        fontName='Helvetica-Bold',
        fontSize=8,
        leading=10,
        alignment=1,
        textColor=colors.white,
    )
    period_style = ParagraphStyle(
        'pdf-period',
        fontName='Helvetica-Bold',
        fontSize=8,
        leading=10,
        alignment=1,
        textColor=ink,
    )
    cell_style = ParagraphStyle(
        'pdf-cell',
        fontName='Helvetica',
        fontSize=8,
        leading=10,
        textColor=ink,
    )

    story = [
        Paragraph(_pdf_text(run.name or 'Timetable'), title_style),
        Spacer(1, 2 * mm),
        Paragraph(
            _pdf_text(
                f'{run.hard_violations} hard violations · '
                f'{run.soft_violations} soft violations · '
                f'{len(grid["entries"])} classes'
            ),
            sub_style,
        ),
        Spacer(1, 4 * mm),
    ]

    header = [Paragraph('Period', header_style)]
    header.extend(Paragraph(_pdf_text(day), header_style) for day in grid['days'])
    rows = [header]
    for period in grid['periods']:
        when = grid['period_labels'].get(period, '').replace('\u2013', '-')
        period_label = f'P{period}' if not when else f'P{period}<br/>{ _pdf_text(when) }'
        row = [Paragraph(period_label, period_style)]
        for day in grid['days']:
            classes = grid['grid'][day][period]
            if not classes:
                row.append('')
                continue
            blocks = []
            for entry in classes:
                group = ''
                if entry.student_group_id:
                    group = f' · {_pdf_text(entry.student_group.name)}'
                blocks.append(
                    f'<font color="#0a5555"><b>{_pdf_text(entry.course.code)}</b></font><br/>'
                    f'<font color="#5c6b7a" size="7">{_pdf_text(entry.lecturer.name)}<br/>'
                    f'{_pdf_text(entry.room.name)}{group}</font>'
                )
            row.append(Paragraph('<br/><br/>'.join(blocks), cell_style))
        rows.append(row)

    page_width = landscape(A4)[0] - 28 * mm
    period_width = 28 * mm
    day_width = (page_width - period_width) / max(len(grid['days']), 1)
    table = Table(rows, colWidths=[period_width, *([day_width] * len(grid['days']))], repeatRows=1)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), header_bg),
        ('BACKGROUND', (0, 1), (0, -1), period_bg),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('ALIGN', (0, 0), (0, -1), 'CENTER'),
        ('GRID', (0, 0), (-1, -1), 0.4, line),
        ('LEFTPADDING', (0, 0), (-1, -1), 4),
        ('RIGHTPADDING', (0, 0), (-1, -1), 4),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('BACKGROUND', (1, 1), (-1, -1), colors.white),
    ]))
    story.append(table)

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=12 * mm,
        bottomMargin=14 * mm,
        title=run.name or 'Timetable',
    )
    doc.build(story, onFirstPage=_pdf_footer, onLaterPages=_pdf_footer)
    response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{_pdf_filename(run)}"'
    return response


def publish_run(request, pk):
    run = get_object_or_404(TimetableRun, pk=pk)
    run.is_active = True
    run.save()
    messages.success(request, f'{run.name} is now the published timetable.')
    return redirect('timetable_detail', pk=pk)
