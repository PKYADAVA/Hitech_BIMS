"""Attachments on Layer records, working as they do on the other modules' registers.

A register shows a thumbnail and a count in an Attachments column, a paperclip uploads (several files with a
caption; browse, paste or drag and drop), and one address per record lists (GET), uploads (POST) and removes
(DELETE ?attachment=<id>) them. Uploading takes the tab's Add right and removing takes its Edit right.

Two things are stricter than elsewhere: only pictures and PDFs up to 10 MB are accepted (a web page uploaded as
an "attachment" would otherwise be served back from the ERP's own address), and a record outside the user's
units is not found at all.

A "store" is where one record's files live. Documents use ``LayerAttachment``. A farm already had photographs
and documents of its own, so its store reads and writes those and nothing is kept twice.
"""
import os

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from layer.models import LayerAttachment, LayerFarmDocument

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".webp")
EXTENSIONS = IMAGE_EXTENSIONS + (".pdf",)
MAX_BYTES = 10 * 1024 * 1024
MAX_FILES = 20
ACCEPT = "image/*,application/pdf"


def extension(name):
    return os.path.splitext(name or "")[1].lower()


def is_image(name):
    return extension(name) in IMAGE_EXTENSIONS


def check(upload):
    """Why ``upload`` cannot be attached, or ``""``. The contents are checked, not just the name."""
    ext = extension(upload.name)
    if ext not in EXTENSIONS:
        return "only pictures (JPG, PNG, GIF, WEBP) and PDF files are accepted."
    if upload.size > MAX_BYTES:
        return "larger than 10 MB."
    try:
        if ext == ".pdf":
            if b"%PDF" not in upload.read(1024):
                return "this is not a PDF file."
        else:
            Image.open(upload).verify()
    except Exception:                                     # a broken or disguised file, however Pillow says so
        return "this is not a readable picture."
    finally:
        upload.seek(0)
    return ""


def _stamp(when):
    return timezone.localtime(when).strftime("%d-%b-%Y %H:%M")


def _by(user):
    return user.get_username() if user else ""


def _entry(ident, url, name, caption, user, when):
    return {"id": ident, "url": url, "name": name, "caption": caption, "uploaded_by": _by(user),
            "uploaded_at": _stamp(when), "image": is_image(name)}


def _remove_file(field_file):
    """Take the stored file away with its row. A file already missing is no reason to keep the row."""
    try:
        field_file.delete(save=False)
    except OSError:
        pass


# ==========================================================================
# documents
# ==========================================================================
def entry(a):
    return _entry(str(a.pk), a.file.url, a.name, a.caption, a.uploaded_by, a.uploaded_at)


def by_object(objs):
    """``{object pk: [entries]}`` for records of one kind, in one query (for a register's column)."""
    objs = list(objs)
    if not objs:
        return {}
    out = {}
    for a in (LayerAttachment.objects.for_model(type(objs[0])).filter(object_id__in=[o.pk for o in objs])
              .select_related("uploaded_by")):
        out.setdefault(a.object_id, []).append(entry(a))
    return out


class DocumentStore:
    add_right, remove_right = "add", "edit"
    kinds = None                                          # nothing to ask when uploading

    def __init__(self, obj):
        self.obj = obj

    def items(self):
        return [entry(a) for a in self.obj.attachments.select_related("uploaded_by")]

    def add(self, upload, caption, user, kind=""):
        problem = check(upload)
        if problem:
            raise ValidationError(problem)
        LayerAttachment.objects.create(content_object=self.obj, file=upload, caption=caption[:150], uploaded_by=user)

    def remove(self, ident):
        row = self.obj.attachments.filter(pk=ident).first() if str(ident).isdigit() else None
        if row is None:
            return False
        _remove_file(row.file)
        row.delete()
        return True


# ==========================================================================
# farms: their own photographs and documents
# ==========================================================================
PHOTO = "photo"


