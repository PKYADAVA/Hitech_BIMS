# pylint: disable=no-member
# pylint: disable=logging-fstring-interpolation
"""
Defines views for managing employee records
"""
import json
import logging
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal
import requests
from django.conf import settings
from django.forms import ValidationError
from django.shortcuts import render, get_object_or_404, redirect
from django.utils.dateparse import parse_date
from django.db import transaction
from django.db.models.deletion import ProtectedError
from datetime import datetime
from django.contrib import messages
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.db.models import Q
from django.utils.timezone import now
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.utils.decorators import method_decorator
from django.db.models import Count, Sum
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from calendar import monthrange
from user.services.scoping import warehouse_choices
from hr.models import (
    Attendance,
    Department,
    Designation,
    Employee,
    EmployeeAdvance,
    EmployeeAdvanceRecovery,
    EmployeeLeave,
    Group,
    LeaveSelectedDate,
    LeaveType,
    Payroll,
    PayrollPeriod,
    SalaryComponent,
    Shift,
)
from hr.services import payroll_posting, salary_structure
from hr.validation import validate_employee_data
from inventory.models import Warehouse
from Hitech_BIMS.entry_dates import date_from_query
from user.services.record_reach import records_in_reach

# Configure logger
logger = logging.getLogger(__name__)


@login_required(login_url="login")
def employee_list(request):
    """Display a list of employees."""
    # Vehicles come with the row: a driver registers them on the phone and this
    # is where anyone in HR looks to see what someone travels on. Prefetched so
    # the column costs one query rather than one per employee.
    employees = (Employee.objects.all()
                 .prefetch_related("vehicles")
                 .order_by("id"))

    paginator = Paginator(employees, 10)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    total_count = employees.count()

    return render(
        request,
        "employee_list.html",
        {
            "employee_details": page_obj,
            "total_count": total_count,
        },
    )


@login_required(login_url="login")
def create_new_employee(request):
    """
    adding new employees functionality
    """
    designations_details = Designation.objects.all()
    if request.method == "POST":
        try:
            full_name = request.POST.get("full_name")
            title = request.POST.get("title")
            father_name = request.POST.get("father_name")
            marital_status = request.POST.get("marital_status")
            gender = request.POST.get("gender")
            date_of_birth = request.POST.get("date_of_birth")
            designation_id = request.POST.get("designation")
            salary = request.POST.get("salary")
            blood_group = request.POST.get("blood_group")
            qualification = request.POST.get("qualification")
            driving_license = request.POST.get("driving_license") == "on"
            driving_license_no = request.POST.get("driving_license_no", "").strip() or None
            pan_card = request.POST.get("pan_card")
            aadhar_number = request.POST.get("aadhar_number")
            personal_contact = request.POST.get("personal_contact") or None
            emergency_contact = request.POST.get("emergency_contact") or None
            country = request.POST.get("country")
            correspondence_address = request.POST.get("correspondence_address")
            warehouse_id = request.POST.get("warehouse")
            group_id = request.POST.get("group")
            department_id = request.POST.get("department")
            shift_id = request.POST.get("shift")
            salary_type = request.POST.get("salary_type")
            advance = request.POST.get("advance")
            bank_name = request.POST.get("bank_name")
            date_of_joining = request.POST.get("date_of_joining")
            report_to = request.POST.get("report_to")
            salary_account = request.POST.get("salary_account")
            ifsc_code = request.POST.get("ifsc_code")
            branch_name = request.POST.get("branch_name")
            saving = request.POST.get("saving")
            image = request.FILES.get("image", None)
            # The login this employee *is*. Everything that answers "whose is
            # this" hangs off it — the trip a supervisor logs, and the
            # organizational scope that decides what they see.
            login_id = request.POST.get("user") or None

            error_message = None

            # The two the form marks. Designation is nullable and no longer
            # demanded — see hr.validation.validate_employee_data, which the
            # edit view uses; this create path keeps its own copy of the check
            # and the two had drifted apart.
            if not full_name:
                error_message = "Full Name is required."
            if not warehouse_id:
                error_message = "Warehouse is required."

            if salary and not salary.isdigit():
                error_message = "Salary must be a valid number."

            if error_message is None:
                if date_of_birth:
                    date_of_birth = parse_date(date_of_birth)
                    if not date_of_birth:
                        error_message = "Invalid date format for Date of Birth."
                else:
                    date_of_birth = None

            designation = None
            if error_message is None and designation_id:
                # Blank is a blank now, not a lookup for id "" — which raised
                # rather than leaving the field empty.
                designation = Designation.objects.filter(id=designation_id).first()
                if designation is None:
                    error_message = "Designation not found."

            if error_message:
                logger.error("Validation error: %s", error_message)
                return render(
                    request, "new_employee.html", {"error_message": error_message}
                )
            # Both guarded the same way: an unchosen dropdown posts "", which
            # reached the integer lookup and raised before anything could say
            # which field was at fault — the log only ever showed "Field 'id'
            # expected a number but got ''".
            warehouse = (Warehouse.objects.filter(id=warehouse_id).first()
                         if str(warehouse_id or "").isdigit() else None)
            group = (Group.objects.filter(id=group_id).first()
                     if str(group_id or "").isdigit() else None)
            department = (Department.objects.filter(id=department_id).first()
                          if str(department_id or "").isdigit() else None)
            shift = (Shift.objects.filter(id=shift_id).first()
                     if str(shift_id or "").isdigit() else None)

            employee = Employee(
                full_name=full_name,
                title=title,
                father_name=father_name,
                marital_status=marital_status,
                gender=gender,
                date_of_birth=date_of_birth,
                blood_group=blood_group,
                driving_license=driving_license,
                driving_license_no=driving_license_no if driving_license else None,
                qualification=qualification,
                pan_card=pan_card,
                aadhar_number=aadhar_number,
                personal_contact=personal_contact,
                emergency_contact=emergency_contact,
                country=country,
                correspondence_address=correspondence_address,
                warehouse=warehouse,
                group=group,
                department=department,
                shift=shift,
                salary=int(salary) if salary else 0,
                salary_type=salary_type,
                advance=int(advance) if advance else 0,
                savings=int(saving) if saving else 0,
                # parse_date(None) raises, and the catch-all below turns that
                # into "An error occurred while creating the employee" — a
                # generic failure for a field nobody filled in.
                date_of_joining=parse_date(date_of_joining) if date_of_joining else None,
                report_to=report_to,
                salary_account=salary_account,
                ifsc_code=ifsc_code,
                branch_name=branch_name,
                designation=designation,
                bank_name=bank_name,
                image=image,
                user_id=login_id,
            )
            employee.save()

            messages.success(request, "Employee created successfully.")
            return redirect("employee_list")
        except Exception as e:
            logger.error(f"Error creating employee: {e}")
            return render(
                request,
                "new_employee.html",
                {"error_message": "An error occurred while creating the employee."},
            )
    context = {
        "designation_detail": designations_details,
        "group_detail": Group.objects.all(),
        "warehouse_detail": Warehouse.objects.all(),
        "department_detail": Department.objects.filter(is_active=True).order_by("name"),
        "shift_detail": Shift.objects.filter(is_active=True).order_by("name"),
        "login_detail": available_logins(),
    }
    return render(request, "new_employee.html", context)


def available_logins(employee=None):
    """Logins that can be attached to an employee, plus this one's own.

    Employee.user is a OneToOne, so a login already claimed by someone else is
    not on offer — picking it would move the link and silently unscope whoever
    had it. The employee's current login stays in the list so an edit does not
    look like it is about to clear it.
    """
    from django.contrib.auth.models import User

    taken = set(Employee.objects.exclude(user=None).values_list("user_id", flat=True))
    if employee is not None and employee.user_id:
        taken.discard(employee.user_id)
    return User.objects.exclude(id__in=taken).order_by("username")


@login_required(login_url="login")
def edit_employee(request, pk):
    """
    View function to handle employee editing.
    """
    try:
        employee = get_object_or_404(Employee, pk=pk)

        if request.method == "POST":
            try:
                is_valid, error_message = validate_employee_data(request.POST)
                if not is_valid:
                    messages.error(request, error_message)
                    raise ValidationError(error_message)

                with transaction.atomic():
                    employee.full_name = request.POST.get("full_name")
                    employee.title = request.POST.get("title")
                    employee.user_id = request.POST.get("user") or None
                    employee.father_name = request.POST.get("father_name")

                    employee.marital_status = request.POST.get("marital_status")
                    employee.gender = request.POST.get("gender")
                    employee.date_of_birth = request.POST.get("date_of_birth") or None
                    employee.blood_group = request.POST.get("blood_group")
                    employee.driving_license = bool(request.POST.get("driving_license"))
                    employee.driving_license_no = (
                        request.POST.get("driving_license_no", "").strip() or None
                        if employee.driving_license else None
                    )

                    designation_id = request.POST.get("designation")
                    if designation_id:
                        employee.designation = get_object_or_404(
                            Designation, id=designation_id
                        )
                    warehouse_id = request.POST.get("warehouse")
                    employee.warehouse = (
                        Warehouse.objects.filter(id=warehouse_id).first()
                        if warehouse_id else None
                    )
                    group_id = request.POST.get("group")
                    employee.group = (
                        Group.objects.filter(id=group_id).first() if group_id else None
                    )
                    department_id = request.POST.get("department")
                    employee.department = (
                        Department.objects.filter(id=department_id).first()
                        if department_id else None
                    )
                    shift_id = request.POST.get("shift")
                    employee.shift = (
                        Shift.objects.filter(id=shift_id).first() if shift_id else None
                    )

                    if request.POST.get("salary"):
                        employee.salary = float(request.POST.get("salary"))
                    employee.salary_type = request.POST.get("salary_type")
                    if request.POST.get("advance"):
                        employee.advance = float(request.POST.get("advance"))
                    if request.POST.get("saving"):
                        employee.savings = float(request.POST.get("saving"))

                    emergency_contact = request.POST.get("emergency_contact", None)

                    if emergency_contact:
                        try:
                            employee.emergency_contact = int(emergency_contact)
                        except ValueError:
                            employee.emergency_contact = None
                    else:
                        employee.emergency_contact = None
                    employee.personal_contact = request.POST.get("personal_contact") or None
                    employee.country = request.POST.get("country")
                    employee.correspondence_address = request.POST.get(
                        "correspondence_address"
                    )

                    employee.salary_account = request.POST.get("salary_account")
                    employee.bank_name = request.POST.get("bank_name")
                    employee.ifsc_code = request.POST.get("ifsc_code")
                    employee.branch_name = request.POST.get("branch_name")

                    employee.qualification = request.POST.get("qualification")
                    employee.pan_card = request.POST.get("pan_card")
                    employee.aadhar_number = request.POST.get("aadhar_number")
                    employee.report_to = request.POST.get("report_to")
                    if request.POST.get("leaves"):
                        employee.leaves = int(request.POST.get("leaves"))

                    if request.FILES.get("image"):
                        employee.image = request.FILES.get("image", None)

                    if request.POST.get("date_of_joining"):
                        employee.date_of_joining = parse_date(
                            request.POST.get("date_of_joining"),
                        )

                    employee.save()

                    messages.success(request, "Employee updated successfully")
                    return redirect("employee_list")

            except ValidationError as e:
                logger.error(f"Validation error while updating employee {pk}: {str(e)}")
                messages.error(request, str(e))
            except Exception as e:
                logger.error(f"Error updating employee {pk}: {str(e)}")
                messages.error(request, "An error occurred while updating employee")

        context = {
            "employee": employee,
            "designation_detail": Designation.objects.all(),
            "group_detail": Group.objects.all(),
            "warehouse_detail": Warehouse.objects.all(),
            "department_detail": Department.objects.filter(is_active=True).order_by("name"),
            "shift_detail": Shift.objects.filter(is_active=True).order_by("name"),
            "login_detail": available_logins(employee),
        }

        return render(request, "edit_employee.html", context)

    except Exception as e:
        logger.error(
            f"Unexpected error in edit_employee view for employee {pk}: {str(e)}"
        )
        messages.error(request, "An unexpected error occurred")
        return redirect("employee_list")


@login_required(login_url="login")
def delete_employee(request, id):
    """Delete an employee."""
    if request.method == "GET":
        try:
            employee = get_object_or_404(Employee, id=id)
            employee_id = employee.id
            employee.delete()
            # Return response with employee ID
            return JsonResponse(
                {
                    "success": True,
                    "message": "Employee deleted successfully.",
                    "employee_id": employee_id,
                }
            )
        except Employee.DoesNotExist:
            return JsonResponse(
                {"success": False, "message": "Employee not found."}, status=404
            )
        except Exception as e:
            return JsonResponse(
                {"success": False, "message": f"An unexpected error occurred: {e}"},
                status=500,
            )
    else:
        return JsonResponse(
            {"success": False, "message": "Invalid request method."}, status=400
        )


@method_decorator(login_required(login_url="login"), name="dispatch")
class RelieveEmployeeView(View):
    """Class-based view to relieve an employee."""

    def get(self, request, id):
        """
        Handle GET requests to relieve an employee.
        """
        try:
            employee = get_object_or_404(Employee, id=id)
            if employee.relieve:
                return JsonResponse(
                    {"success": False, "message": "Employee is already relieved."}
                )
            employee.relieve = True
            employee.save()
            # Return response with updated data
            return JsonResponse(
                {
                    "success": True,
                    "message": "Employee relieved successfully.",
                    "employee_id": employee.id,
                    "relieve_status": employee.relieve,
                }
            )
        except Employee.DoesNotExist:
            return JsonResponse(
                {"success": False, "message": "Employee not found."}, status=404
            )
        except Exception as e:
            return JsonResponse(
                {"success": False, "message": f"An unexpected error occurred: {e}"},
                status=500,
            )


