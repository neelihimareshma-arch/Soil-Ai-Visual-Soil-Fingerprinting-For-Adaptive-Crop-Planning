from django import forms


SOIL_CHOICES = [
    ("Alluvial", "Alluvial Soil"),
    ("Black", "Black Soil"),
    ("Clay", "Clay Soil"),
    ("Loamy", "Loamy Soil"),
    ("Red", "Red Soil"),
    ("Sandy", "Sandy Soil"),
]


class ManualPredictionForm(forms.Form):
    soil_type = forms.ChoiceField(choices=SOIL_CHOICES, widget=forms.Select(attrs={"class": "form-select"}))
    nitrogen = forms.FloatField(
        label="Nitrogen (N kg/ha)", min_value=0, max_value=300, initial=85,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.1"}),
    )
    phosphorus = forms.FloatField(
        label="Phosphorus (P kg/ha)", min_value=0, max_value=300, initial=45,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.1"}),
    )
    potassium = forms.FloatField(
        label="Potassium (K kg/ha)", min_value=0, max_value=300, initial=48,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.1"}),
    )
    ph = forms.FloatField(
        label="Soil pH", min_value=3.0, max_value=10.5, initial=6.5,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.1"}),
    )
    rainfall = forms.FloatField(
        label="Rainfall (mm)", min_value=0, max_value=1000, initial=110,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.1"}),
    )
    temperature = forms.FloatField(
        label="Temperature (C)", min_value=-5, max_value=55, initial=26,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.1"}),
    )