class FarmStore:
    """Photographs are public pictures of the place; documents are private papers. The uploader says which, and
    anything not called a photograph is kept as a private document - a scanned lease is also a picture."""
    add_right, remove_right = "edit", "edit"              # as on the farm's own page
    kinds = [(k, label) for k, label in LayerFarmDocument.DOC_TYPES] + [(PHOTO, "Photograph (of the place)")]
    default_kind = "other"

    def __init__(self, farm, for_api=False):
        self.farm, self.for_api = farm, for_api

    def _document(self, d):
        # The web hands a document out through a view that checks the farm. A phone signs in with a token that
        # view does not read, so it gets the storage address (signed and short-lived on Spaces).
        url = d.file.url if self.for_api else reverse("layer_farm_document_download", args=[self.farm.pk, d.pk])
        words = [d.get_doc_type_display(), d.title]
        if d.valid_until:
            words.append(f"{'expired' if d.expired else 'valid until'} {d.valid_until:%d-%b-%Y}")
        return _entry(f"d{d.pk}", url, os.path.basename(d.file.name), " - ".join(words), d.uploaded_by,
                      d.uploaded_at)

    def _photo(self, p):
        return _entry(f"p{p.pk}", p.image.url, os.path.basename(p.image.name), p.caption, p.uploaded_by,
                      p.uploaded_at)

    def items(self):
        # .all() so that a register which prefetched them asks nothing more
        return [self._photo(p) for p in self.farm.photos.all()] + [self._document(d) for d in self.farm.documents.all()]

    def add(self, upload, caption, user, kind=""):
        from layer.forms import LayerFarmDocumentForm, LayerFarmPhotoForm

        kind = kind if kind in dict(self.kinds) else self.default_kind
        if kind == PHOTO:
            form = LayerFarmPhotoForm({"caption": caption[:120]}, {"image": upload})
        else:
            title = (caption or os.path.splitext(os.path.basename(upload.name))[0])[:150]
            form = LayerFarmDocumentForm({"doc_type": kind, "title": title}, {"file": upload})
        if not form.is_valid():
            raise ValidationError([e for errs in form.errors.values() for e in errs])
        row = form.save(commit=False)
        row.farm, row.uploaded_by = self.farm, user
        row.save()

    def remove(self, ident):
        ident = str(ident)
        rows = {"p": self.farm.photos, "d": self.farm.documents}.get(ident[:1])
        row = rows.filter(pk=ident[1:]).first() if rows is not None and ident[1:].isdigit() else None
        if row is None:
            return False
        _remove_file(row.image if ident.startswith("p") else row.file)
        row.delete()
        return True


# ==========================================================================
# uploading
# ==========================================================================
def add_files(store, uploads, caption, user, kind=""):
    """Attach every acceptable file. Returns ``(number saved, [why each other one was not])``."""
    saved, refused = 0, []
    if len(uploads) > MAX_FILES:
        refused.append(f"At most {MAX_FILES} files at a time; the rest were left out.")
    for upload in uploads[:MAX_FILES]:
        try:
            store.add(upload, (caption or "").strip(), user, kind)
            saved += 1
        except ValidationError as e:
            refused.append(f"{upload.name}: {' '.join(e.messages)}")
    return saved, refused


def attach_from_form(request, obj, tab):
    """File what was picked in an entry form's Attachments box, once the entry itself has been saved.

    A file that cannot be accepted never loses the entry: it is saved, and the page says which file was left out.
    Returns the number attached."""
    from user.access import user_can

    uploads = request.FILES.getlist("attachments")
    if not uploads:
        return 0
    if not user_can(request.user, tab, "add"):
        messages.warning(request, "The files were not attached: you do not have the Add right on this tab.")
        return 0
    saved, refused = add_files(DocumentStore(obj), uploads, request.POST.get("attachment_caption", ""),
                               request.user)
    for why in refused:
        messages.warning(request, f"Not attached - {why}")
    if saved:
        messages.success(request, f"{saved} file(s) attached.")
    return saved


def respond(request, store, tab):
    """The one address behind a record's attachments: GET lists, POST uploads, DELETE removes."""
    from user.access import user_can

    if request.method == "GET":
        if not user_can(request.user, tab, "view"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        return JsonResponse(store.items(), safe=False)
    if request.method == "POST":
        if not user_can(request.user, tab, store.add_right):
            return JsonResponse({"error": "Not permitted."}, status=403)
        uploads = request.FILES.getlist("files")
        if not uploads:
            return JsonResponse({"error": "Choose at least one file."}, status=400)
        saved, refused = add_files(store, uploads, request.POST.get("caption", ""), request.user,
                                   request.POST.get("kind", ""))
        if not saved:
            return JsonResponse({"error": " ".join(refused), "refused": refused}, status=400)
        # the page reloads to show the new thumbnails, so the outcome is left for it to show
        messages.success(request, f"{saved} file(s) uploaded.")
        for why in refused:
            messages.warning(request, f"Not attached - {why}")
        return JsonResponse({"message": f"{saved} file(s) uploaded.", "refused": refused}, status=201)
    if request.method == "DELETE":
        if not user_can(request.user, tab, store.remove_right):
            return JsonResponse({"error": "Not permitted."}, status=403)
        if not store.remove(request.GET.get("attachment", "")):
            return JsonResponse({"error": "That attachment is not on this record."}, status=404)
        messages.success(request, "Attachment deleted.")
        return JsonResponse({"message": "Attachment deleted."})
    return JsonResponse({"error": "Unsupported method."}, status=405)


def document_view(key):
    """The web address for one document type's attachments."""
    @login_required
    def view(request, pk):
        from django.shortcuts import get_object_or_404

        from layer import views

        cfg = views.DOCS[key]
        obj = get_object_or_404(views.doc_queryset(cfg, request.user, change=request.method != "GET"), pk=pk)
        return respond(request, DocumentStore(obj), cfg["tab"])

    return view


@login_required
def farm_view(request, pk):
    from django.shortcuts import get_object_or_404

    from layer.forms import scoped_farms

    farm = get_object_or_404(scoped_farms(request.user), pk=pk)
    return respond(request, FarmStore(farm), "layer_farm_list")
