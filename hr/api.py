"""HR domain — mobile API v1 resources.

Mirrors the web HR module. Simple master data (departments, designations,
shifts, groups) gets full CRUD via the generic form; employees carry a user
link + many fields, and leave/attendance/payroll are workflow/computed records,
so those are exposed **read-only**.

Registered under ``/api/v1/hr/…`` by :func:`register` (called from
``api/urls.py``).
"""
from __future__ import annotations

from django.db import transaction
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated

from api.permissions import OwnVehiclePermission
from api.serializers import serializer_factory
from api.viewsets import BaseModelViewSet, ProtectedDeleteMixin, register_model
from api.vouchers import PrefetchLines, voucher_serializer

from .models import (
    Attendance,
    Department,
    Designation,
    Employee,
    EmployeeAdvance,
    EmployeeLeave,
    EmployeePayment,
    EmployeePaymentLine,
    Group,
    LeaveSelectedDate,
    Payroll,
    EmployeeVehicle,
    SalaryComponent,
    Shift,
    SupervisorTrip,
    SupervisorTripVisit,
)


class SupervisorTripVisitSerializer(serializer_factory(SupervisorTripVisit)):
    """A farm call as the phone's timeline draws it."""

    duration_label = serializers.CharField(read_only=True)


class SupervisorTripSerializer(serializer_factory(SupervisorTrip)):
    """A trip with its visits nested.

    The timeline is the record as much as the odometer is, and fetching it
    per row would be one request per line of the register.
    """

    visits = SupervisorTripVisitSerializer(many=True, read_only=True)
    employee_name = serializers.SerializerMethodField()

    def get_employee_name(self, obj) -> str:
        return obj.employee.full_name if obj.employee_id else ""


_EmployeeVehicleBase = serializer_factory(EmployeeVehicle)


class EmployeeVehicleSerializer(_EmployeeVehicleBase):
    """A vehicle as the picker shows it: "UP53 XX 9876 (Bike)"."""

    label = serializers.SerializerMethodField()
    # Optional, because a phone never says whose vehicle it is registering —
    # it is the driver's own. DRF validates before the view's perform_create
    # runs, so leaving it required rejected the request before the owner could
    # be filled in.
    employee = serializers.PrimaryKeyRelatedField(
        queryset=Employee.objects.all(), required=False, allow_null=True)

    def get_label(self, obj) -> str:
        return str(obj)

    class Meta(_EmployeeVehicleBase.Meta):
        # Newer REST framework builds a uniqueness check from the model's
        # (employee, registration) constraint and demands both fields in the
        # payload, which defeats the optional owner above. The view already turns
        # the database's duplicate error into a field message (_save_unique).
        validators = []


class EmployeeVehicleViewSet(BaseModelViewSet):
    """A driver's registered vehicles — theirs to manage, theirs alone to see.

    Narrowed the same way trips are: a login that maps to an employee sees
    their own list, and a back-office login sees everything the scope allows.
    Creating one without saying whose it is files it against the asker, which
    is the only case a phone ever has.
    """

    serializer_class = EmployeeVehicleSerializer
    permission_classes = [IsAuthenticated, OwnVehiclePermission]
    queryset = EmployeeVehicle.objects.all()
    search_fields = ["registration", "nickname"]
    ordering = ["is_retired", "-is_default", "registration"]

    def _mine(self):
        return (Employee.objects.filter(user=self.request.user)
                .values_list("id", flat=True).first())

    def get_queryset(self):
        qs = super().get_queryset()
        mine = self._mine()
        return qs.filter(employee_id=mine) if mine else qs

    def perform_create(self, serializer):
        mine = self._mine()
        owner = serializer.validated_data.get("employee")
        if not mine and not owner:
            # A login that maps to no employee has no "own" list to add to, so
            # it has to say whose vehicle this is. Without this the row went to
            # the database with a null owner and came back as a not-null
            # violation wearing the duplicate-registration message.
            raise serializers.ValidationError({"employee":
                "Your login is not linked to an employee record, so say whose "
                "vehicle this is."})
        self._save_unique(serializer,
                          {"employee_id": mine} if mine and not owner else {})

    def perform_update(self, serializer):
        self._save_unique(serializer, {})

    def _save_unique(self, serializer, extra):
        """Turn the database's duplicate-registration error into a field message.

        The unique constraint is on (employee, registration), and the owner is
        usually not in the payload at all — it comes from the login — so DRF's
        own uniqueness validator cannot see the pair and the clash only
        surfaces as an IntegrityError, i.e. a 500 on a typo.
        """
        from django.db import IntegrityError, transaction

        try:
            with transaction.atomic():
                serializer.save(**extra)
        except IntegrityError as exc:
            # Only claim a duplicate when it actually is one — this used to
            # catch every integrity error and report them all as duplicates,
            # which sent people looking for a vehicle that did not exist.
            if "one_registration_per_employee" in str(exc):
                raise serializers.ValidationError(
                    {"registration": "You have already registered that number."})
            raise serializers.ValidationError(
                {"detail": "That vehicle could not be saved. Check the details "
                           "and try again."})


