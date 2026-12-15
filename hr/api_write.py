"""Supervisor Daily Trip write endpoint for the mobile API v1.

Mounted at ``/api/v1/hr/trips/save[/<id>]``.

Unlike the broiler and inventory write views, this one has no web form to
delegate to — the trip is recorded on the phone and nowhere else, since every
part of it (the photographs, the GPS stamps, the odometer shots) has to be
taken on the road. The ERP end is a report over what the phone recorded. So
the posting rules live here, and the ERP report reads them rather than
duplicating them.

Multipart, because the record is its evidence: start and end photographs with
their own coordinates, and a shot of the odometer at each end.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.urls import path
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import DocumentPermission
from api.viewsets import V1ViewMixin

from .models import Employee, EmployeeAdvance, EmployeePayment, SupervisorTrip, SupervisorTripVisit
from .api_phone import MyAttendancePunchView, MyAttendanceView

# Fields the phone may set directly. Everything else on the trip — the number,
# the distance, the status — is derived or driven by an explicit action.
TEXT_FIELDS = ("registration", "remarks", "start_address", "end_address")
CHOICE_FIELDS = ("vehicle_type",)
NUMBER_FIELDS = ("start_odometer", "end_odometer")
GEO_FIELDS = ("start_latitude", "start_longitude", "end_latitude", "end_longitude")
PHOTO_FIELDS = ("start_photo", "end_photo")

#: A 24-hour clock reading, as the time pickers send it.
_CLOCK = re.compile(r"([01]\d|2[0-3]):[0-5]\d")

# The web tab that governs this feature, for the edit-after-settlement check.
TRIP_TAB = "supervisor_trip_report"


def _int_or_none(value):
    text = str(value or "").strip().replace(",", "")
    return int(text) if text.isdigit() else None


def _dt_or_none(value):
    """An ISO timestamp from the phone as an aware datetime.

    JSON has no datetime, so these arrive as strings; assigning one straight
    onto the model leaves the string in place until something tries to do
    arithmetic on it, and the duration calculation then subtracts two strings.
    """
    text = str(value or "").strip()
    if not text:
        return None
    parsed = parse_datetime(text)
    if parsed is None:
        raise ValidationError({"visits": f"{text!r} is not a timestamp."})
    return parsed if timezone.is_aware(parsed) else timezone.make_aware(parsed)


def _float_or_none(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


class SupervisorTripWriteView(V1ViewMixin, APIView):
    """POST /api/v1/hr/trips/save[/<id>] — start, update or end a trip.

    ``visits`` arrives as a JSON string alongside the files, because a
    multipart body cannot nest. Each entry replaces the trip's timeline
    wholesale: the phone holds the authoritative list for the day it is
    recording, and merging two partial views of the same route is how a farm
    ends up visited twice.
    """

    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    @transaction.atomic
    def post(self, request, pk=None):
        data = request.data
        if pk is None:
            trip = SupervisorTrip()
            trip.created_by = request.user
            trip.started_at = timezone.now()
        else:
            trip = SupervisorTrip.objects.filter(pk=pk).first()
            if trip is None:
                raise NotFound("Trip not found.")

        # A settled trip is closed to the supervisor who drove it: the odometer
        # run has been reimbursed against, and letting a later save move the
        # readings would mean the figure approved and the figure on record need
        # not be the same one.
        #
        # It is not closed to whoever settles it. A correction after the fact is
        # a real need — a misread digit, a farm logged against the wrong trip —
        # so anyone the matrix grants Edit on this tab may still update it. The
        # gate is the permission, not the status.
        if trip.pk and trip.status == SupervisorTrip.STATUS_COMPLETED:
            from user.access import user_can

            if not user_can(request.user, TRIP_TAB, "edit"):
                raise ValidationError({
                    "status": "This trip has been ended. Ask someone with edit "
                              "rights on Supervisor Daily Trip to change it."})

        if pk is None:
            trip.employee = self._employee_for(request, data.get("employee"))
        if data.get("date"):
            trip.date = data["date"]

        # A registered vehicle answers both the type and the number, and is
        # copied onto the trip rather than referenced, so the day's record
        # survives the vehicle being corrected or sold later.
        if data.get("vehicle"):
            from .models import EmployeeVehicle

            picked = EmployeeVehicle.objects.filter(
                pk=data["vehicle"], employee=trip.employee).first()
            if picked is None:
                raise ValidationError(
                    {"vehicle": "That vehicle is not registered to this employee."})
            trip.vehicle = picked
            trip.vehicle_type = picked.vehicle_type
            trip.registration = picked.registration

        for field in TEXT_FIELDS + CHOICE_FIELDS:
            if field in data:
                setattr(trip, field, (data.get(field) or "").strip())
        for field in NUMBER_FIELDS:
            if field in data:
                setattr(trip, field, _int_or_none(data.get(field)))
        for field in GEO_FIELDS:
            if field in data:
                setattr(trip, field, _float_or_none(data.get(field)))
        for field in PHOTO_FIELDS:
            upload = request.FILES.get(field)
            if upload:
                setattr(trip, field, upload)
                # Stamp the picture as it lands, so the report can say when the
                # evidence was taken rather than when the log happened to open.
                setattr(trip, f"{field.replace('_photo', '')}_photo_at", timezone.now())

        # Ending is an action, not a field: it stamps the time and closes the
        # log, so a supervisor cannot leave yesterday's trip open and keep
        # adding to it.
        if str(data.get("end_trip", "")).lower() in ("1", "true", "yes"):
            # The closing reading is the other half of the distance, and the
            # distance is what gets reimbursed. Ending without it stores a trip
            # whose km can never be worked out afterwards, because nobody will
            # remember what the odometer said.
            if trip.end_odometer is None:
                raise ValidationError({"end_odometer":
                    "Enter the odometer reading at the end before ending the trip."})
            trip.status = SupervisorTrip.STATUS_COMPLETED
            trip.ended_at = trip.ended_at or timezone.now()

        # A trip cannot be started without its opening evidence. The client
        # blocks this too, but the rule belongs here: a travel claim with no
        # photograph and no pin at the moment it began is a claim with nothing
        # to check it against, and a client is the wrong place to keep that
        # honest.
        if pk is None:
            if not (request.FILES.get("start_photo") or trip.start_photo):
                raise ValidationError({"start_photo":
                    "Take the start trip photo before starting the trip."})
            if trip.start_latitude is None or trip.start_longitude is None:
                raise ValidationError({"start_latitude":
                    "The start photo has no location. Switch location on and "
                    "retake it."})
            if trip.start_odometer is None:
                raise ValidationError({"start_odometer":
                    "Enter the odometer reading at the start."})

        # One open trip at a time. The per-day constraint stops two logs for the
        # same date, but not yesterday's trip left open while today's is
        # started — and an open trip is an odometer run with no closing
        # reading, so a second alongside it makes both unsettleable.
        if pk is None:
            open_trip = (SupervisorTrip.objects
                         .filter(employee=trip.employee,
                                 status=SupervisorTrip.STATUS_IN_PROGRESS)
                         .order_by("-date").first())
            if open_trip is not None:
                raise ValidationError({"date":
                    f"{open_trip.trip_no} ({open_trip.date}) is still open. "
                    "End that trip before starting another."})

        try:
            # "supervisor" here was left over from the rename; the field is
            # `employee` now and is set above, so it validates normally.
            trip.full_clean(exclude=["trip_no", "created_by", "employee"])
            if pk is None:
                self._require_punch_in(request, trip)
            trip.save()
        except DjangoValidationError as exc:
            raise ValidationError(getattr(exc, "message_dict", None) or exc.messages)
        except IntegrityError:
            raise ValidationError({
                "date": "This supervisor already has a trip logged for that day. "
                        "Open that one instead of starting a second."})

        if "visits" in data:
            self._replace_visits(trip, data.get("visits"))

        return Response(
            {"id": trip.id, "trip_no": trip.trip_no, "status": trip.status,
             "distance_km": trip.distance_km},
            status=201 if pk is None else 200)

    def _require_punch_in(self, request, trip):
        """A driver punches in before starting their own trip.

        Judged by the trip's day, not the present moment: a start saved with
        no signal may arrive after the punch out. Someone who cannot use My
        Attendance has no way to punch in, so is not asked to; nor is an
        office entry made for somebody else.
        """
        from tracking.models import EmployeeGpsAttendance
        from tracking.services.app_tracking import open_shift
        from user.access import user_can

        if trip.employee != getattr(request.user, "employee", None):
            return
        if not user_can(request.user, "self_attendance", "view"):
            return
        punched = EmployeeGpsAttendance.objects.filter(
            Q(date=trip.date)
            # A night shift that began the evening before and ended on the trip's day.
            | Q(date=trip.date - timedelta(days=1), check_out_at__date__gte=trip.date),
            employee=trip.employee, check_in_at__isnull=False)
        running = open_shift(trip.employee)
        if not punched.exists() and not (running and running.date <= trip.date):
            raise ValidationError({"date": "Punch In first to start a trip."})

    def _employee_for(self, request, posted):
        """Whose trip this is — the person logged in, not a choice on a form.

        Someone logs their own day, so taking it from the session is both one
        less thing to get wrong and the only version that cannot be mistyped as
        a colleague. Any employee may be sent out, so the link is simply
        User -> Employee.

        Back-office entry is the exception: someone with Edit on this tab may
        record a trip for a colleague who never got it onto their phone, so an
        explicitly posted employee is honoured for them and refused for
        everyone else.
        """
        from user.access import user_can

        from .models import Employee

        mine = Employee.objects.filter(user=request.user).first()
        if mine is not None:
            return mine
        if posted and user_can(request.user, TRIP_TAB, "edit"):
            found = Employee.objects.filter(pk=posted).first()
            if found is None:
                raise ValidationError({"employee": "No such employee."})
            return found
        raise ValidationError({"employee":
            "Your login is not linked to an employee record, so a trip cannot "
            "be started for you. Ask HR to link it, or pick whose trip this is."})

    def _replace_visits(self, trip, raw):
        try:
            rows = json.loads(raw) if isinstance(raw, str) else (raw or [])
        except json.JSONDecodeError:
            raise ValidationError({"visits": "Could not read the visit list."})
        if not isinstance(rows, list):
            raise ValidationError({"visits": "Visits must be a list."})

        trip.visits.all().delete()
        for row in rows:
            if not row.get("farm"):
                continue
            SupervisorTripVisit.objects.create(
                trip=trip,
                farm_id=row["farm"],
                purpose=(row.get("purpose") or "").strip(),
                checked_in_at=_dt_or_none(row.get("checked_in_at")),
                checked_out_at=_dt_or_none(row.get("checked_out_at")),
                latitude=_float_or_none(row.get("latitude")),
                longitude=_float_or_none(row.get("longitude")),
                remarks=(row.get("remarks") or "").strip(),
            )


# --- Employee Payment and Employee Advance ---------------------------------
#
# Money paid to staff. The web saves both through its own helpers and then books them with
# ``payroll_posting`` inside the same transaction (the posting is off until the books are switched
# on for payroll), and cancels the booking before a delete. This reuses those helpers and calls
# the same posting functions in the same order, so a phone save and a web save cannot disagree.

class _ShimRequest:
    """Stand-in for the request the web helpers read: they touch ``.POST`` and ``.user`` only."""

    def __init__(self, post: dict, user):
        self.POST = post
        self.FILES = {}
        self.user = user
        self.method = "POST"


def _text(value) -> str:
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _messages(exc: DjangoValidationError) -> str:
    return " ".join(exc.messages) if hasattr(exc, "messages") else str(exc)


def _load_employee_payment(o) -> dict:
    return {
        "header": {"date": _text(o.date), "location": _text(o.location_id), "narration": o.narration or ""},
        "items": [{
            "employee": _text(ln.employee_id), "mode": ln.mode or "Cash",
            "pay_account": _text(ln.pay_account_id), "amount": _text(ln.amount),
            "bank_charges": _text(ln.bank_charges), "reference_no": ln.reference_no or "",
            "remarks": ln.remarks or "",
        } for ln in o.lines.all()],
    }


def _write_employee_payment(request, instance=None) -> Response:
    from hr import views as web
    from hr.services import payroll_posting

    data = request.data.dict() if hasattr(request.data, "dict") else dict(request.data)
    lines = data.pop("lines", None)
    if lines is None:
        lines = data.pop("items", None)
    if isinstance(lines, str):
        try:
            lines = json.loads(lines)
        except json.JSONDecodeError:
            lines = []
    post = {k: ("" if v is None else v) for k, v in data.items()}
    post["lines_json"] = json.dumps(lines or [])
    shim = _ShimRequest(post, request.user)

    inst = instance or EmployeePayment()
    if instance is None and request.user.is_authenticated:
        inst.created_by = request.user
    try:
        web._apply_posted_employee_payment_fields(inst, shim)
        inst.full_clean(exclude=["payment_no", "created_by"])
        with transaction.atomic():
            inst.save()
            web._save_employee_payment_lines(inst, shim)
            if not inst.lines.exists():
                raise DjangoValidationError("Add at least one payment line.")
            # Inside the transaction, as on the web: a payment that exists without its voucher is the
            # silent divergence posting exists to prevent. Re-posting cancels the earlier voucher.
            payroll_posting.post_payment_if_enabled(inst, user=request.user)
    except DjangoValidationError as exc:
        raise ValidationError(_messages(exc))
    return Response({"id": inst.id, "message": "Employee payment saved."}, status=201)


class EmployeePaymentWriteView(V1ViewMixin, APIView):
    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "employee_payment_list"
    record_model = EmployeePayment

    def get(self, request, pk):
        instance = EmployeePayment.objects.prefetch_related("lines").filter(pk=pk).first()
        if not instance:
            raise NotFound("Employee payment not found.")
        return Response(_load_employee_payment(instance))

    def post(self, request):
        return _write_employee_payment(request)

    def put(self, request, pk):
        instance = EmployeePayment.objects.filter(pk=pk).first()
        if not instance:
            raise NotFound("Employee payment not found.")
        return _write_employee_payment(request, instance=instance)

    def delete(self, request, pk):
        from hr.services import payroll_posting

        instance = EmployeePayment.objects.filter(pk=pk).first()
        if not instance:
            raise NotFound("Employee payment not found.")
        with transaction.atomic():
            # Before the delete: the voucher links to its source by generic FK, so a deleted payment
            # would leave a posting nothing points at.
            payroll_posting.reverse(instance, user=request.user, reason="Payment deleted")
            instance.delete()
        return Response({"deleted": True})


class EmployeePaymentFormDataView(V1ViewMixin, APIView):
    """GET /api/v1/hr/employee-payment-form[?record=<id>] — what the web Add Employee Payment page
    is rendered with: the next number, the employees (not relieved) and locations the user may
    use, the payment modes with the codes each allows, and every Bank/Cash code."""

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "employee_payment_list"

    def get(self, request):
        from hr import views as web
        from user.services.record_reach import records_in_reach
        from .models import Employee

        raw = request.query_params.get("record") or ""
        record = None
        if raw.isdigit():
            record = records_in_reach(request.user, EmployeePayment.objects.all()).filter(pk=raw).first()
            if record is None:
                raise NotFound("Employee payment not found.")
        ctx = web._employee_payment_form_context(request.user, record)
        employees = ctx["employees"]
        if record is not None:
            # A payment keeps showing an employee who has since left.
            employees = employees | Employee.objects.filter(
                pk__in=record.lines.values_list("employee_id", flat=True))
        from account.services.bank_cash import payment_mode_map
        return Response({
            "next_payment_no": ctx["next_payment_no"] or "",
            "locations": [{"id": w.id, "name": w.name} for w in ctx["locations"]],
            "employees": [{"id": e.id, "name": e.full_name} for e in employees.distinct().order_by("full_name")],
            "modes": list(ctx["payment_modes"]),
            "mode_codes": payment_mode_map("payment"),
            "accounts": [{"id": a.id, "label": str(a)} for a in ctx["accounts"]],
        })


class EmployeeAdvanceFormDataView(V1ViewMixin, APIView):
    """GET /api/v1/hr/employee-advance-form — what the web Add Employee Advance page is rendered
    with: the employees (not relieved), locations, payment modes with their codes, every code."""

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "employee_advance_list"

    def get(self, request):
        from hr import views as web
        from account.services.bank_cash import payment_mode_map
        from .models import Employee

        raw = request.query_params.get("record") or ""
        record = None
        if raw.isdigit():
            record = EmployeeAdvance.objects.filter(pk=raw).first()
            if record is None:
                raise NotFound("Employee advance not found.")
        ctx = web._employee_advance_form_context(request.user, record)
        employees = ctx["employees"]
        if record is not None:
            employees = employees | Employee.objects.filter(pk=record.employee_id)
        return Response({
            "next_advance_no": ctx["next_advance_no"] or "",
            "locations": [{"id": w.id, "name": w.name} for w in ctx["locations"]],
            "employees": [{"id": e.id, "name": e.full_name} for e in employees.distinct().order_by("full_name")],
            "modes": list(ctx["payment_modes"]),
            "mode_codes": payment_mode_map("payment"),
            "accounts": [{"id": a.id, "label": str(a)} for a in ctx["accounts"]],
        })


class EmployeeLoginsView(V1ViewMixin, APIView):
    """GET /api/v1/hr/employee-logins[?record=<id>] — the logins the Add/Edit Employee page offers:
    those nobody else holds, plus the employee's own when ``record`` names one. A plain list, so the
    app's drop-down reads it like any other. Needs View on the Employee list."""

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "employee_list"

    def get(self, request):
        from .views import available_logins

        employee = None
        if request.query_params.get("record"):
            employee = Employee.objects.filter(pk=request.query_params["record"]).first()
        return Response([{"id": u.pk, "username": u.username, "full_name": u.get_full_name()}
                         for u in available_logins(employee)])


