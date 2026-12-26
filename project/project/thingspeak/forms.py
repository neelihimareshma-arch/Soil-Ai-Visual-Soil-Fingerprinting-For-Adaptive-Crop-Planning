from django import forms
from accounts.models import User
from .models import ThingSpeakChannel
from .rules import DEFAULT_FIELD_MAPPING, SENSOR_FIELDS


class ThingSpeakChannelForm(forms.ModelForm):
    METRIC_CHOICES = [("", "-- Unused --")] + SENSOR_FIELDS

    read_api_key = forms.CharField(
        label="Read API Key (private channels)",
        max_length=64,
        required=False,
        widget=forms.PasswordInput(
            attrs={"class": "form-control", "placeholder": "Leave blank for public channel or keep existing key"},
            render_value=False,
        ),
    )
    field1 = forms.ChoiceField(label="Field 1", choices=METRIC_CHOICES, initial="soil_moisture", required=False)
    field2 = forms.ChoiceField(label="Field 2", choices=METRIC_CHOICES, initial="temperature", required=False)
    field3 = forms.ChoiceField(label="Field 3", choices=METRIC_CHOICES, initial="humidity", required=False)
    field4 = forms.ChoiceField(label="Field 4", choices=METRIC_CHOICES, initial="ph", required=False)
    field5 = forms.ChoiceField(label="Field 5", choices=METRIC_CHOICES, initial="N", required=False)
    field6 = forms.ChoiceField(label="Field 6", choices=METRIC_CHOICES, initial="P", required=False)
    field7 = forms.ChoiceField(label="Field 7", choices=METRIC_CHOICES, initial="K", required=False)
    field8 = forms.ChoiceField(label="Field 8", choices=METRIC_CHOICES, initial="rainfall", required=False)

    class Meta:
        model = ThingSpeakChannel
        fields = ("name", "channel_id", "owner", "is_shared_default", "is_active", "offline_after_minutes")
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control", "placeholder": "e.g. Plot A Moisture & NPK Node"}),
            "channel_id": forms.TextInput(attrs={"class": "form-control", "placeholder": "Numeric ThingSpeak Channel ID"}),
            "owner": forms.Select(attrs={"class": "form-select"}),
            "is_shared_default": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "is_active": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "offline_after_minutes": forms.NumberInput(attrs={"class": "form-control", "min": 1, "max": 1440}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["owner"].queryset = User.objects.filter(role=User.Role.FARMER).order_by("username")
        self.fields["owner"].empty_label = "-- Shared / Unassigned --"
        for idx in range(1, 9):
            fk = f"field{idx}"
            self.fields[fk].widget.attrs["class"] = "form-select form-select-sm"
            if self.instance and self.instance.pk and isinstance(self.instance.field_mapping, dict):
                self.fields[fk].initial = self.instance.field_mapping.get(fk, DEFAULT_FIELD_MAPPING.get(fk, ""))

    def clean_channel_id(self):
        cid = (self.cleaned_data.get("channel_id") or "").strip()
        if not cid.isdigit():
            raise forms.ValidationError("ThingSpeak Channel ID must be numeric.")
        return cid

    def save(self, commit=True):
        inst = super().save(commit=False)
        new_key = (self.cleaned_data.get("read_api_key") or "").strip()
        if new_key:
            inst.read_api_key = new_key
        elif not inst.pk:
            inst.read_api_key = ""

        mapping = {}
        for idx in range(1, 9):
            fk = f"field{idx}"
            mapping[fk] = self.cleaned_data.get(fk) or ""
        inst.field_mapping = mapping
        if commit:
            inst.save()
        return inst