@login_required(login_url="login")
def leave_calendar_holidays(request):
    """Proxy for the Calendarific holiday lookup used by the Leave Placed
    calendar — keeps the API key server-side instead of exposed in public
    static JS. GET params: year (required), month (0-11, optional filter,
    matching JS Date.getMonth())."""
    year = request.GET.get("year")
    month = request.GET.get("month")
    if not year or not year.isdigit():
        return JsonResponse({"error": "A valid year is required."}, status=400)

    if not settings.CALENDARIFIC_API_KEY:
        # No key configured — degrade to "no holidays" rather than error,
        # matching the previous client-side behaviour on a failed fetch.
        return JsonResponse({"holidays": []})

    try:
        response = requests.get(
            "https://calendarific.com/api/v2/holidays",
            params={
                "api_key": settings.CALENDARIFIC_API_KEY,
                "country": settings.CALENDARIFIC_COUNTRY,
                "year": year,
            },
            timeout=10,
        )
        response.raise_for_status()
        holidays = response.json().get("response", {}).get("holidays", [])
    except (requests.RequestException, ValueError) as e:
        logger.warning(f"Calendarific holiday lookup failed: {e}")
        return JsonResponse({"holidays": []})

    if month is not None and month.lstrip("-").isdigit():
        month = int(month)
        holidays = [
            h for h in holidays
            if date.fromisoformat(h["date"]["iso"][:10]).month - 1 == month
        ]

    return JsonResponse({"holidays": holidays})


@method_decorator(login_required(login_url="login"), name="dispatch")
@method_decorator(csrf_exempt, name="dispatch")
class EmployeeLeaveRequest(View):
    """Class-based view to mark leave for an employee."""

    def get(self, request):
        """
        Handle GET requests to mark leave for an employee.
        """
        try:
            employee_details = Employee.objects.all().order_by("employee_id")
            context = {"employee_details": employee_details}
        except Exception as e:
            logger.error(f"Error fetching employee details: {e}")
            return JsonResponse(
                {"success": False, "message": "Error fetching employee details"},
                status=500,
            )
        return render(request, "employee_leave.html", context)

    def post(self, request):
        """
        Handle POST requests to mark leave for an employee.
        """
        data = json.loads(request.body)
        employee_id = data.get("employee_id")
        selected_dates = data.get("selected_dates", [])
        reason = data.get("reason")
        leave_type = data.get("leave_type")
        # breakpoint()
        if not isinstance(selected_dates, list) or not all(
            isinstance(date, str) for date in selected_dates
        ):
            return JsonResponse(
                {"success": False, "message": "Invalid selected dates."}, status=400
            )

        if not employee_id or not selected_dates or not reason:
            return JsonResponse(
                {"success": False, "message": "All fields are required."}, status=400
            )

        try:
            with transaction.atomic():
                employee = Employee.objects.filter(id=employee_id).first()
                if not employee:
                    return JsonResponse(
                        {"success": False, "message": "Employee not found."}, status=404
                    )

                leave_request = EmployeeLeave.objects.create(
                    employee=employee,
                    reason=reason,
                    leave_type=leave_type,
                )

                for date in selected_dates:
                    LeaveSelectedDate.objects.create(
                        leave_request=leave_request,
                        date=date,
                    )

        except Exception as e:
            logger.error(f"Error marking leave for employee {employee_id}: {e}")
            return JsonResponse(
                {"success": False, "message": "An error occurred while marking leave."},
                status=500,
            )

        return JsonResponse({"success": True, "message": "Leave marked successfully."})


from django.db.models import Sum, Case, When, Value, FloatField, Count


@method_decorator(login_required(login_url="login"), name="dispatch")
@method_decorator(csrf_exempt, name="dispatch")
class EmployeeLeaveDashboard(View):
    """Class-based view to display employee leave dashboard."""

    def get(self, request):
        """Handle GET requests to display employee leave dashboard."""
        # The local calendar day: this is only ever read for its year and
        # month, and a UTC clock does not reach them until 05:30 local — so a
        # leave raised at 01:00 IST on 1 January was counted into December.
        current_date = timezone.localdate()

        employee_id = request.GET.get(
            "employee_id"
        )  # Retrieve employee_id from the payload
        to_date = request.GET.get("to_date")
        from_date = request.GET.get("from_date")

        if employee_id:
            try:
                # Fetch leave details for the specific employee
                employee_leave = (
                    EmployeeLeave.objects.filter(id=employee_id)
                    .prefetch_related("selected_dates")
                    .first()
                )

                if not employee_leave:
                    return JsonResponse(
                        {"error": "Employee leave not found."}, status=404
                    )

                selected_dates = list(
                    employee_leave.selected_dates.values_list("date", flat=True)
                )
                return JsonResponse({"selected_dates": selected_dates}, status=200)
            except Exception as e:
                logger.exception(f"Error fetching employee leave details: {e}")
                return JsonResponse(
                    {"error": "An error occurred while fetching leave details."},
                    status=500,
                )

        elif to_date and from_date:
            try:
                # Convert 'to_date' and 'from_date' to datetime objects
                to_date = datetime.strptime(to_date, "%Y-%m-%d")
                from_date = datetime.strptime(from_date, "%Y-%m-%d")

                # Fetch leave details within the date range
                employee_leave_details = list(
                    EmployeeLeave.objects.annotate(total_days=Count("selected_dates"))
                    .filter(
                        employee__isnull=False,
                        created_date__date__gte=date_from_query(from_date),
                        created_date__date__lte=date_from_query(to_date),
                    )
                    .values(
                        "id",
                        "employee__employee_id",  # Assuming employee has an 'employee_id' field
                        "employee__full_name",  # Assuming employee has a 'full_name' field
                        "leave_type",
                        "reason",
                        "status",
                        "total_days",
                    )
                )

                # Count total pending and approved leaves within the date range
                total_pending_leaves = EmployeeLeave.objects.filter(
                    status="Pending",
                    created_date__date__gte=date_from_query(from_date),
                    created_date__date__lte=date_from_query(to_date),
                ).count()

                total_approved_leaves = EmployeeLeave.objects.filter(
                    status="Approved",
                    created_date__date__gte=date_from_query(from_date),
                    created_date__date__lte=date_from_query(to_date),
                ).count()

                response_data = {
                    "leave_details": employee_leave_details,
                    "total_pending_leaves": total_pending_leaves,
                    "total_approved_leaves": total_approved_leaves,
                    "total_employees": Employee.objects.count(),
                }

                return JsonResponse(response_data, status=200)

            except ValueError:
                logger.error("Invalid date format.")
                return JsonResponse({"error": "Invalid date format."}, status=400)

        else:
            employee_leave_details = (
                EmployeeLeave.objects.filter(
                    employee__isnull=False,
                    created_date__year=current_date.year,  # Current year
                    created_date__month=current_date.month,  # Current month
                )
                .prefetch_related(
                    "selected_dates"
                )  # Fetch related selected_dates for each leave request
                .annotate(
                    total_days=Sum(
                        Case(
                            When(
                                leave_type="Full Day", then=Value(1.0)
                            ),  # Full Day = 1 day
                            When(
                                leave_type="First Half", then=Value(0.5)
                            ),  # First Half = 0.5 day
                            When(
                                leave_type="Second Half", then=Value(0.5)
                            ),  # Second Half = 0.5 day
                            default=Value(0.0),  # Default to 0 if no match
                            output_field=FloatField(),
                        )
                    )  # Sum leave days based on leave type
                )
                .annotate(
                    total_selected_dates=Count(
                        "selected_dates"
                    )  # Count number of selected dates
                )
                .annotate(
                    total_leave_days=Sum(
                        Case(
                            When(
                                leave_type="Full Day", then=Value(1.0)
                            ),  # Full Day = 1 day per selected date
                            When(
                                leave_type="First Half", then=Value(0.5)
                            ),  # First Half = 0.5 day per selected date
                            When(
                                leave_type="Second Half", then=Value(0.5)
                            ),  # Second Half = 0.5 day per selected date
                            default=Value(0.0),  # Default to 0 if no match
                            output_field=FloatField(),
                        )
                    )
                    * Count(
                        "selected_dates"
                    )  # Multiply the days per leave type by the number of selected dates
                )
            )

            # Count total pending and approved leaves for the current month
            total_pending_leaves = EmployeeLeave.objects.filter(
                status="Pending",
                created_date__year=current_date.year,
                created_date__month=current_date.month,
            ).count()

            total_approved_leaves = EmployeeLeave.objects.filter(
                status="Approved",
                created_date__year=current_date.year,
                created_date__month=current_date.month,
            ).count()

            # Entitlement against leave taken, for one employee at a time —
            # a balance is a per-person figure, so it only appears once the
            # page is asked about somebody.
            from hr.services.leave_balance import leave_balance

            balance_employee_id = request.GET.get("balance_employee")
            balance_year = request.GET.get("balance_year") or current_date.year
            try:
                balance_year = int(balance_year)
            except (TypeError, ValueError):
                balance_year = current_date.year

            balance_employee, balances = None, []
            if balance_employee_id:
                balance_employee = Employee.objects.filter(
                    id=balance_employee_id).first()
                if balance_employee:
                    balances = leave_balance(balance_employee, balance_year)

            context = {
                "leave_details": employee_leave_details,
                "total_pending_leaves": total_pending_leaves,
                "total_approved_leaves": total_approved_leaves,
                "total_employees": Employee.objects.filter(relieve=False).count(),
                "balance_employees": Employee.objects.filter(relieve=False)
                                             .order_by("full_name"),
                "balance_employee": balance_employee,
                "balance_year": balance_year,
                "balance_years": range(current_date.year, current_date.year - 5, -1),
                "balances": balances,
            }

            return render(request, "employee_leave_details.html", context)

    def post(self, request):
        """Handle POST requests to update leave status."""
        leave_id = request.POST.get("leave_id")
        new_status = request.POST.get("status")

        if not leave_id or not new_status:
            logger.error(f"Invalid data: leave_id={leave_id}, new_status={new_status}.")
            return JsonResponse({"error": "Invalid data provided."}, status=400)

        if new_status not in ["Pending", "Approved", "Rejected"]:
            logger.warning(f"Invalid status value: {new_status}.")
            return JsonResponse({"error": "Invalid status provided."}, status=400)

        try:
            leave = get_object_or_404(EmployeeLeave, id=leave_id)
            leave.status = new_status
            leave.save()

            # Current month filter
            current_month = now().month
            current_year = now().year

            # Count of pending and approved leaves in current month
            total_pending_leaves = EmployeeLeave.objects.filter(
                status="Pending",
                created_date__month=current_month,
                created_date__year=current_year,
            ).count()

            total_approved_leaves = EmployeeLeave.objects.filter(
                status="Approved",
                created_date__month=current_month,
                created_date__year=current_year,
            ).count()

            total_employees = Employee.objects.count()

            return JsonResponse(
                {
                    "success": "Leave status updated successfully.",
                    "leave_id": leave_id,
                    "new_status": leave.status,
                    "total_pending_leaves": total_pending_leaves,
                    "total_approved_leaves": total_approved_leaves,
                    "total_employees": total_employees,
                }
            )

        except Exception as e:
            logger.exception(
                f"Error updating leave status for Leave ID {leave_id}. {e}"
            )
            return JsonResponse(
                {"error": "An error occurred while updating leave status."}, status=500
            )


@method_decorator(login_required(login_url="login"), name="dispatch")
class EmployeeAttendanceListAPIView(View):
    """Class-based view to handle employee attendance using API."""

    def get(self, request):
        """Handle GET requests to fetch all employee attendance records."""
        try:
            context = {
                "employees": Employee.objects.filter(relieve=False).order_by(
                    "full_name"
                ),
                "attendances": Attendance.objects.select_related("employee").order_by(
                    "-date", "-check_in_time"
                ),
            }
            return render(request, "employee_attendance.html", context)
        except Exception as e:
            logger.error("Error fetching attendance records: %s", e)
            return JsonResponse({"error": str(e)}, status=500)