class EmployeeRelieveView(V1ViewMixin, APIView):
    """POST /api/v1/hr/employees/<pk>/relieve — the web Employee list's Relieve button: the
    employee stops being offered for payroll, payments and advances. Needs Edit on the list."""

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "employee_list"
    record_model = Employee

    def post(self, request, pk):
        from user.services.record_reach import records_in_reach

        employee = records_in_reach(request.user, Employee.objects.all()).filter(pk=pk).first()
        if employee is None:
            raise NotFound("Employee not found.")
        if employee.relieve:
            raise ValidationError("Employee is already relieved.")
        employee.relieve = True
        employee.save()
        return Response({"id": employee.id, "relieve": True, "message": "Employee relieved successfully."})


def _load_employee_advance(o) -> dict:
    return {
        "header": {"date": _text(o.date), "location": _text(o.location_id)},
        "items": [{
            "employee": _text(o.employee_id), "mode": o.mode or "Cash",
            "pay_account": _text(o.pay_account_id), "amount": _text(o.amount),
            "reference_no": o.reference_no or "", "remarks": o.remarks or "",
        }],
    }


def _save_one_advance(request, row, instance=None):
    """One advance, by the web's own rules. Returns the saved record."""
    from hr import views as web
    from hr.services import payroll_posting

    post = {k: ("" if v is None else v) for k, v in row.items()}
    shim = _ShimRequest(post, request.user)
    inst = instance or EmployeeAdvance()
    if instance is None and request.user.is_authenticated:
        inst.created_by = request.user
    web._apply_posted_employee_advance_fields(inst, shim)
    inst.full_clean(exclude=["advance_no", "created_by"])
    if inst.amount <= 0:
        raise DjangoValidationError("Amount must be more than zero.")
    inst.save()
    # Inside the caller's transaction, as on the web. Re-posting cancels the earlier voucher.
    payroll_posting.post_advance_if_enabled(inst, user=request.user)
    return inst


