"""The Data Backup page. Everything here except the pause notice is for superusers only."""
import os
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from databackup import pause, restoretest, services, storage
from databackup.forms import BackupSettingsForm
from databackup.models import BackupEvent, BackupRun, BackupSettings, RestoreTest

HISTORY = 100
#: Wrong passwords allowed on a download before the person has to wait.
TRIES, TRIES_SECONDS = 5, 15 * 60
#: How long after a backup ends the notice still says how it went.
OUTCOME_SECONDS = 10 * 60


def superuser_only(view):
    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        # While viewing as someone else nothing here works, whoever is being viewed: what is done must be
        # recorded against the person actually doing it.
        if not request.user.is_superuser or request.session.get("impersonator_id"):
            raise PermissionDenied("Only a superuser can manage backups.")
        return view(request, *args, **kwargs)
    return never_cache(wrapper)


def _ip(request):
    return request.META.get("REMOTE_ADDR") or None


def _back():
    return redirect("data_backup")


@superuser_only
@require_GET
def page(request):
    services.reap()
    restoretest.reap()
    config = BackupSettings.load()
    state = pause.current()
    runs = list(BackupRun.objects.select_related("requested_by")[:HISTORY])
    latest = {}
    for test in RestoreTest.objects.filter(run__in=runs).order_by("-id"):
        latest.setdefault(test.run_id, test)
    for run in runs:
        run.latest_test = latest.get(run.pk)
    return render(request, "data_backup.html", {
        "restore_active": RestoreTest.objects.filter(status__in=RestoreTest.UNFINISHED).first(),
        "restore_tests": RestoreTest.objects.select_related("requested_by")[:10],
        "restore_problems": restoretest.problems(), "restore_leftovers": restoretest.leftovers(),
        "database_size": restoretest.database_size(),
        "config": config, "form": BackupSettingsForm(instance=config),
        "phase": state.phase, "state": state,
        "active": BackupRun.objects.filter(status__in=BackupRun.UNFINISHED).first(),
        "last_good": BackupRun.objects.filter(status=BackupRun.SUCCESS).order_by("-finished_at").first(),
        "next_nightly": services.next_nightly(config),
        "runs": runs,
        "events": BackupEvent.objects.select_related("user")[:20],
        "problems": services.problems(), "warnings": services.warnings(config),
        "stored_in": storage.where(),
    })


@superuser_only
@require_POST
def start(request):
    keep = request.POST.get("keep_paused") == "1"
    try:
        run = services.request_backup(request.user, keep_paused=keep, ip=_ip(request))
    except services.BackupRefused as refused:
        messages.error(request, str(refused))
    else:
        messages.success(request, f"Backup announced. Entries pause at "
                                  f"{timezone.localtime(run.starts_at):%H:%M}.")
    return _back()


@superuser_only
@require_POST
def cancel(request):
    if services.cancel(request.user, _ip(request)):
        messages.success(request, "The backup was cancelled. Entries can be saved.")
    else:
        messages.info(request, "No backup is waiting or running.")
    return _back()


@superuser_only
@require_POST
def resume(request):
    if services.resume(request.user, _ip(request)):
        messages.success(request, "Entries have resumed.")
    else:
        messages.info(request, "Entries were not paused.")
    return _back()


@superuser_only
@require_POST
def save_settings(request):
    config = BackupSettings.load()
    was_on, old_time = config.nightly_enabled, config.nightly_time
    form = BackupSettingsForm(request.POST, instance=config)
    if not form.is_valid():
        for field, errors in form.errors.items():
            label = form.fields[field].label if field in form.fields else "Settings"
            messages.error(request, f"{label}: {' '.join(errors)}")
        return _back()
    saved = form.save(commit=False)
    if (saved.nightly_enabled and not was_on) or saved.nightly_time != old_time:
        saved.nightly_since = timezone.now()
    saved.save()
    services.record("Changed the settings", request.user, note=(
        f"Nightly {'on at ' + saved.nightly_time.strftime('%H:%M') if saved.nightly_enabled else 'off'}; "
        f"warning {saved.warning_minutes} min; limit {saved.max_minutes} min; "
        f"keep {saved.retention_days} days"), ip=_ip(request))
    messages.success(request, "Backup settings saved.")
    return _back()


@superuser_only
@require_POST
def download(request, pk):
    run = get_object_or_404(BackupRun, pk=pk)
    key = f"databackup:download-tries:{request.user.pk}"
    if cache.get(key, 0) >= TRIES:
        messages.error(request, "Too many wrong passwords. Try again in 15 minutes.")
        return _back()
    if not request.user.check_password(request.POST.get("password", "")):
        cache.set(key, cache.get(key, 0) + 1, TRIES_SECONDS)
        services.record("Wrong password for a download", request.user, run, ip=_ip(request))
        messages.error(request, f"That is not the sign-in password for {request.user.get_username()}. Enter the "
                                "password you log in to the ERP with, not the backup passphrase. Nothing was "
                                "downloaded.")
        return _back()
    cache.delete(key)
    files = storage.get_storage()
    if not run.downloadable or not files.exists(run.file_name):
        messages.error(request, "That backup file is no longer available.")
        return _back()
    try:
        handle = files.open(run.file_name, "rb")
    except OSError:
        raise Http404
    services.record("Downloaded a backup", request.user, run, ip=_ip(request))
    response = FileResponse(handle, as_attachment=True, filename=os.path.basename(run.file_name),
                            content_type="application/octet-stream")
    response["X-Content-Type-Options"] = "nosniff"
    return response


@superuser_only
@require_POST
def restore_test(request, pk):
    run = get_object_or_404(BackupRun, pk=pk)
    try:
        restoretest.request(run, request.user, ip=_ip(request))
    except services.BackupRefused as refused:
        messages.error(request, str(refused))
    else:
        messages.success(request, f"Restore test of backup {run.pk} started. Saving is not paused.")
    return _back()


@superuser_only
@require_POST
def cancel_restore_test(request):
    if restoretest.cancel(request.user, _ip(request)):
        messages.success(request, "The restore test was cancelled.")
    else:
        messages.info(request, "No restore test is running.")
    return _back()


@superuser_only
@require_GET
def restore_status(request):
    """What the page asks while a test runs, to show how far it has got."""
    restoretest.reap()
    test = RestoreTest.objects.filter(status__in=RestoreTest.UNFINISHED).first()
    return JsonResponse({"active": test.pk if test else None,
                         "step": (test.step or test.get_status_display()) if test else ""})


@never_cache
@require_GET
def status(request):
    """What every page's notice asks. It is called without cookies, so that asking does not keep an idle
    sign-in alive, and it says nothing beyond whether entries are paused."""
    services.reap()
    state = pause.current()
    now = timezone.now()
    phase = state.phase
    data = {"phase": phase, "kept": bool(state.kept) and phase != pause.IDLE, "run": state.run_id,
            "starts_in": None, "message": "", "last": None}
    if phase == pause.WARNING:
        data["starts_in"] = max(0, int((state.starts_at - now).total_seconds()))
    elif phase != pause.IDLE:
        data["message"] = state.message
    last = (BackupRun.objects.exclude(status__in=BackupRun.UNFINISHED)
            .filter(finished_at__gte=now - timezone.timedelta(seconds=OUTCOME_SECONDS))
            .order_by("-finished_at").first())
    if last:
        data["last"] = {"id": last.pk, "status": last.status}
    return JsonResponse(data)