@method_decorator(login_required(login_url="login"), name="dispatch")
@method_decorator(csrf_exempt, name="dispatch")
class EmployeeAttendance(View):
    """Class-based view to handle employee attendance."""

    def get(self, request, id=None):
        """Handle GET requests to display employee attendance or get specific attendance."""
        current_date = timezone.localdate()  # local day, see above
        to_date = request.GET.get("to_date")
        from_date = request.GET.get("from_date")
        if id:
            try:
                attendance = get_object_or_404(Attendance, id=id)
                return JsonResponse(
                    {
                        "id": attendance.id,
                        "employee_id": attendance.employee.employee_id,
                        "employee_name": attendance.employee.full_name,
                        "designation": (
                            attendance.employee.designation.title
                            if attendance.employee.designation
                            else None
                        ),
                        "date": attendance.date.strftime("%Y-%m-%d"),
                        "check_in_time": (
                            attendance.check_in_time.strftime("%H:%M")
                            if attendance.check_in_time
                            else ""
                        ),
                        "check_out_time": (
                            attendance.check_out_time.strftime("%H:%M")
                            if attendance.check_out_time
                            else ""
                        ),
                        "status": attendance.status,
                    }
                )
            except Exception as e:
                logger.error("Error fetching attendance record: %s", e)
                return JsonResponse({"error": str(e)}, status=400)

        elif to_date and from_date:
            try:
                # Parse the from_date and to_date strings to datetime objects
                from_date = datetime.strptime(from_date, "%Y-%m-%d").date()
                to_date = datetime.strptime(to_date, "%Y-%m-%d").date()

                # Filter records between from_date and to_date
                attendances = (
                    Attendance.objects.filter(
                        Q(created_date__gte=date_from_query(from_date)) & Q(created_date__lte=date_from_query(to_date))
                    )
                    .select_related("employee")
                    .order_by("-created_date", "-check_in_time")
                )

                data = {
                    "attendances": list(
                        attendances.values(
                            "id",
                            "employee__employee_id",
                            "employee__designation__title",
                            "employee__full_name",
                            "date",
                            "check_in_time",
                            "check_out_time",
                            "status",
                        )
                    ),
                }
                return JsonResponse(data)

            except ValueError as e:
                logger.error("Invalid date format: %s", e)
                return JsonResponse(
                    {"error": "Invalid date format. Use YYYY-MM-DD."}, status=400
                )

        else:
            attendances = (
                Attendance.objects.filter(
                    Q(created_date__year=current_date.year)
                    & Q(created_date__month=current_date.month)
                )
                .select_related("employee")
                .order_by("-created_date", "-check_in_time")
            )

            data = {
                "attendances": list(
                    attendances.values(
                        "id",
                        "employee__employee_id",
                        "employee__designation__title",
                        "employee__full_name",
                        "date",
                        "check_in_time",
                        "check_out_time",
                        "status",
                    )
                ),
            }
            return JsonResponse(data)

    def post(self, request):
        """Handle POST requests to create a new attendance record."""
        try:
            data = json.loads(request.body)
            employee = get_object_or_404(Employee, id=data.get("employee_id"))

            # Create attendance record
            attendance = Attendance.objects.create(
                employee=employee,
                date=data.get("date"),
                check_in_time=data.get("check_in_time") or None,
                check_out_time=data.get("check_out_time") or None,
                status=data.get("status", "Present"),
            )

            return JsonResponse(
                {
                    "message": "Attendance record created successfully",
                    "id": attendance.id,
                    "employee_id": employee.employee_id,
                    "employee_name": employee.full_name,
                    "designation": (
                        employee.designation.title if employee.designation else None
                    ),
                    "date": attendance.date,
                    "status": attendance.status,
                },
                status=201,
            )
        except Exception as e:
            logger.error("Error creating attendance record: %s", e)
            return JsonResponse({"error": str(e)}, status=400)

    def put(self, request, id=None):
        try:
            # Check if the request method is PUT and the body contains form-encoded data
            if request.method == "PUT":
                # If data is sent as URL-encoded form data, access it with request.POST
                data = json.loads(request.body)

                # If no ID is passed in the URL, try to get it from the request body
                attendance_id = id or data.get(
                    "attendance_id"
                )  # use "attendance_id" here
                attendance = get_object_or_404(Attendance, id=attendance_id)

                # Update attendance record with the provided data
                attendance.date = data.get("date", attendance.date)
                attendance.check_in_time = data.get("check_in_time") or None
                attendance.check_out_time = data.get("check_out_time") or None
                attendance.status = data.get("status", attendance.status)
                attendance.save()

                return JsonResponse(
                    {
                        "message": "Attendance record updated successfully",
                        "attendance": {
                            "attendance_id": attendance.id,
                            "employee_id": attendance.employee.employee_id,
                            "date": attendance.date,
                            "check_in_time": attendance.check_in_time,
                            "check_out_time": attendance.check_out_time,
                            "status": attendance.status,
                        },
                    }
                )
            else:
                return JsonResponse({"error": "Invalid request method"}, status=405)

        except Exception as e:
            logger.error("Error updating attendance record: %s", e)
            return JsonResponse({"error": str(e)}, status=400)

    def delete(self, request, id=None):
        """Handle DELETE requests to delete an attendance record."""
        try:
            attendance = get_object_or_404(Attendance, id=id)
            attendance.delete()
            return JsonResponse(
                {
                    "success": True,
                    "message": "Attendance record deleted successfully",
                    "id": id,
                },
                status=200,
            )
        except Exception as e:
            logger.error("Error deleting attendance record: %s", e)
            return JsonResponse({"error": str(e)}, status=400)


@method_decorator(login_required(login_url="login"), name="dispatch")
@method_decorator(csrf_exempt, name="dispatch")
class EmployeePayrollDashboardView(View):
    """Class-based view to handle employee payroll dashboard."""

    def get(self, request):
        """Render the payroll dashboard page."""
        employees = Employee.objects.filter(relieve=False)
        return render(request, "employee_payroll.html", {"employee_detail": employees})

    def post(self, request):
        """Handle POST request to calculate monthly salary."""
        employee_id = request.POST.get("employee_id")
        year = int(request.POST.get("year"))
        month = int(request.POST.get("month"))
        advance_recovery = request.POST.get("advance_recovery") or 0

        try:
            employee = Employee.objects.get(id=employee_id)
            payroll = self.generate_payroll(
                employee, year, month, user=request.user,
                advance_recovery=advance_recovery)

            return JsonResponse(
                {
                    "success": True,
                    "payroll_id": payroll.id,
                    "employee": employee.full_name,
                    "month": month,
                    "year": year,
                    "total_working_days": payroll.total_working_days,
                    "payable_salary": round(payroll.payable_salary, 2),
                    "gross_salary": payroll.gross_salary,
                    "deductions": round(payroll.deductions, 2),
                    "net_salary": round(payroll.net_salary, 2),
                    "advance_outstanding": round(
                        EmployeeAdvance.outstanding_for(employee), 2),
                },
                status=200,
            )

        except Employee.DoesNotExist:
            logger.error("Employee with ID %s not found.", employee_id)
            return JsonResponse(
                {"success": False, "message": "Employee not found"}, status=404
            )
        except Exception as e:
            logger.error("Error calculating payroll: %s", e)
            return JsonResponse(
                {"success": False, "message": "An error occurred"}, status=500
            )

    def generate_payroll(self, employee, year, month, user=None, advance_recovery=0):
        """
        Generate payroll for an employee based on attendance and leave records.
        If the employee has no attendance or leave in the given month, set working days to 0.
        """
        # A locked month has been paid out. Re-running it would restate
        # figures somebody has already acted on, so it is refused rather
        # than quietly overwritten.
        if PayrollPeriod.is_locked(year, month):
            raise ValidationError(
                f"Payroll for {month:02d}/{year} is locked and cannot be "
                f"processed. Unlock the period first.")

        # Get the number of days in the month
        _, total_days = monthrange(year, month)
        start_date = date(year, month, 1)
        end_date = date(year, month, total_days)

        # Fetch attendance and leave records
        attendance_records = Attendance.objects.filter(
            employee=employee, date__range=(start_date, end_date)
        )
        # Approved only, and paid only. Both were missing: a Pending — or
        # even Rejected — request was counted as a day worked and paid for,
        # and every leave was treated as paid because there was no category
        # saying otherwise. A request with no category predates leave types
        # and stays paid, which is what it was implicitly granted then.
        leave_records = LeaveSelectedDate.objects.filter(
            leave_request__employee=employee,
            leave_request__status="Approved",
            date__range=(start_date, end_date),
        ).filter(
            Q(leave_request__leave_category__isnull=True)
            | Q(leave_request__leave_category__is_paid=True)
        )

        # Initialize working days counter
        working_days = 0

        # Iterate through each day of the month
        for day in range(1, total_days + 1):
            current_date = date(year, month, day)

            # Skip weekends (Saturday & Sunday)
            if current_date.weekday() in [5, 6]:  # 5 = Saturday, 6 = Sunday
                continue

            # Check attendance status
            attendance = attendance_records.filter(date=current_date).first()
            if attendance:
                if attendance.status == "Present":
                    working_days += 1
                elif attendance.status in ["First Half", "Second Half"]:
                    working_days += 0.5

            # Check if the employee was on leave
            elif leave_records.filter(date=current_date).exists():
                working_days += 1

        # If no attendance or leave records, set working days to 0
        if not attendance_records.exists() and not leave_records.exists():
            working_days = 0

        # Days that could have been worked — weekdays, the same ones the
        # loop above counts. The denominator for pro-rating a structure.
        payable_days = sum(
            1 for day in range(1, total_days + 1)
            if date(year, month, day).weekday() not in (5, 6)
        )

        # What the days worked earn, before anything is taken off. Decimal
        # throughout: working_days carries half-days as floats, and
        # float * Decimal is a TypeError.
        #
        # An employee with a salary structure is paid from it, pro-rated for
        # the days worked. One without is paid exactly as before — the flat
        # daily wage — so filling in no structure changes nobody's pay.
        earned_ratio = (Decimal(str(working_days)) / Decimal(str(payable_days))
                        if payable_days else Decimal("0"))
        structured_gross, used_structure = salary_structure.compute_gross(
            employee, date(year, month, 1), earned_ratio)

        if used_structure:
            payable_salary = structured_gross
        else:
            payable_salary = (
                Decimal(str(working_days)) * Decimal(str(employee.daily_wage))
                if working_days > 0 else Decimal("0"))

        # Release anything this month already recovered before asking what is
        # outstanding, or a re-run would see its own earlier recovery as money
        # already repaid and cap itself too low.
        _release_advance_recovery(employee, year, month)

        # How much of the outstanding advance to take back this month. The
        # operator decides — a recovery is a conversation with the employee,
        # not a rule — but never more than is owed, and never more than the
        # month earned: an advance bigger than the wages is recovered over
        # following months rather than clawed back as a negative payslip.
        outstanding = Decimal(str(EmployeeAdvance.outstanding_for(employee)))
        requested = Decimal(str(advance_recovery or 0))
        deductions = max(min(requested, outstanding, payable_salary), Decimal("0"))
        net_salary = payable_salary - deductions

        # Save or update payroll record
        payroll, created = Payroll.objects.update_or_create(
            employee=employee,
            month=month,
            year=year,
            defaults={
                "gross_salary": salary_structure.full_month_gross(
                    employee, date(year, month, 1)),
                "deductions": deductions,
                "net_salary": net_salary,
                "total_working_days": working_days,
                "payable_salary": payable_salary,
            },
        )

        # Rebuild this month's recoveries from scratch, so re-running a month
        # replaces what it took rather than taking it twice.
        _allocate_advance_recovery(payroll, employee, deductions)

        # Raise the wage cost and what is owed for it, if the books are
        # taking it yet. Re-generating a month cancels the previous accrual
        # and posts the new figure rather than adding a second one.
        payroll_posting.post_payroll_if_enabled(payroll, user=user)

        return payroll


def _allocate_advance_recovery(payroll, employee, total):
    """Spread this month's recovery across the employee's open advances.

    Oldest first, so the longest-standing debt clears before a newer one.
    The month's recoveries are rebuilt each run — a re-generated payroll
    replaces what it took rather than recovering the same money twice — and
    every touched advance's running total is recomputed from the rows that
    survive, so nothing drifts.
    """
    touched = set()
    remaining = Decimal(str(total or 0))
    for advance in (EmployeeAdvance.objects
                    .filter(employee=employee)
                    .order_by("date", "id")):
        if remaining <= 0:
            break
        take = min(Decimal(str(advance.outstanding)), remaining)
        if take <= 0:
            continue
        EmployeeAdvanceRecovery.objects.create(
            advance=advance, payroll=payroll, amount=take)
        remaining -= take
        touched.add(advance.id)

    _resync_recovered(touched)


def _release_advance_recovery(employee, year, month):
    """Undo whatever a previous run of this month recovered.

    Called before the month is recalculated, so the figures it works from
    are what was outstanding *going into* the month rather than what its own
    earlier attempt left behind.
    """
    payroll = Payroll.objects.filter(
        employee=employee, year=year, month=month).first()
    if payroll is None:
        return
    touched = set(payroll.advance_recoveries.values_list("advance_id", flat=True))
    payroll.advance_recoveries.all().delete()
    _resync_recovered(touched)


def _resync_recovered(advance_ids):
    """Rebuild each advance's running total from the recovery rows it has.

    The total is stored rather than summed on read, so it has to be put
    back in step whenever rows are added or removed.
    """
    for advance in EmployeeAdvance.objects.filter(id__in=advance_ids):
        advance.recovered = (advance.recoveries.aggregate(
            t=Sum("amount"))["t"] or Decimal("0"))
        advance.save(update_fields=["recovered"])


def run_payroll_for_month(year, month, user=None, employee_ids=None):
    """Process a whole month for every active employee, or a named subset.

    Each employee is its own transaction. One of them failing — a missing
    ledger, a bad structure — must not take the other forty down with it,
    so the failure is recorded against that name and the run carries on.
    Reuses generate_payroll rather than reimplementing it: there is one
    definition of what a month pays, and this is not a second one.
    """
    view = EmployeePayrollDashboardView()
    employees = Employee.objects.exclude(relieve=True).order_by("full_name")
    if employee_ids:
        employees = employees.filter(id__in=employee_ids)

    processed, skipped, failed = [], [], []
    for employee in employees:
        try:
            with transaction.atomic():
                payroll = view.generate_payroll(employee, year, month, user=user)
            if payroll.total_working_days:
                processed.append({"employee": employee.full_name,
                                  "payable": str(payroll.payable_salary),
                                  "net": str(payroll.net_salary)})
            else:
                # Nothing attended and no paid leave: a real outcome, not a
                # failure, but worth separating from a month actually worked.
                skipped.append({"employee": employee.full_name,
                                "reason": "No attendance or paid leave"})
        except Exception as exc:  # noqa: BLE001 - reported, not swallowed
            logger.error("Payroll failed for %s (%s/%s): %s",
                         employee.full_name, month, year, exc)
            message = (" ".join(exc.messages)
                       if hasattr(exc, "messages") else str(exc))
            failed.append({"employee": employee.full_name, "reason": message})

    return {"processed": processed, "skipped": skipped, "failed": failed}