def _advance_block(instance):
    from hr import views as web

    return web._recovered_block(instance)


class EmployeeAdvanceWriteView(V1ViewMixin, APIView):
    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "employee_advance_list"
    record_model = EmployeeAdvance

    def get(self, request, pk):
        instance = EmployeeAdvance.objects.filter(pk=pk).first()
        if not instance:
            raise NotFound("Employee advance not found.")
        return Response(_load_employee_advance(instance))

    def post(self, request):
        data = request.data.dict() if hasattr(request.data, "dict") else dict(request.data)
        rows = data.get("rows")
        if isinstance(rows, str):
            try:
                rows = json.loads(rows)
            except json.JSONDecodeError:
                rows = []
        rows = [r for r in (rows or []) if isinstance(r, dict) and any(str(v).strip() for v in r.values() if v is not None)]
        if not rows:
            raise ValidationError("Add at least one advance.")
        ids = []
        try:
            with transaction.atomic():
                for row in rows:
                    ids.append(_save_one_advance(request, row).id)
        except DjangoValidationError as exc:
            raise ValidationError(_messages(exc))
        return Response({"ids": ids, "message": "Employee advance saved."}, status=201)

    def put(self, request, pk):
        instance = EmployeeAdvance.objects.filter(pk=pk).first()
        if not instance:
            raise NotFound("Employee advance not found.")
        blocked = _advance_block(instance)
        if blocked:
            raise ValidationError(blocked)
        try:
            with transaction.atomic():
                inst = _save_one_advance(request, dict(request.data), instance=instance)
        except DjangoValidationError as exc:
            raise ValidationError(_messages(exc))
        return Response({"id": inst.id, "message": "Employee advance saved."}, status=201)

    def delete(self, request, pk):
        from hr.services import payroll_posting

        instance = EmployeeAdvance.objects.filter(pk=pk).first()
        if not instance:
            raise NotFound("Employee advance not found.")
        blocked = _advance_block(instance)
        if blocked:
            raise ValidationError(blocked)
        with transaction.atomic():
            payroll_posting.reverse(instance, user=request.user, reason="Advance deleted")
            instance.delete()
        return Response({"deleted": True})