class SupervisorTripViewSet(BaseModelViewSet):
    """Trips, narrowed to the person asking.

    Someone opens this to find their own day, not the whole company's. The
    scope in API_SCOPES still applies underneath and is what a back-office
    login sees; this is the extra step for a login that maps to an employee
    record, so the list shows their trips and no one else's.

    Deliberately a queryset rule and not a filter the client sends: a phone
    asking nicely for its own rows is not the same as a phone unable to ask for
    anyone else's.
    """

    serializer_class = SupervisorTripSerializer
    queryset = SupervisorTrip.objects.all()
    search_fields = ["trip_no", "registration"]
    ordering = ["-date", "-id"]

    def get_queryset(self):
        qs = super().get_queryset()
        mine = (Employee.objects.filter(user=self.request.user)
                .values_list("id", flat=True).first())
        return qs.filter(employee_id=mine) if mine else qs


class SalaryComponentRules(ProtectedDeleteMixin):
    """The code is generated by the model; a component a salary structure uses cannot be deleted."""

    protected_message = ("This component is used by {count} salary structure row(s) and cannot be "
                         "deleted; deactivate it instead.")


class EmployeeSerializer(serializer_factory(
        Employee, exclude=["employee_id"], read_only=["relieve"])):
    """The web's Add/Edit Employee: the same required boxes and the same checks.

    The checks are hr.validation.validate_employee_data, the function the web's edit page uses, so a
    value the website refuses is refused here in the same words. Relieving is its own action and the
    Employee ID is generated, so neither can be set from a form. The login link is limited to logins
    nobody else holds, as the web's picker is: a OneToOne taken over silently unscopes its old holder.
    """

    # The website offers Married, Single and Divorced; the model's own list is shorter. Take what the
    # website takes rather than refuse a value it has always saved.
    marital_status = serializers.CharField(max_length=10, required=False, allow_null=True, allow_blank=True)

    def validate(self, attrs):
        from .validation import validate_employee_data
        from .views import available_logins

        def value(name):
            """What the saved record would hold: the new value, else the one already there."""
            if name in attrs:
                return getattr(attrs[name], "pk", attrs[name])
            if not self.instance:
                return None
            return getattr(self.instance, "warehouse_id" if name == "warehouse" else name, None)

        merged = {name: value(name) for name in (
            "full_name", "warehouse", "personal_contact", "emergency_contact",
            "aadhar_number", "pan_card", "salary")}
        ok, message = validate_employee_data(merged)
        if not ok:
            raise serializers.ValidationError(message)
        login = attrs.get("user")
        if login is not None and not available_logins(self.instance).filter(pk=login.pk).exists():
            raise serializers.ValidationError({"user": "That login already belongs to another employee."})
        # As the web saves it: a licence number means nothing without a licence.
        licensed = attrs.get("driving_license", getattr(self.instance, "driving_license", False))
        if not licensed:
            attrs["driving_license_no"] = None
        return attrs


class EmployeeRules:
    """An employee with payments, advances, payroll or leave on record cannot be deleted from the phone.

    The website deletes the row and everything hanging off it. For money that is not something a
    phone should do; the employee is Relieved instead, which keeps the history.
    """

    def perform_destroy(self, instance):
        for relation in Employee._meta.related_objects:
            if relation.one_to_many or relation.one_to_one:
                if relation.related_model._default_manager.filter(**{relation.field.name: instance}).exists():
                    raise serializers.ValidationError(
                        "This employee has payments, attendance or other records and cannot be deleted. "
                        "Relieve the employee instead.")
        super().perform_destroy(instance)