@login_required(login_url="login")
@require_POST
def payroll_run_all(request):
    """Process every active employee for one month."""
    try:
        year = int(request.POST.get("year"))
        month = int(request.POST.get("month"))
    except (TypeError, ValueError):
        return JsonResponse({"success": False,
                             "message": "Choose a year and a month."}, status=400)

    if PayrollPeriod.is_locked(year, month):
        return JsonResponse(
            {"success": False,
             "message": f"Payroll for {month:02d}/{year} is locked. "
                        f"Unlock the period first."}, status=400)

    result = run_payroll_for_month(year, month, user=request.user)
    return JsonResponse({
        "success": True, "year": year, "month": month,
        "processed_count": len(result["processed"]),
        "skipped_count": len(result["skipped"]),
        "failed_count": len(result["failed"]),
        **result,
    })


@login_required(login_url="login")
@require_POST
def payroll_period_lock(request):
    """Lock or unlock a payroll month.

    Gated on the payroll tab's own edit right: deciding a month is closed
    is a statement about the books, not something viewing payroll confers.
    """
    from user.access import user_can

    if not user_can(request.user, "payroll", "edit"):
        return JsonResponse(
            {"success": False,
             "message": "You are not allowed to lock or unlock payroll periods."},
            status=403)

    try:
        year = int(request.POST.get("year"))
        month = int(request.POST.get("month"))
    except (TypeError, ValueError):
        return JsonResponse({"success": False,
                             "message": "Choose a year and a month."}, status=400)

    lock = request.POST.get("lock") in ("true", "True", "on", "1")
    period, _created = PayrollPeriod.objects.get_or_create(year=year, month=month)

    warning = None
    if lock:
        # Locking a month nobody has processed closes it against work that
        # was never done, which is almost always a mistake worth naming.
        if not Payroll.objects.filter(year=year, month=month).exists():
            warning = (f"No payroll has been processed for {month:02d}/{year}. "
                       f"The period is locked, but there is nothing in it.")
        period.status = "Locked"
        period.locked_by = request.user
        period.locked_at = timezone.now()
    else:
        period.status = "Open"
        period.locked_by = None
        period.locked_at = None
    period.save()

    return JsonResponse({
        "success": True, "status": period.status,
        "year": year, "month": month, "warning": warning,
        "message": f"Payroll for {month:02d}/{year} is now {period.status.lower()}.",
    })


@login_required(login_url="login")
def payroll_period_status(request):
    """Whether a given month is open or locked, for the screen to show."""
    try:
        year = int(request.GET.get("year"))
        month = int(request.GET.get("month"))
    except (TypeError, ValueError):
        return JsonResponse({"error": "Choose a year and a month."}, status=400)
    return JsonResponse({
        "year": year, "month": month,
        "locked": PayrollPeriod.is_locked(year, month),
    })


@login_required(login_url="login")
def payslip(request, payroll_id):
    """One employee's payslip for one month, laid out to print.

    The per-component breakdown is not stored on Payroll — only the totals
    are — so it is recomputed here from the employee's structure, using the
    same earned ratio and the same ``date(year, month, 1)`` reading of that
    structure that ``generate_payroll`` used. An employee with no structure
    has nothing to break down, and their whole pay is the one Basic line
    the flat path actually pays them.
    """
    from account.models import company_for_warehouse
    from calendar import monthrange as _monthrange

    payroll = get_object_or_404(
        Payroll.objects.select_related(
            "employee", "employee__designation", "employee__department",
            "employee__warehouse"),
        id=payroll_id)
    employee = payroll.employee
    on_date = date(payroll.year, payroll.month, 1)

    _, total_days = _monthrange(payroll.year, payroll.month)
    payable_days = sum(
        1 for day in range(1, total_days + 1)
        if date(payroll.year, payroll.month, day).weekday() not in (5, 6)
    )
    worked = Decimal(str(payroll.total_working_days or 0))
    earned_ratio = (worked / Decimal(str(payable_days))
                    if payable_days else Decimal("0"))

    earnings, deductions = salary_structure.breakdown_for_month(
        employee, on_date, earned_ratio)
    if not earnings:
        # No structure: the flat path pays the whole thing as basic salary,
        # so that is what the slip shows rather than an empty table.
        earnings = [{"component": None, "name": "Basic Salary",
                     "amount": Decimal(str(payroll.payable_salary or 0))}]

    # Advances recovered this month are a deduction like any other, but they
    # name the advance they came off so the employee can follow the balance.
    recoveries = list(payroll.advance_recoveries.select_related("advance"))
    deduction_rows = [{"name": d["name"], "amount": d["amount"]} for d in deductions]
    for recovery in recoveries:
        deduction_rows.append({
            "name": f"Advance Recovery ({recovery.advance.advance_no})",
            "amount": Decimal(str(recovery.amount or 0)),
        })

    total_earnings = sum((e["amount"] for e in earnings), Decimal("0"))
    total_deductions = sum((d["amount"] for d in deduction_rows), Decimal("0"))

    return render(request, "payslip.html", {
        "payroll": payroll,
        "employee": employee,
        "company": company_for_warehouse(employee.warehouse),
        "period": date(payroll.year, payroll.month, 1),
        "payable_days": payable_days,
        "earnings": earnings,
        "deductions": deduction_rows,
        "total_earnings": total_earnings,
        "total_deductions": total_deductions,
        "net_pay": payroll.net_salary,
    })


# ---------------------------------------------------------------------------
# Salary Component master (HR > Payroll)
# ---------------------------------------------------------------------------

@method_decorator(login_required(login_url="login"), name="dispatch")
class SalaryComponentTemplateView(View):
    """Renders the salary component master page."""

    def get(self, request):
        return render(request, "salary_component.html")


@method_decorator(login_required(login_url="login"), name="dispatch")
class SalaryComponentAPI(View):
    """CRUD for the Salary Component master (Basic, HRA, allowances)."""

    def handle_exception(self, e):
        logger.error(f"Error in {self.__class__.__name__}: {str(e)}", exc_info=True)
        if isinstance(e, ValidationError):
            if hasattr(e, "message_dict"):
                message = "; ".join(
                    f"{field}: {' '.join(msgs)}" for field, msgs in e.message_dict.items()
                )
            else:
                message = "; ".join(e.messages)
            return JsonResponse({"error": message}, status=400)
        return JsonResponse({"error": "Internal server error"}, status=500)

    def _to_dict(self, component):
        return {
            "id": component.id,
            "code": component.code,
            "name": component.name,
            "component_type": component.component_type,
            "calculation": component.calculation,
            "is_active": component.is_active,
            "structure_count": component.structures.count(),
        }

    def get(self, request, id=None):
        try:
            if id:
                return JsonResponse(self._to_dict(SalaryComponent.objects.get(id=id)))
            rows = SalaryComponent.objects.all().order_by("name")
            return JsonResponse([self._to_dict(c) for c in rows], safe=False)
        except Exception as e:
            return self.handle_exception(e)

    def post(self, request, id=None):
        try:
            data = request.POST
            with transaction.atomic():
                component = SalaryComponent.objects.get(id=id) if id else SalaryComponent()
                component.name = data.get("name", "").strip()
                component.component_type = data.get("component_type") or "Earning"
                component.calculation = data.get("calculation") or "Fixed"
                # An unticked checkbox posts nothing at all, so absence is
                # what "no" looks like here rather than a missing value.
                component.is_active = data.get("is_active") in ("true", "True", "on", "1")
                component.full_clean()
                component.save()
            return JsonResponse(
                {"message": "Salary component updated" if id else "Salary component created",
                 "id": component.id},
                status=200 if id else 201,
            )
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id):
        try:
            component = SalaryComponent.objects.get(id=id)
            try:
                component.delete()
            except ProtectedError:
                used = component.structures.count()
                return JsonResponse(
                    {"error": f"This component is used by {used} salary "
                              f"structure row(s) and cannot be deleted; "
                              f"deactivate it instead."}, status=400)
            return JsonResponse({"message": "Salary component deleted"})
        except SalaryComponent.DoesNotExist:
            return JsonResponse({"error": "Salary component not found"}, status=404)
        except Exception as e:
            return self.handle_exception(e)


# ---------------------------------------------------------------------------
# Designation (HR > Employee Management)
# ---------------------------------------------------------------------------

@method_decorator(login_required(login_url="login"), name="dispatch")
class DesignationTemplateView(View):
    """Renders the designation master page."""

    def get(self, request):
        return render(request, "designation.html")


@method_decorator(login_required(login_url="login"), name="dispatch")
class DesignationAPI(View):
    """API endpoints for Designation operations."""

    def handle_exception(self, e):
        logger.error(f"Error in {self.__class__.__name__}: {str(e)}", exc_info=True)
        if isinstance(e, ValidationError):
            if hasattr(e, "message_dict"):
                message = "; ".join(
                    f"{field}: {' '.join(msgs)}" for field, msgs in e.message_dict.items()
                )
            else:
                message = "; ".join(e.messages)
            return JsonResponse({"error": message}, status=400)
        return JsonResponse({"error": "Internal server error"}, status=500)

    def _to_dict(self, designation):
        return {
            "id": designation.id,
            "code": designation.code,
            "title": designation.title,
            "description": designation.description,
            "base_salary": str(designation.base_salary) if designation.base_salary is not None else "",
            "employee_count": designation.employees.count(),
        }

    def get(self, request, id=None):
        try:
            if id:
                return JsonResponse(self._to_dict(Designation.objects.get(id=id)))
            designations = Designation.objects.all().order_by("title")
            return JsonResponse([self._to_dict(d) for d in designations], safe=False)
        except Exception as e:
            return self.handle_exception(e)

    def post(self, request, id=None):
        try:
            data = request.POST
            with transaction.atomic():
                designation = Designation.objects.get(id=id) if id else Designation()
                designation.title = data.get("title", "").strip() or None
                designation.description = data.get("description", "").strip() or None
                designation.base_salary = data.get("base_salary") or None
                designation.full_clean()
                designation.save()
            return JsonResponse(
                {"message": "Designation updated" if id else "Designation created", "id": designation.id},
                status=200 if id else 201,
            )
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id):
        try:
            designation = Designation.objects.get(id=id)
            employee_count = designation.employees.count()
            if employee_count:
                return JsonResponse(
                    {"error": f"Cannot delete: {employee_count} employee(s) have this designation."},
                    status=400,
                )
            designation.delete()
            return JsonResponse({"message": "Designation deleted"})
        except Exception as e:
            return self.handle_exception(e)


# ---------------------------------------------------------------------------
# Leave Type (HR > Attendance)
# ---------------------------------------------------------------------------

@method_decorator(login_required(login_url="login"), name="dispatch")
class LeaveTypeTemplateView(View):
    """Renders the leave type master page."""

    def get(self, request):
        return render(request, "leave_type.html")


@method_decorator(login_required(login_url="login"), name="dispatch")
class LeaveTypeAPI(View):
    """CRUD for the Leave Type master (Casual / Sick / Earned / Without Pay)."""

    def handle_exception(self, e):
        logger.error(f"Error in {self.__class__.__name__}: {str(e)}", exc_info=True)
        if isinstance(e, ValidationError):
            if hasattr(e, "message_dict"):
                message = "; ".join(
                    f"{field}: {' '.join(msgs)}" for field, msgs in e.message_dict.items()
                )
            else:
                message = "; ".join(e.messages)
            return JsonResponse({"error": message}, status=400)
        return JsonResponse({"error": "Internal server error"}, status=500)

    def _to_dict(self, leave_type):
        return {
            "id": leave_type.id,
            "code": leave_type.code,
            "name": leave_type.name,
            "is_paid": leave_type.is_paid,
            "annual_entitlement": str(leave_type.annual_entitlement),
            "is_active": leave_type.is_active,
            "request_count": leave_type.leave_requests.count(),
        }

    def get(self, request, id=None):
        try:
            if id:
                return JsonResponse(self._to_dict(LeaveType.objects.get(id=id)))
            types = LeaveType.objects.all().order_by("name")
            return JsonResponse([self._to_dict(t) for t in types], safe=False)
        except Exception as e:
            return self.handle_exception(e)

    def post(self, request, id=None):
        try:
            data = request.POST
            with transaction.atomic():
                leave_type = LeaveType.objects.get(id=id) if id else LeaveType()
                leave_type.name = data.get("name", "").strip()
                # An unticked checkbox posts nothing at all, so absence is
                # what "no" looks like here rather than a missing value.
                leave_type.is_paid = data.get("is_paid") in ("true", "True", "on", "1")
                leave_type.is_active = data.get("is_active") in ("true", "True", "on", "1")
                leave_type.annual_entitlement = data.get("annual_entitlement") or 0
                leave_type.full_clean()
                leave_type.save()
            return JsonResponse(
                {"message": "Leave type updated" if id else "Leave type created",
                 "id": leave_type.id},
                status=200 if id else 201,
            )
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id):
        try:
            leave_type = LeaveType.objects.get(id=id)
            try:
                leave_type.delete()
            except ProtectedError as e:
                # leave_category is PROTECT: a type any request points at
                # cannot go, or those requests would lose the one field that
                # says whether payroll should have paid for them.
                count = len(e.protected_objects)
                return JsonResponse(
                    {"error": f"This leave type is used by {count} leave "
                              f"request(s) and cannot be deleted; deactivate "
                              f"it instead."},
                    status=400,
                )
            return JsonResponse({"message": "Leave type deleted"})
        except Exception as e:
            return self.handle_exception(e)