# --- Mark Attendance --------------------------------------------------------

class MarkAttendanceView(V1ViewMixin, APIView):
    """GET / POST /api/v1/hr/mark-attendance — the web's editable grid.

    GET lists the active employees with whatever is marked for the date; POST saves
    the rows the phone changed, through the same writer as the web page.
    """

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "mark_attendance"
    document_action = "edit"
    #: The marks the grid offers. A record can also hold a half named by which half.
    STATUSES = ("Present", "Absent", "On Leave", "Half Day")

    def get(self, request):
        from hr import views as web

        rows, filters, options, _on_date = web._attendance_rows(request.query_params)

        def select(name, label, items):
            return {"name": name, "label": label, "type": "select", "value": filters[name],
                    "options": [{"value": str(o.id), "label": o.name} for o in items]}

        return Response({
            "date": filters["date"],
            "statuses": list(self.STATUSES),
            "filters": [
                {"name": "date", "label": "Date", "type": "date", "value": filters["date"]},
                select("department", "Department", options["departments"]),
                select("branch", "Branch", options["branches"]),
                select("shift", "Shift", options["shifts"]),
            ],
            "rows": [{
                "employee_id": r["employee"].id,
                "name": r["employee"].full_name,
                "code": r["emp_code"],
                "designation": r["designation"],
                "shift_id": r["shift"].id if r["shift"] else None,
                "status": r["status"] or "",
                "check_in": r["check_in"].strftime("%H:%M") if r["check_in"] else "",
                "check_out": r["check_out"].strftime("%H:%M") if r["check_out"] else "",
                "remarks": r["remarks"] or "",
            } for r in rows],
        })

    def post(self, request):
        from hr import views as web

        from .models import Attendance, Employee, Shift

        try:
            on_date = parse_date(str(request.data.get("date") or ""))
        except ValueError:
            on_date = None
        if on_date is None:
            raise ValidationError({"date": "Say which date these marks are for."})
        rows = request.data.get("rows")
        if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
            raise ValidationError("Mark at least one employee.")

        # The web grid cannot send anything else; a phone request has to be checked.
        statuses = {value for value, _label in Attendance._meta.get_field("status").choices}
        employees = {str(pk) for pk in Employee.objects.values_list("id", flat=True)}
        shifts = {str(pk) for pk in Shift.objects.values_list("id", flat=True)}
        for row in rows:
            if str(row.get("employee_id")) not in employees:
                raise ValidationError("One of these employees no longer exists. Reload and try again.")
            if row.get("status") not in statuses:
                raise ValidationError("Pick a status for every employee you changed.")
            if row.get("shift_id") and str(row["shift_id"]) not in shifts:
                raise ValidationError("One of these shifts no longer exists. Reload and try again.")
            for name in ("check_in", "check_out"):
                if row.get(name) and not _CLOCK.fullmatch(str(row[name])):
                    raise ValidationError(f"{row[name]!r} is not a time.")
            if len(str(row.get("remarks") or "")) > Attendance._meta.get_field("remarks").max_length:
                raise ValidationError("A remark is too long.")

        saved = web.save_attendance_rows(on_date, [{**row, "source": "Manual"} for row in rows])
        return Response({"saved": saved, "message": f"Attendance saved for {saved} employee(s)."})