class GroupSerializer(serializer_factory(Group)):
    """The web's Employee Group: the group, and which of its branch's employees are in it."""

    employees = serializers.PrimaryKeyRelatedField(
        many=True, required=False, queryset=Employee.objects.all())

    def validate(self, attrs):
        warehouse = attrs.get("warehouse", getattr(self.instance, "warehouse", None))
        others = [e.full_name for e in attrs.get("employees", ())
                  if warehouse and e.warehouse_id != warehouse.pk]
        if others:
            raise serializers.ValidationError(
                {"employees": "Not of this branch: %s." % ", ".join(others)})
        return attrs

    @staticmethod
    def _assign(group, employees):
        ids = [e.pk for e in employees]
        Employee.objects.filter(id__in=ids).update(group=group)
        Employee.objects.filter(group=group).exclude(id__in=ids).update(group=None)

    @transaction.atomic
    def create(self, validated_data):
        employees = validated_data.pop("employees", None)
        group = super().create(validated_data)
        if employees is not None:
            self._assign(group, employees)
        return group

    @transaction.atomic
    def update(self, instance, validated_data):
        employees = validated_data.pop("employees", None)
        group = super().update(instance, validated_data)
        if employees is not None:
            self._assign(group, employees)
        return group


def register(router) -> None:
    # --- Master data (full CRUD; list also serves as picker data) -------
    register_model(router, "hr/salary-components", SalaryComponent, mixins=(SalaryComponentRules,),
                   search_fields=["code", "name"], ordering=["name"])
    register_model(router, "hr/departments", Department,
                   search_fields=["code", "name"], ordering=["name"])
    register_model(router, "hr/designations", Designation,
                   search_fields=["code", "title"], ordering=["title"])
    register_model(router, "hr/shifts", Shift,
                   search_fields=["name"], ordering=["name"])
    register_model(router, "hr/groups", Group, serializer=GroupSerializer,
                   search_fields=["name"], ordering=["name"])

    # --- Supervisor daily trips ----------------------------------------
    # Writes carry photographs, so they go to hr/trips/save; full CRUD is
    # registered for the register's own View/Edit/Delete.
    # Registered directly rather than through register_model: the queryset has
    # to narrow to the supervisor asking, which is not something the generic
    # registration can express.
    router.register("hr/trips", SupervisorTripViewSet, basename="hr-trips")
    router.register("hr/vehicles", EmployeeVehicleViewSet, basename="hr-vehicles")
    register_model(router, "hr/trip-visits", SupervisorTripVisit,
                   serializer=SupervisorTripVisitSerializer,
                   ordering=["checked_in_at", "id"])

    # --- Employees: the web's Add/Edit Employee, with its own checks ----
    register_model(router, "hr/employees", Employee, serializer=EmployeeSerializer,
                   mixins=(EmployeeRules,),
                   search_fields=["full_name", "pan_card", "aadhar_number"],
                   ordering=["full_name"])

    # --- Transactions (read-only: workflow / computed records) ----------
    register_model(router, "hr/leaves", EmployeeLeave, read_only=True,
                   search_fields=["reason", "leave_type", "status"], cursor=True)
    register_model(router, "hr/attendance", Attendance, read_only=True,
                   search_fields=["status"], cursor=True)
    register_model(router, "hr/payroll", Payroll, read_only=True, cursor=True)
    # Money paid to staff. Read-only here: the web posts them through payroll_posting
    # (ledger effects, advance recovery), which a generic form cannot reproduce.
    register_model(router, "hr/employee-payments", EmployeePayment, read_only=True,
                   serializer=voucher_serializer(EmployeePayment), mixins=(PrefetchLines,),
                   search_fields=["payment_no", "narration"], ordering=["-date", "-id"])
    register_model(router, "hr/employee-advances", EmployeeAdvance, read_only=True,
                   search_fields=["advance_no", "employee__full_name", "reference_no"],
                   ordering=["-date", "-id"])

    # --- Line items (read-only; shown inside their parent's detail) -----
    register_model(router, "hr/leave-dates", LeaveSelectedDate, read_only=True)
    register_model(router, "hr/employee-payment-lines", EmployeePaymentLine, read_only=True)