@method_decorator(login_required(login_url="login"), name="dispatch")
class EmployeeGroupTemplateView(View):
    """Renders the employee group master page (HR > Employee Management)."""

    def get(self, request):
        from inventory.models import Warehouse
        employees = list(Employee.objects.filter(relieve=False)
                         .order_by("full_name")
                         .values("id", "employee_id", "full_name", "warehouse_id"))
        return render(request, "employee_group.html", {
            "employees": employees,
            "branches": Warehouse.objects.order_by("name"),
        })


@method_decorator(login_required(login_url="login"), name="dispatch")
class EmployeeGroupAPI(View):
    """CRUD for Employee Group (the `Group` an employee belongs to)."""

    def handle_exception(self, e):
        logger.error(f"Error in {self.__class__.__name__}: {str(e)}", exc_info=True)
        if isinstance(e, ValidationError):
            if hasattr(e, "message_dict"):
                message = "; ".join(
                    f"{field}: {' '.join(msgs)}" for field, msgs in e.message_dict.items()
                )
            else:
                message = "; ".join(e.messages)
            return JsonResponse({"error": message}, status=400)
        return JsonResponse({"error": "Internal server error"}, status=500)

    def _to_dict(self, group):
        return {
            "id": group.id,
            "name": group.name,
            "warehouse_id": group.warehouse_id,
            "warehouse_name": group.warehouse.name if group.warehouse_id else "",
            "employee_count": group.employees.count(),
        }

    def get(self, request, id=None):
        try:
            if id:
                group = Group.objects.get(id=id)
                data = self._to_dict(group)
                data["employee_ids"] = list(group.employees.values_list("id", flat=True))
                return JsonResponse(data)
            groups = Group.objects.all().order_by("name")
            return JsonResponse([self._to_dict(g) for g in groups], safe=False)
        except Exception as e:
            return self.handle_exception(e)

    def post(self, request, id=None):
        try:
            data = request.POST
            warehouse_id = (data.get("warehouse") or "").strip()
            with transaction.atomic():
                group = Group.objects.get(id=id) if id else Group()
                group.name = (data.get("name") or "").strip()
                group.warehouse_id = int(warehouse_id) if warehouse_id.isdigit() else None
                group.full_clean()
                group.save()
                # Assign selected employees to this group; an employee has a
                # single group, so selecting them here moves them into it and
                # clearing the selection removes them from this group. A group
                # holds one branch's employees, so only employees of the group's
                # branch are eligible.
                selected = [int(x) for x in data.getlist("employees") if str(x).isdigit()]
                eligible = Employee.objects.filter(id__in=selected)
                if group.warehouse_id:
                    eligible = eligible.filter(warehouse_id=group.warehouse_id)
                eligible_ids = list(eligible.values_list("id", flat=True))
                Employee.objects.filter(id__in=eligible_ids).update(group=group)
                Employee.objects.filter(group=group).exclude(id__in=eligible_ids).update(group=None)
            return JsonResponse(
                {"message": "Employee group updated" if id else "Employee group created", "id": group.id},
                status=200 if id else 201,
            )
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id):
        try:
            group = Group.objects.get(id=id)
            employee_count = group.employees.count()
            if employee_count:
                return JsonResponse(
                    {"error": f"Cannot delete: {employee_count} employee(s) belong to this group."},
                    status=400,
                )
            group.delete()
            return JsonResponse({"message": "Employee group deleted"})
        except Exception as e:
            return self.handle_exception(e)


# ---------------------------------------------------------------------------
# Daily Attendance + Mark Attendance (HR > Attendance)
# ---------------------------------------------------------------------------

def _working_minutes(check_in, check_out):
    """Minutes between two datetime.time values (0 if either missing)."""
    if not check_in or not check_out:
        return 0
    a = check_in.hour * 60 + check_in.minute
    b = check_out.hour * 60 + check_out.minute
    if b < a:                       # crossed midnight
        b += 24 * 60
    return b - a


def _hhmm(minutes):
    minutes = int(minutes or 0)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _attendance_rows(params):
    """Active employees (optionally filtered) joined with their Attendance for
    the requested date. Returns (rows, filters, option-lists).

    ``params`` is the query string: the web pages and the phone report share this."""
    department_id = (params.get("department") or "").strip()
    branch_id = (params.get("branch") or "").strip()
    shift_id = (params.get("shift") or "").strip()
    date_str = (params.get("date") or "").strip()
    on_date = parse_date(date_str) if date_str else timezone.localdate()

    employees = (Employee.objects.filter(relieve=False)
                 .select_related("designation", "department", "shift", "warehouse")
                 .order_by("employee_id"))
    if department_id.isdigit():
        employees = employees.filter(department_id=department_id)
    if branch_id.isdigit():
        employees = employees.filter(warehouse_id=branch_id)
    if shift_id.isdigit():
        employees = employees.filter(shift_id=shift_id)

    att_map = {a.employee_id: a for a in Attendance.objects.filter(
        employee__in=employees, date=on_date).select_related("shift")}

    rows = []
    for e in employees:
        a = att_map.get(e.id)
        shift = (a.shift if a and a.shift_id else None) or e.shift
        rows.append({
            "employee": e,
            "emp_code": f"HTF{e.employee_id}",
            "designation": e.designation.title if e.designation_id else "",
            "department": e.department.name if e.department_id else "",
            "shift": shift,
            "attendance": a,
            "status": a.status if a else None,
            "check_in": a.check_in_time if a else None,
            "check_out": a.check_out_time if a else None,
            "working_hours": _hhmm(a.working_minutes) if a else "",
            "source": a.attendance_source if a else "",
            "remarks": a.remarks if a else "",
        })

    filters = {
        "department": department_id, "branch": branch_id,
        "shift": shift_id, "date": on_date.isoformat(),
    }
    options = {
        "departments": Department.objects.filter(is_active=True).order_by("name"),
        "branches": Warehouse.objects.order_by("name"),
        "shifts": Shift.objects.filter(is_active=True).order_by("name"),
    }
    return rows, filters, options, on_date


def _attendance_kpis(rows):
    total = len(rows)
    present = sum(1 for r in rows if r["status"] == "Present")
    absent = sum(1 for r in rows if r["status"] == "Absent")
    on_leave = sum(1 for r in rows if r["status"] == "On Leave")
    half = sum(1 for r in rows if r["status"] == "Half Day")
    ot = sum(1 for r in rows if r["attendance"] and (r["attendance"].ot_minutes or 0) > 0)
    # Anyone not explicitly marked counts as unmarked (shown blank); Absent KPI
    # counts only those marked Absent.

    def pct(n):
        return round(n * 100.0 / total, 2) if total else 0.0

    return {
        "total": total,
        "present": present, "present_pct": pct(present),
        "absent": absent, "absent_pct": pct(absent),
        "on_leave": on_leave, "on_leave_pct": pct(on_leave),
        "half_day": half, "half_day_pct": pct(half),
        "ot": ot, "ot_pct": pct(ot),
    }


def _is_half_day(r, employee):
    """Checked in and out, but for less than half the shift — or less than
    4 hours when the employee has no shift assigned to measure against."""
    if not (r.check_in_at and r.check_out_at):
        return False
    worked_minutes = r.worked().total_seconds() / 60
    shift = getattr(employee, "shift", None)
    if shift and shift.start_time and shift.end_time:
        shift_minutes = ((shift.end_time.hour * 60 + shift.end_time.minute)
                          - (shift.start_time.hour * 60 + shift.start_time.minute))
        if shift_minutes <= 0:
            shift_minutes += 24 * 60
        threshold = shift_minutes / 2
    else:
        threshold = 4 * 60
    return worked_minutes < threshold


def _pending_reason(r):
    """Why a record is sitting in Pending Approval, for the employee to see
    rather than guess at a bare badge."""
    if r.status != "pending":
        return ""
    if r.rejection_reason:
        return r.rejection_reason
    reasons = []
    if r.check_in_inside_fence is False:
        reasons.append("check-in was outside the office area")
    if r.check_out_inside_fence is False:
        reasons.append("check-out was outside the office area")
    if r.is_late:
        reasons.append("late check-in")
    if r.is_early_exit:
        reasons.append("early check-out")
    return "; ".join(reasons).capitalize() if reasons else "Awaiting review"


