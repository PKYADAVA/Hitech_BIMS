from django import forms

from databackup.models import BackupSettings


class BackupSettingsForm(forms.ModelForm):
    class Meta:
        model = BackupSettings
        fields = ["nightly_enabled", "nightly_time", "warning_minutes", "max_minutes", "retention_days"]
        widgets = {"nightly_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            box = isinstance(field.widget, forms.CheckboxInput)
            field.widget.attrs["class"] = "form-check-input" if box else "form-control"