def write_urls() -> list:
    """URL patterns for the HR write endpoints."""
    return [
        path("hr/mark-attendance", MarkAttendanceView.as_view(), name="hr-mark-attendance"),
        path("hr/my-attendance", MyAttendanceView.as_view(), name="hr-my-attendance"),
        path("hr/my-attendance/<str:event>", MyAttendancePunchView.as_view(),
             name="hr-my-attendance-punch"),
        path("hr/trips/save", SupervisorTripWriteView.as_view(), name="hr-trips-save-new"),
        path("hr/trips/save/<int:pk>", SupervisorTripWriteView.as_view(), name="hr-trips-save"),
        path("hr/employee-payments/save", EmployeePaymentWriteView.as_view(),
             name="hr-employee-payments-save-new"),
        path("hr/employee-payments/save/<int:pk>", EmployeePaymentWriteView.as_view(),
             name="hr-employee-payments-save"),
        path("hr/employee-logins", EmployeeLoginsView.as_view(), name="hr-employee-logins"),
        path("hr/employees/<int:pk>/relieve", EmployeeRelieveView.as_view(),
             name="hr-employee-relieve"),
        path("hr/employee-payment-form", EmployeePaymentFormDataView.as_view(),
             name="hr-employee-payment-form"),
        path("hr/employee-advance-form", EmployeeAdvanceFormDataView.as_view(),
             name="hr-employee-advance-form"),
        path("hr/employee-advances/save", EmployeeAdvanceWriteView.as_view(),
             name="hr-employee-advances-save-new"),
        path("hr/employee-advances/save/<int:pk>", EmployeeAdvanceWriteView.as_view(),
             name="hr-employee-advances-save"),
    ]