def _self_attendance_row(r, today, employee=None):
    """One log-table row's display fields, derived rather than stored — the
    same reasoning as UserAttendance.status: a stored label would drift from
    the times/flags it is supposed to summarize."""
    if r.check_in_at:
        minutes = int(r.worked(timezone.now()).total_seconds() // 60)
        hours_display = f"{minutes // 60:02d}h {minutes % 60:02d}m"
    else:
        hours_display = "-"

    if not r.check_in_at:
        status, status_css = "Absent", "sa-status-out"
    elif not r.check_out_at:
        status, status_css = "On Duty", "sa-status-in"
    elif employee is not None and _is_half_day(r, employee):
        status, status_css = "Half Day", "sa-status-halfday"
    elif r.is_late:
        status, status_css = "Late In", "sa-status-late"
    else:
        status, status_css = "Present", "sa-status-in"

    return {
        "date_display": "Today" if r.date == today else r.date.strftime("%b %d, %Y"),
        "check_in_display": timezone.localtime(r.check_in_at).strftime("%I:%M %p") if r.check_in_at else "-",
        "check_out_display": ("In Progress" if r.check_in_at and not r.check_out_at
                              else timezone.localtime(r.check_out_at).strftime("%I:%M %p") if r.check_out_at else "-"),
        "hours_display": hours_display,
        "status": status, "status_css": status_css,
        "late": bool(r.is_late),
        "approval_pending": r.status == "pending",
        "pending_reason": _pending_reason(r),
    }


def running_attendance(employee):
    """The punch in a Punch Out would close: today's, or an earlier one less than
    16 hours old, so a night shift ends the next morning."""
    from tracking.models import EmployeeGpsAttendance
    from tracking.services.app_tracking import open_shift

    todays = EmployeeGpsAttendance.objects.filter(
        employee=employee, date=timezone.localdate(),
        check_in_at__isnull=False, check_out_at__isnull=True).first()
    return todays or open_shift(employee)


def forgotten_attendance(employee, running):
    """The latest earlier day never punched out and too old to be a night shift."""
    from tracking.models import EmployeeGpsAttendance

    return (EmployeeGpsAttendance.objects
            .filter(employee=employee, check_in_at__isnull=False, check_out_at__isnull=True)
            .exclude(date=timezone.localdate())
            .exclude(pk=running.pk if running else None)
            .order_by("-date")
            .first())


def blocking_forgotten_attendance(employee, running):
    """The forgotten day that stops a Punch In, only while Tracking Settings
    says a missed Punch Out blocks the next Punch In."""
    from tracking.models import TrackingSettings

    if not TrackingSettings.get_solo().block_punch_in_after_missed_out:
        return None
    return forgotten_attendance(employee, running)


def self_attendance_data(employee):
    """Today, this month and the last seven days for one employee. Shared by
    the web page and the phone."""
    from tracking.models import EmployeeGpsAttendance

    today = timezone.localdate()
    month_start = today.replace(day=1)
    week_start = today - timedelta(days=6)
    # A night shift still running is shown as the current one until punched out.
    running = running_attendance(employee)
    todays_record = running or EmployeeGpsAttendance.objects.filter(
        employee=employee, date=today).first()
    # Surfaced so Check In can be disabled with a reason rather than just
    # bouncing the request — see the matching refusal in _self_attendance_punch.
    open_prior_day = blocking_forgotten_attendance(employee, running)
    month_records = list(EmployeeGpsAttendance.objects.filter(
        employee=employee, date__gte=month_start, date__lte=today).prefetch_related("breaks"))
    week_records = (EmployeeGpsAttendance.objects.filter(
        employee=employee, date__gte=week_start, date__lte=today)
        .prefetch_related("breaks").order_by("-date"))

    # Working days so far this month, weekends aside — the denominator the
    # attendance-rate bar is read against. A calendar day with no record at
    # all (not even a pending one) only counts against the rate once it is
    # in the past; today not yet checked in isn't "missed" until it ends.
    working_days_so_far = sum(1 for d in range(1, today.day + 1)
                              if (month_start.replace(day=d)).weekday() < 6)
    half_day_days = sum(1 for r in month_records if _is_half_day(r, employee))
    present_days = sum(1 for r in month_records
                       if r.check_in_at and not r.is_late and not _is_half_day(r, employee))
    late_days = sum(1 for r in month_records if r.check_in_at and r.is_late)
    checked_in_days = {r.date for r in month_records if r.check_in_at}
    absent_days = sum(1 for d in range(1, today.day) if (month_start.replace(day=d)).weekday() < 6
                      and month_start.replace(day=d) not in checked_in_days)
    attendance_rate = round((present_days + late_days) * 100.0 / working_days_so_far, 1) \
        if working_days_so_far else 0

    todays_status = _self_attendance_row(todays_record, today, employee) if todays_record else None
    return {
        "today": today,
        "todays_record": todays_record,
        "todays_status": todays_status,
        "todays_pending_reason": _pending_reason(todays_record) if todays_record else "",
        "open_prior_day": open_prior_day,
        "present_days": present_days + late_days,
        "late_days": late_days,
        "half_day_days": half_day_days,
        "absent_days": absent_days,
        "working_days_so_far": working_days_so_far,
        "attendance_rate": attendance_rate,
        "week_log": [_self_attendance_row(r, today, employee) for r in week_records],
    }


@login_required
def self_attendance(request):
    """HR > Attendance > My Attendance — the logged-in user's own Check In /
    Check Out, GPS-verified the same way a provider push is (geofence,
    late/early, auto-approve) via tracking.services.attendance_service —
    this just supplies the GPS event directly from the browser instead of
    a vendor webhook, so there is one attendance pipeline, not two."""
    employee = getattr(request.user, "employee", None)
    if employee is None:
        return render(request, "self_attendance.html", {"no_employee": True})

    data = self_attendance_data(employee)
    hour = timezone.localtime().hour
    greeting_part = "Morning" if hour < 12 else "Afternoon" if hour < 17 else "Evening"

    from account.models import CompanyProfile
    from tracking.models import EmployeeGpsAttendance, TrackingSettings
    from tracking.services import app_tracking, punch_gate

    return render(request, "self_attendance.html", {
        **data,
        "employee": employee,
        "worked_ms": (int(data["todays_record"].worked(timezone.now()).total_seconds() * 1000)
                      if data["todays_record"] else 0),
        "total_days_so_far": data["today"].day,
        "greeting_part": greeting_part,
        "company_name": CompanyProfile.get_solo().name,
        "attendance_type_choices": EmployeeGpsAttendance.ATTENDANCE_TYPE_CHOICES,
        "selfie_mode": TrackingSettings.get_solo().selfie_mode,
        "route_from_app": app_tracking.must_punch_in_on_phone(employee),
        "route_out_from_app": app_tracking.must_punch_out_on_phone(employee),
        "punch_gate": punch_gate.must_punch_in(request.user),
        "auto_punch_out": auto_punch_out_notice(employee),
    })


@login_required
def team_attendance(request):
    """HR > Attendance > Team Attendance — today's status for everyone
    sharing the viewer's branch_name. Employee has no manager/reports-to
    link (report_to is free text), so branch is the only reliable grouping
    available without a schema change; access itself is still gated by the
    team_attendance tab permission, same as any other tab."""
    data = team_attendance_data(request.user)
    return render(request, "team_attendance.html", data or {"no_branch": True})


def team_attendance_data(user):
    """Today's status for the viewer's branch, or None when their login has no
    employee or branch. Shared with the phone report."""
    from tracking.models import EmployeeGpsAttendance

    employee = getattr(user, "employee", None)
    if employee is None or not employee.branch_name:
        return None

    today = timezone.localdate()
    teammates = list(Employee.objects.filter(
        branch_name=employee.branch_name, relieve=False
    ).select_related("designation", "shift").order_by("full_name"))
    records = {
        r.employee_id: r for r in EmployeeGpsAttendance.objects.filter(
            employee__in=teammates, date=today)
    }

    rows = []
    for emp in teammates:
        r = records.get(emp.pk)
        row = _self_attendance_row(r, today, emp) if r else {
            "check_in_display": "-", "check_out_display": "-", "hours_display": "-",
            "status": "Absent", "status_css": "sa-status-out",
            "approval_pending": False, "pending_reason": "",
        }
        rows.append({
            "employee": emp,
            "is_me": emp.pk == employee.pk,
            "record_id": r.pk if r else None,
            **row,
        })

    return {
        "branch_name": employee.branch_name,
        "today": today,
        "rows": rows,
    }


@login_required
def team_attendance_delete(request, pk):
    """Remove one tracking.EmployeeGpsAttendance row — the GPS source record,
    not the mirrored hr.Attendance row (if any already exists, it is
    untouched; see daily_attendance_delete for that side)."""
    from tracking.models import EmployeeGpsAttendance

    if request.method != "POST":
        return JsonResponse({"error": "POST required."}, status=405)
    record = get_object_or_404(EmployeeGpsAttendance, pk=pk)
    record.delete()
    return JsonResponse({"success": True, "message": "Attendance record deleted."})


@login_required
def self_attendance_timesheet_csv(request):
    """Download the same week's log as a CSV — the sheet behind the Download
    Timesheet link, not a separate report."""
    import csv

    from django.http import HttpResponse

    from tracking.models import EmployeeGpsAttendance

    employee = getattr(request.user, "employee", None)
    if employee is None:
        return JsonResponse({"error": "No linked Employee record."}, status=400)

    today = timezone.localdate()
    week_start = today - timedelta(days=6)
    rows = (EmployeeGpsAttendance.objects.filter(
        employee=employee, date__gte=week_start, date__lte=today)
        .order_by("-date"))

    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="timesheet_{today.isoformat()}.csv"'
    writer = csv.writer(response)
    writer.writerow(["Date", "In Time", "Out Time", "Total Hours", "Status"])
    for r in rows:
        row = _self_attendance_row(r, today, employee)
        writer.writerow([r.date.isoformat(), row["check_in_display"], row["check_out_display"],
                         row["hours_display"], row["status"]])
    return response


def _save_punch_photo(employee, event_type, photo_file):
    """Selfie captured at check-in/out, stored the same way employee_images/
    and trip photos are -- through default storage, so dev and the DO Spaces
    backend both just work. Returns an absolute URL for AttendanceEvent."""
    from django.core.files.storage import default_storage

    ext = (photo_file.name.rsplit(".", 1)[-1] if "." in photo_file.name else "jpg").lower()
    path = default_storage.save(
        f"self_attendance_photos/{employee.pk}/{event_type}_{timezone.now():%Y%m%d%H%M%S}.{ext}",
        photo_file,
    )
    return default_storage.url(path)


def auto_punch_out_notice(employee):
    """What the Punch In screen shows when the day is about to be closed by itself.
    Empty unless Auto Punch Out is on and the person has been told."""
    from tracking.models import TrackingSettings
    from tracking.services import auto_punch_out

    rules = TrackingSettings.get_solo()
    running = running_attendance(employee)
    if not rules.auto_punch_out_enabled or running is None:
        return {}
    at = auto_punch_out.closes_at(running, rules)
    if at is None:
        return {}
    local = timezone.localtime(at)
    return {"closes_at": at.isoformat(), "closes_display": local.strftime("%I:%M %p")}


def _still_working(request):
    """The person says they are on duty: the automatic Punch Out starts counting again."""
    from tracking.models import TrackingSettings
    from tracking.services import auto_punch_out

    if request.method != "POST":
        return JsonResponse({"error": "POST required."}, status=405)
    employee = getattr(request.user, "employee", None)
    if employee is None:
        return JsonResponse({"error": "Your account has no linked Employee record."}, status=400)
    running = running_attendance(employee)
    if running is None:
        return JsonResponse({"error": "You are not punched in."}, status=400)
    auto_punch_out.still_working(running)
    rules = TrackingSettings.get_solo()
    at = auto_punch_out.due_at(running, rules)
    return JsonResponse({"message": "Noted. Your day stays open.",
                         "next_check": timezone.localtime(at).strftime("%I:%M %p")})


@login_required
def self_attendance_still_working(request):
    return _still_working(request)


def _self_attendance_punch(request, event_type):
    from decimal import Decimal, InvalidOperation

    from tracking.dtos import AttendanceEvent
    from tracking.services.attendance_service import AttendanceIntegrationService

    if request.method != "POST":
        return JsonResponse({"error": "POST required."}, status=405)

    employee = getattr(request.user, "employee", None)
    if employee is None:
        return JsonResponse({"error": "Your account has no linked Employee record."}, status=400)

    latitude, longitude = request.POST.get("latitude"), request.POST.get("longitude")
    if not latitude or not longitude:
        return JsonResponse({"error": "Location is required."}, status=400)
    try:
        latitude, longitude = Decimal(latitude), Decimal(longitude)
    except InvalidOperation:
        return JsonResponse({"error": "Invalid location."}, status=400)

    today = timezone.localdate()
    from tracking.models import EmployeeGpsAttendance
    existing = EmployeeGpsAttendance.objects.filter(employee=employee, date=today).first()
    running = running_attendance(employee)

    # A punch out saved on a phone without signal carries the time it was made.
    made_at = None
    if event_type == "check_out" and request.POST.get("occurred_at"):
        from tracking.services import app_tracking

        try:
            made_at = parse_datetime(request.POST["occurred_at"])
        except ValueError:
            made_at = None
        now = timezone.now()
        if made_at is None or timezone.is_naive(made_at):
            return JsonResponse({"error": "Invalid punch time."}, status=400)
        if made_at > now + app_tracking.CLOCK_SKEW:
            return JsonResponse({"error": "The phone's clock is ahead. Set it to automatic "
                                          "time and contact HR."}, status=400)
        if now - made_at > app_tracking.LATE_LIMIT:
            return JsonResponse({"error": "That punch out is more than 7 days old. "
                                          "Contact HR."}, status=400)
        made_at = min(made_at, now)
        running = app_tracking.offline_checkout_shift(employee, made_at)
        earlier = app_tracking.earlier_checkout(employee, made_at) if running is None else None
        if earlier:
            local = timezone.localtime(made_at)
            response = JsonResponse({"message": "Checked out.", "time": local.strftime("%I:%M %p"),
                                     "date": local.strftime("%d %b %Y")})
            response.punch_out = earlier
            return response

    if event_type == "check_in":
        if running:
            return JsonResponse({"error": "Already checked in today." if running.date == today
                                 else f"Punch Out of your {running.date:%b %d} shift first."}, status=400)
        # A day with no checkout is left exactly as it happened, never carried
        # forward or auto-closed; HR sets the missing Punch Out. Whether it also
        # stops the next Punch In is a Tracking Setting: when on, a second open
        # day is refused rather than piled on top of the first.
        open_prior = blocking_forgotten_attendance(employee, None)
        if open_prior:
            return JsonResponse({
                "error": f"You never checked out on {open_prior.date.strftime('%b %d')}. "
                         f"Contact HR to fix that day before checking in again.",
            }, status=400)
    if event_type == "check_out" and not running:
        if existing and existing.check_out_at:
            return JsonResponse({"error": "Already checked out today."}, status=400)
        return JsonResponse({"error": "Check in first."}, status=400)

    from tracking.models import TrackingSettings
    from tracking.services import punch_places

    # Before the photo is saved: a refused punch keeps nothing. A Punch Out made
    # without signal is over and done, so it is only ever marked.
    outside = punch_places.check(employee, event_type, latitude, longitude)
    if outside and outside.refuse and not made_at:
        response = JsonResponse({"error": outside.refusal}, status=400)
        # The phone must not send this one again: later tries count as offline.
        response.place_refused = True
        return response

    selfie_mode = TrackingSettings.get_solo().selfie_mode
    # Off: a photo sent anyway (an older app, a page left open) is not kept.
    photo_file = (None if selfie_mode == TrackingSettings.SELFIE_OFF
                  else request.FILES.get("photo"))
    if selfie_mode == TrackingSettings.SELFIE_MANDATORY and not photo_file:
        return JsonResponse({"error": "A selfie is required to check in/out."}, status=400)

    photo_url = ""
    if photo_file:
        photo_url = request.build_absolute_uri(_save_punch_photo(employee, event_type, photo_file))

    attendance_type = (request.POST.get("attendance_type") or "regular").strip()
    valid_types = {choice[0] for choice in EmployeeGpsAttendance.ATTENDANCE_TYPE_CHOICES}
    if attendance_type not in valid_types:
        attendance_type = "regular"
    remarks = (request.POST.get("remarks") or "").strip()[:255]
    if made_at:
        # HR can see it was not stamped by the server.
        note = f"Punched out offline, received {timezone.localtime():%d %b %H:%M}"
        remarks = f"{remarks[:190]} | {note}" if remarks else note

    event = AttendanceEvent(
        external_employee_id=str(employee.pk), event=event_type,
        occurred_at=made_at or timezone.now(), latitude=latitude, longitude=longitude,
        photo_url=photo_url, attendance_type=attendance_type, remarks=remarks,
    )
    record = AttendanceIntegrationService().apply_event(
        employee, None, event, own_punch=True,
        day=running.date if event_type == "check_out" else None)
    if outside:
        punch_places.mark(record, outside, event.occurred_at)
    when_local = timezone.localtime(event.occurred_at)
    late = (event_type == "check_in" and EmployeeGpsAttendance.objects
            .filter(employee=employee, date=timezone.localdate(), is_late=True).exists())
    response = JsonResponse({
        "message": "Checked in." if event_type == "check_in" else "Checked out.",
        "time": when_local.strftime("%I:%M %p"),
        "date": when_local.strftime("%d %b %Y"),
        "late": late,
    })
    # Which record holds the punch out, for the phone's API to name in its reply.
    if event_type == "check_out" and record.check_out_at:
        response.punch_out = (record, record.check_out_at)
    return response


def _website_punch(request, event_type):
    """The website's own Punch In / Out (the phone's API calls the shared
    function directly). A person who punches in and out on the phone app (see
    app_tracking.must_punch_in_on_phone) is turned away here."""
    employee = getattr(request.user, "employee", None)
    if employee is not None:
        from tracking.services import app_tracking

        # Both ways: a day with no route recorded, or a Punch Out the phone never
        # saw, is what keeping the person on the phone is meant to avoid.
        if event_type == "check_in" and app_tracking.must_punch_in_on_phone(employee):
            return JsonResponse({"error": "Punch in from the BIMS phone app."}, status=400)
        if event_type == "check_out" and app_tracking.must_punch_out_on_phone(employee):
            return JsonResponse({"error": "Punch out from the BIMS phone app."}, status=400)
    return _self_attendance_punch(request, event_type)


@login_required
def self_attendance_check_in(request):
    return _website_punch(request, "check_in")


@login_required
def self_attendance_check_out(request):
    return _website_punch(request, "check_out")


@login_required
def self_attendance_location_blocked(request):
    """The browser refuses location. Says whether to show the box; at a refused
    Punch In (``punch``) also tells the person's phone to punch in from the app."""
    if request.method != "POST":
        return JsonResponse({"error": "POST required."}, status=405)

    from tracking.services import location_notice
    from user.views import IMPERSONATE_SESSION_KEY

    # An administrator viewing as someone must not reach that person's phone.
    if request.session.get(IMPERSONATE_SESSION_KEY) or not location_notice.applies_to(request.user):
        return JsonResponse({"popup": False, "notified": False})
    if request.POST.get("punch"):
        return JsonResponse({"popup": True, "notified": location_notice.tell_phone(request.user)})
    # Only opening a page: the box once per sign-in (signing out empties the session), and no notification.
    popup = not request.session.get("location_box_shown")
    request.session["location_box_shown"] = True
    return JsonResponse({"popup": popup, "notified": False})


@login_required
def daily_attendance(request):
    """HR > Attendance > Daily Attendance — dashboard for a date."""
    rows, filters, options, on_date = _attendance_rows(request.GET)
    return render(request, "daily_attendance.html", {
        "rows": rows, "filters": filters, "kpi": _attendance_kpis(rows),
        "on_date": on_date, **options,
    })


@login_required
def daily_attendance_delete(request, pk):
    """Remove one hr.Attendance row — the final record payroll/reports read.
    Does not touch the GPS source row (tracking.EmployeeGpsAttendance), which
    is its own, separately deletable record; the two tables are a one-way
    mirror, never kept in sync on delete."""
    if request.method != "POST":
        return JsonResponse({"error": "POST required."}, status=405)
    attendance = get_object_or_404(Attendance, pk=pk)
    attendance.delete()
    return JsonResponse({"success": True, "message": "Attendance record deleted."})


@login_required
def mark_attendance(request):
    """HR > Attendance > Mark Attendance — editable grid."""
    rows, filters, options, on_date = _attendance_rows(request.GET)
    return render(request, "mark_attendance.html", {
        "rows": rows, "filters": filters, "kpi": _attendance_kpis(rows),
        "on_date": on_date, **options,
    })


@transaction.atomic
def save_attendance_rows(on_date, rows):
    """Upsert the marked rows for one date; returns how many were written.

    The web grid and the phone's Mark Attendance both save through here."""
    saved = 0
    for row in rows:
        emp_id = row.get("employee_id")
        status = row.get("status") or ""
        if not emp_id or not status:
            continue
        try:
            check_in = datetime.strptime(row["check_in"], "%H:%M").time() if row.get("check_in") else None
        except (ValueError, TypeError):
            check_in = None
        try:
            check_out = datetime.strptime(row["check_out"], "%H:%M").time() if row.get("check_out") else None
        except (ValueError, TypeError):
            check_out = None
        # No times for non-working statuses.
        if status in ("Absent", "On Leave"):
            check_in = check_out = None
        Attendance.objects.update_or_create(
            employee_id=emp_id, date=on_date,
            defaults={
                "status": status,
                "check_in_time": check_in,
                "check_out_time": check_out,
                "working_minutes": _working_minutes(check_in, check_out),
                "shift_id": row.get("shift_id") or None,
                "attendance_source": row.get("source") or "Manual",
                "remarks": row.get("remarks") or "",
            },
        )
        saved += 1
    return saved


@login_required
@transaction.atomic
def save_attendance(request):
    """Upsert one Attendance row per employee for a date (from the grid)."""
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    on_date = parse_date(data.get("date") or "") or timezone.localdate()
    saved = save_attendance_rows(on_date, data.get("rows", []))
    return JsonResponse({"message": f"Attendance saved for {saved} employee(s).", "saved": saved})


# --- Supervisor Daily Trip report -------------------------------------------

@login_required(login_url="login")
def supervisor_trip_report(request):
    """HR > Employee Trip And Route > Supervisor Daily Trip.

    The trip itself is recorded on the phone — the photographs, the GPS
    stamps and the odometer shots all have to be taken on the road — so this
    end is a report over what came back, not a second place to enter one.

    It answers the question the travel allowance is settled on: who went out,
    how far they went, which farms they actually reached, and whether the
    evidence for it is there. A trip with no odometer shot is a claim, not a
    record, so the report says so on the row rather than leaving someone to
    open each one to find out.
    """
    from django.db.models import Count, Sum
    from hr.models import Employee, SupervisorTrip
    from inventory.models import Warehouse
    from user.services.scoping import scope_multi

    def g(key):
        return (request.GET.get(key) or "").strip()

    from_date, to_date = g("from_date"), g("to_date")
    employee_id, branch_id, status = g("employee"), g("branch"), g("status")

    qs = (SupervisorTrip.objects
          .select_related("employee", "employee__warehouse", "created_by")
          .prefetch_related("visits", "visits__farm")
          .annotate(visit_count=Count("visits", distinct=True))
          .order_by("-date", "-id"))
    qs = scope_multi(request.user, qs, sectors="employee__warehouse_id")

    # Visibility is the branch/warehouse allotted to the viewer, not the row's
    # owner: a branch manager is meant to see their people's travel, which is
    # the whole point of a settlement report. scope_multi above applies it —
    # an employee's branch is their Warehouse on the HR side.
    #
    # Deliberately *not* narrowed to the viewer's own employee record. That
    # would be right for the phone, where a driver logs their own day, and
    # wrong here, where the report exists to be reviewed.

    # Kept before the request's own filters are applied: the dropdown should
    # offer everyone in the viewer's scope, not collapse to the one name they
    # have currently selected with no way back.
    in_scope = qs

    if from_date:
        qs = qs.filter(date__gte=date_from_query(from_date))
    if to_date:
        qs = qs.filter(date__lte=date_from_query(to_date))
    if employee_id.isdigit():
        qs = qs.filter(employee_id=employee_id)
    if branch_id.isdigit():
        qs = qs.filter(employee__warehouse_id=branch_id)
    if status:
        qs = qs.filter(status=status)

    trips = list(qs)
    totals = qs.aggregate(distance=Sum("distance_km"))
    summary = {
        "trips": len(trips),
        "distance": totals["distance"] or 0,
        "visits": sum(t.visit_count for t in trips),
        # Worth its own figure: these are the rows a settlement should query.
        "missing_evidence": sum(1 for t in trips if not _trip_has_evidence(t)),
    }

    criteria = []
    if from_date or to_date:
        criteria.append(f"Dates: {from_date or 'start'} to {to_date or 'today'}")
    if employee_id.isdigit():
        criteria.append(f"Employee: {Employee.objects.filter(id=employee_id).first()}")
    if status:
        criteria.append(f"Status: {status}")

    return render(request, "supervisor_trip_report.html", {
        "trips": trips,
        "summary": summary,
        "criteria": " | ".join(criteria),
        "from_date": from_date, "to_date": to_date,
        "employee_id": employee_id, "branch_id": branch_id, "status": status,
        # Only the people the viewer's scope can actually return rows for, so
        # the dropdown cannot promise a name the report will never show.
        "employees": Employee.objects.filter(
            id__in=in_scope.values_list("employee_id", flat=True)).order_by("full_name"),
        "branches": warehouse_choices(request.user),
        "statuses": [c[0] for c in SupervisorTrip.STATUS_CHOICES],
    })


def _trip_has_evidence(trip):
    """A trip is only settleable with both end photographs and both readings."""
    return bool(trip.start_photo and trip.end_photo
                and trip.start_odometer is not None
                and trip.end_odometer is not None)


# ---------------------------------------------------------------------------
# Employee Payment (HR > Payroll)
#
# Mirrors purchase.SupplierPayment: the money leaves once, but what it
# discharges is per-line, so one bank transfer covering a dozen salaries is
# one document. Posting goes through hr.services.payroll_posting, which is
# off by default — see PayrollPostingSettings.
# ---------------------------------------------------------------------------

def _employee_pay_accounts():
    """Chart-of-Account ledgers backed by a Bank/Cash Master entry — the only
    accounts the money should be picked from. Same source the supplier
    payment form uses."""
    from account.models import BankCashMaster, ChartOfAccount
    from django.contrib.contenttypes.models import ContentType
    ct = ContentType.objects.get_for_model(BankCashMaster)
    return (ChartOfAccount.objects
            .filter(source_content_type=ct,
                    source_object_id__in=BankCashMaster.objects.values("id"))
            .order_by("code"))


def _employee_payment_to_line_dict(row):
    return {
        "employee": row.employee_id, "mode": row.mode,
        "pay_account": row.pay_account_id,
        "amount": str(row.amount), "bank_charges": str(row.bank_charges),
        "reference_no": row.reference_no, "remarks": row.remarks,
    }


def _employee_payment_list_dict(p):
    return {
        "id": p.id, "date": p.date.isoformat(), "payment_no": p.payment_no,
        "employee_name": p.employee_summary(),
        "location_name": p.location.name if p.location_id else "",
        "amount": str(p.total_amount()),
        "bank_charges": str(p.total_bank_charges()),
    }


def _employee_payment_form_context(user, p=None):
    from account.services.bank_cash import active_payment_modes, payment_mode_map
    from hr.models import EmployeePayment
    return {
        "payment": p,
        "next_payment_no": EmployeePayment._next_payment_no() if not p else None,
        "employees": Employee.objects.exclude(relieve=True).order_by("full_name"),
        "locations": warehouse_choices(user, p),
        "accounts": _employee_pay_accounts(),
        "today": timezone.localdate().isoformat(),
        "payment_modes": active_payment_modes("payment"),
        "payment_mode_map_json": json.dumps(payment_mode_map("payment")),
        "existing_lines_json": json.dumps(
            [_employee_payment_to_line_dict(row)
             for row in p.lines.select_related("pay_account", "employee")]
        ) if p else "[]",
    }


def _apply_posted_employee_payment_fields(instance, request):
    instance.date = request.POST.get("date") or timezone.localdate()
    instance.location_id = request.POST.get("location") or None
    instance.narration = (request.POST.get("narration") or "").strip()


def _save_employee_payment_lines(instance, request):
    from hr.models import EmployeePaymentLine
    try:
        rows = json.loads(request.POST.get("lines_json") or "[]")
    except json.JSONDecodeError:
        rows = []
    instance.lines.all().delete()
    for row in rows:
        if not row.get("employee") or not row.get("pay_account") or not row.get("amount"):
            continue
        EmployeePaymentLine.objects.create(
            payment=instance, employee_id=row["employee"],
            mode=row.get("mode") or "Cash",
            pay_account_id=row["pay_account"],
            amount=Decimal(str(row.get("amount") or 0)),
            bank_charges=Decimal(str(row.get("bank_charges") or 0)),
            reference_no=row.get("reference_no") or "",
            remarks=row.get("remarks") or "",
        )


@login_required(login_url="login")
def employee_payment_list(request):
    return render(request, "employee_payment_list.html")


@login_required(login_url="login")
def create_employee_payment(request):
    """Add a new Employee Payment voucher."""
    from hr.models import EmployeePayment
    if request.method == "POST":
        instance = EmployeePayment()
        try:
            _apply_posted_employee_payment_fields(instance, request)
            instance.created_by = request.user
            instance.full_clean(exclude=["payment_no", "created_by"])
            with transaction.atomic():
                instance.save()
                _save_employee_payment_lines(instance, request)
                if not instance.lines.exists():
                    raise ValidationError("Add at least one payment line.")
                # Inside the transaction: a payment that exists without its
                # voucher is the silent divergence posting exists to prevent.
                payroll_posting.post_payment_if_enabled(instance, user=request.user)
            messages.success(request, "Employee payment added successfully.")
            return redirect("employee_payment_list")
        except ValidationError as e:
            messages.error(request, " ".join(e.messages) if hasattr(e, "messages") else str(e))

    return render(request, "employee_payment_form.html",
                  _employee_payment_form_context(request.user))


@login_required(login_url="login")
def edit_employee_payment(request, id):
    """Edit an existing Employee Payment voucher."""
    from hr.models import EmployeePayment
    instance = get_object_or_404(EmployeePayment, id=id)

    if request.method == "POST":
        try:
            _apply_posted_employee_payment_fields(instance, request)
            instance.full_clean(exclude=["payment_no", "created_by"])
            with transaction.atomic():
                instance.save()
                _save_employee_payment_lines(instance, request)
                if not instance.lines.exists():
                    raise ValidationError("Add at least one payment line.")
                # Re-posting cancels the previous voucher rather than
                # adding a second one.
                payroll_posting.post_payment_if_enabled(instance, user=request.user)
            messages.success(request, "Employee payment updated successfully.")
            return redirect("employee_payment_list")
        except ValidationError as e:
            messages.error(request, " ".join(e.messages) if hasattr(e, "messages") else str(e))

    return render(request, "employee_payment_form.html",
                  _employee_payment_form_context(request.user, instance))


@login_required(login_url="login")
@require_POST
def delete_employee_payment(request, id):
    """Delete an Employee Payment voucher, cancelling whatever it posted."""
    from hr.models import EmployeePayment
    instance = get_object_or_404(EmployeePayment, id=id)
    with transaction.atomic():
        # Before the delete: the voucher links to its source by generic FK,
        # so a deleted payment would leave a posting nothing points at.
        payroll_posting.reverse(instance, user=request.user,
                                reason="Payment deleted")
        instance.delete()
    messages.success(request, "Employee payment deleted successfully.")
    return redirect("employee_payment_list")


@login_required(login_url="login")
def employee_payment_api_list(request):
    """JSON rows for the Employee Payment register's DataTable + filter bar."""
    from hr.models import EmployeePayment
    from_date = (request.GET.get("from_date") or "").strip()
    to_date = (request.GET.get("to_date") or "").strip()

    qs = EmployeePayment.objects.prefetch_related(
        "lines__pay_account", "lines__employee").select_related("location")
    qs = records_in_reach(request.user, qs)
    if from_date:
        qs = qs.filter(date__gte=date_from_query(from_date))
    if to_date:
        qs = qs.filter(date__lte=date_from_query(to_date))
    qs = qs.order_by("-date", "-id")
    return JsonResponse([_employee_payment_list_dict(p) for p in qs], safe=False)


# ---------------------------------------------------------------------------
# Employee Advance (HR > Payroll)
# ---------------------------------------------------------------------------

def _employee_advance_list_dict(a):
    return {
        "id": a.id, "date": a.date.isoformat(), "advance_no": a.advance_no,
        "employee_name": a.employee.full_name or "",
        "location_name": a.location.name if a.location_id else "",
        "amount": str(a.amount),
        "recovered": str(a.recovered),
        "outstanding": str(a.outstanding),
        "is_cleared": a.is_cleared,
        "mode": a.mode,
        "reference_no": a.reference_no,
    }


def _employee_advance_form_context(user, a=None):
    from account.services.bank_cash import active_payment_modes, payment_mode_map
    from hr.models import EmployeeAdvance
    return {
        "advance": a,
        "next_advance_no": EmployeeAdvance._next_advance_no() if not a else None,
        "employees": Employee.objects.exclude(relieve=True).order_by("full_name"),
        "locations": warehouse_choices(user, a),
        "accounts": _employee_pay_accounts(),
        "today": timezone.localdate().isoformat(),
        "payment_modes": active_payment_modes("payment"),
        "payment_mode_map_json": json.dumps(payment_mode_map("payment")),
    }


def _apply_posted_employee_advance_fields(instance, request):
    instance.date = request.POST.get("date") or timezone.localdate()
    instance.employee_id = request.POST.get("employee") or None
    instance.location_id = request.POST.get("location") or None
    instance.mode = (request.POST.get("mode") or "Cash").strip() or "Cash"
    instance.pay_account_id = request.POST.get("pay_account") or None
    instance.amount = Decimal(str(request.POST.get("amount") or 0))
    instance.reference_no = (request.POST.get("reference_no") or "").strip()
    instance.remarks = (request.POST.get("remarks") or "").strip()


def _recovered_block(advance):
    """The refusal an advance already recovered against has to give.

    Editing the amount or deleting the row would leave the recovery rows
    payroll wrote pointing at a parent that has changed underneath them, or
    at nothing at all. The recoveries are the record of money actually taken
    back, so the payroll runs that made them are what has to be undone first.
    """
    if (advance.recovered or 0) <= 0:
        return None
    return (f"Rs {advance.recovered} has already been recovered against this "
            f"advance through payroll; reverse those payroll runs first.")


@login_required(login_url="login")
def employee_advance_list(request):
    return render(request, "employee_advance_list.html")


@login_required(login_url="login")
def create_employee_advance(request):
    """Add a new Employee Advance."""
    from hr.models import EmployeeAdvance
    if request.method == "POST":
        instance = EmployeeAdvance()
        try:
            _apply_posted_employee_advance_fields(instance, request)
            instance.created_by = request.user
            instance.full_clean(exclude=["advance_no", "created_by"])
            if instance.amount <= 0:
                raise ValidationError("Amount must be more than zero.")
            with transaction.atomic():
                instance.save()
                # Inside the transaction: an advance that exists without its
                # voucher is the silent divergence posting exists to prevent.
                payroll_posting.post_advance_if_enabled(instance, user=request.user)
            messages.success(request, "Employee advance added successfully.")
            return redirect("employee_advance_list")
        except ValidationError as e:
            messages.error(request, " ".join(e.messages) if hasattr(e, "messages") else str(e))

    return render(request, "employee_advance_form.html",
                  _employee_advance_form_context(request.user))


@login_required(login_url="login")
def edit_employee_advance(request, id):
    """Edit an Employee Advance that payroll has not yet recovered against."""
    from hr.models import EmployeeAdvance
    instance = get_object_or_404(EmployeeAdvance, id=id)

    blocked = _recovered_block(instance)
    if blocked:
        messages.error(request, blocked)
        return redirect("employee_advance_list")

    if request.method == "POST":
        try:
            _apply_posted_employee_advance_fields(instance, request)
            instance.full_clean(exclude=["advance_no", "created_by"])
            if instance.amount <= 0:
                raise ValidationError("Amount must be more than zero.")
            with transaction.atomic():
                instance.save()
                # Re-posting cancels the previous voucher rather than
                # adding a second one.
                payroll_posting.post_advance_if_enabled(instance, user=request.user)
            messages.success(request, "Employee advance updated successfully.")
            return redirect("employee_advance_list")
        except ValidationError as e:
            messages.error(request, " ".join(e.messages) if hasattr(e, "messages") else str(e))

    return render(request, "employee_advance_form.html",
                  _employee_advance_form_context(request.user, instance))


@login_required(login_url="login")
@require_POST
def delete_employee_advance(request, id):
    """Delete an Employee Advance, cancelling whatever it posted."""
    from hr.models import EmployeeAdvance
    instance = get_object_or_404(EmployeeAdvance, id=id)

    blocked = _recovered_block(instance)
    if blocked:
        messages.error(request, blocked)
        return redirect("employee_advance_list")

    with transaction.atomic():
        # Before the delete: the voucher links to its source by generic FK,
        # so a deleted advance would leave a posting nothing points at.
        payroll_posting.reverse(instance, user=request.user,
                                reason="Advance deleted")
        instance.delete()
    messages.success(request, "Employee advance deleted successfully.")
    return redirect("employee_advance_list")


@login_required(login_url="login")
def employee_advance_api_list(request):
    """JSON rows for the Employee Advance register's DataTable + filter bar."""
    from hr.models import EmployeeAdvance
    from_date = (request.GET.get("from_date") or "").strip()
    to_date = (request.GET.get("to_date") or "").strip()

    qs = records_in_reach(
        request.user, EmployeeAdvance.objects.select_related("employee", "location"))
    if from_date:
        qs = qs.filter(date__gte=date_from_query(from_date))
    if to_date:
        qs = qs.filter(date__lte=date_from_query(to_date))
    qs = qs.order_by("-date", "-id")
    return JsonResponse([_employee_advance_list_dict(a) for a in qs], safe=False)


# ---------------------------------------------------------------------------
# HR > Reports
#
# Read-only throughout. Figures are read off what payroll and attendance
# actually stored rather than recomputed, so a report cannot disagree with
# the run it is reporting on.
# ---------------------------------------------------------------------------

def _wants_excel(request):
    """Whether this request is for the workbook rather than the page.

    Same `?export=excel` switch the purchase reports use, so a report
    exports exactly what is on screen — the filters are already applied
    by the time this is asked.
    """
    return (request.GET.get("export") or "").strip().lower() == "excel"


def _report_month(request):
    """The month a report is looking at, defaulting to the current one."""
    return _month_of(request.GET)


def _month_of(params):
    today = timezone.localdate()
    try:
        year = int(params.get("year") or today.year)
        month = int(params.get("month") or today.month)
    except (TypeError, ValueError):
        year, month = today.year, today.month
    if not 1 <= month <= 12:
        month = today.month
    return year, month


def _report_employees(request):
    """Employees in scope, filtered by the report's own pickers."""
    return _employees_for(request.GET)


def _employees_for(params):
    from hr.services import reports as rpt

    include_relieved = params.get("include_relieved") == "1"
    qs = rpt.active_employees(include_relieved=include_relieved)
    for param, field in (("department", "department_id"),
                         ("designation", "designation_id"),
                         ("warehouse", "warehouse_id"),
                         ("employee", "id")):
        value = (params.get(param) or "").strip()
        if value.isdigit():
            qs = qs.filter(**{field: int(value)})
    return qs


def _report_filter_context(request):
    """The option lists every HR report's filter bar offers."""
    return {
        "departments": Department.objects.filter(is_active=True).order_by("name"),
        "designations": Designation.objects.all().order_by("title"),
        "warehouses": Warehouse.objects.all().order_by("name"),
        "employees_all": Employee.objects.exclude(relieve=True).order_by("full_name"),
        "f_department": request.GET.get("department", ""),
        "f_designation": request.GET.get("designation", ""),
        "f_warehouse": request.GET.get("warehouse", ""),
        "f_employee": request.GET.get("employee", ""),
        "include_relieved": request.GET.get("include_relieved") == "1",
        "year_choices": range(timezone.localdate().year - 5,
                              timezone.localdate().year + 1),
        "month_choices": [(i, date(2000, i, 1).strftime("%B")) for i in range(1, 13)],
    }


@login_required(login_url="login")
def hr_attendance_report(request):
    """HR > Reports > Attendance Register — employee x day for a month."""
    from account.models import CompanyProfile
    from hr.services import reports as rpt

    year, month = _report_month(request)
    employees = list(_report_employees(request))
    days, rows = rpt.attendance_register(year, month, employees)

    totals = {
        "present": sum((r["present_days"] for r in rows), Decimal("0")),
        "leave": sum((r["leave_days"] for r in rows), Decimal("0")),
        "worked_hours": round(sum(r["worked_hours"] for r in rows), 1),
        "ot_hours": round(sum(r["ot_hours"] for r in rows), 1),
    }
    month_name = date(year, month, 1).strftime("%B %Y")
    criteria = f"{month_name}   {len(rows)} employee(s)"
    company = CompanyProfile.get_solo()

    if _wants_excel(request):
        return rpt.attendance_excel(company, criteria, month_name,
                                    days, rows, totals)

    context = {
        "days": days, "rows": rows, "totals": totals,
        "year": year, "month": month,
        "month_name": month_name,
        "criteria": criteria,
        "company": company,
    }
    context.update(_report_filter_context(request))
    return render(request, "hr_attendance_report.html", context)


@login_required(login_url="login")
def hr_leave_report(request):
    """HR > Reports > Leave Register — requests in a window, plus balances."""
    from account.models import CompanyProfile
    from hr.services import reports as rpt
    from hr.services.leave_balance import leave_balance

    today = timezone.localdate()
    from_raw = (request.GET.get("from_date") or "").strip()
    to_raw = (request.GET.get("to_date") or "").strip()
    if not from_raw and not to_raw:
        from_raw = date(today.year, 1, 1).isoformat()
        to_raw = date(today.year, 12, 31).isoformat()
    from_date = date_from_query(from_raw)
    to_date = date_from_query(to_raw)
    status = (request.GET.get("status") or "").strip()

    employees = list(_report_employees(request))
    rows = rpt.leave_register(from_date, to_date, employees, status=status)

    # Balance is a per-employee, per-year figure, so it only means
    # something once the report is narrowed to one person.
    balance_rows, balance_employee = [], None
    if len(employees) == 1:
        balance_employee = employees[0]
        balance_rows = leave_balance(balance_employee,
                                     (to_date or today).year)

    balance_year = (to_date or today).year
    criteria = (f"From: {from_raw or 'Beginning'}   To: {to_raw or 'Date'}"
                f"   {len(rows)} request(s)")
    company = CompanyProfile.get_solo()

    if _wants_excel(request):
        return rpt.leave_excel(company, criteria, rows, balance_rows,
                               balance_employee, balance_year)

    context = {
        "rows": rows, "from_date": from_raw, "to_date": to_raw,
        "status": status,
        "balance_rows": balance_rows, "balance_employee": balance_employee,
        "balance_year": balance_year,
        "total_days": sum(r["day_count"] for r in rows),
        "criteria": criteria,
        "company": company,
    }
    context.update(_report_filter_context(request))
    return render(request, "hr_leave_report.html", context)


@login_required(login_url="login")
def hr_payroll_report(request):
    """HR > Reports > Payroll Register — what a month actually paid."""
    from account.models import CompanyProfile
    from hr.models import PayrollPeriod
    from hr.services import reports as rpt

    year, month = _report_month(request)
    employees = list(_report_employees(request))
    rows = rpt.payroll_register(year, month, employees)
    totals = rpt.sum_rows(rows, "gross", "payable", "deductions",
                          "net", "recovered")
    totals["days"] = sum((Decimal(str(r["days"] or 0)) for r in rows),
                         Decimal("0"))

    month_name = date(year, month, 1).strftime("%B %Y")
    criteria = f"{month_name}   {len(rows)} payroll row(s)"
    company = CompanyProfile.get_solo()

    if _wants_excel(request):
        return rpt.payroll_excel(company, criteria, month_name, rows, totals)

    context = {
        "rows": rows, "totals": totals, "year": year, "month": month,
        "month_name": month_name,
        "locked": PayrollPeriod.is_locked(year, month),
        "criteria": criteria,
        "company": company,
    }
    context.update(_report_filter_context(request))
    return render(request, "hr_payroll_report.html", context)


@login_required(login_url="login")
def hr_employee_report(request):
    """HR > Reports > Employee Master — the staff list, as a report."""
    from account.models import CompanyProfile

    from hr.services import reports as rpt

    employees = list(_report_employees(request))
    active = sum(1 for e in employees if not e.relieve)
    relieved = len(employees) - active
    total_salary = sum((Decimal(str(e.salary or 0)) for e in employees),
                       Decimal("0"))
    criteria = f"{len(employees)} employee(s)"
    company = CompanyProfile.get_solo()

    if _wants_excel(request):
        return rpt.employee_excel(company, criteria, employees, active,
                                  relieved, total_salary)

    context = {
        "rows": employees,
        "active_count": active,
        "relieved_count": relieved,
        "total_salary": total_salary,
        "criteria": criteria,
        "company": company,
    }
    context.update(_report_filter_context(request))
    return render(request, "hr_employee_report.html", context)
