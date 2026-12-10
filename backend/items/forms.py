from decimal import Decimal

from django import forms
from PIL import Image, UnidentifiedImageError


class ItemForm(forms.Form):
    name = forms.CharField(max_length=120, min_length=2, widget=forms.TextInput(attrs={"class": "form-control"}))
    category = forms.CharField(max_length=60, widget=forms.TextInput(attrs={"class": "form-control"}))
    condition = forms.ChoiceField(choices=[("new", "New"), ("like_new", "Like new"), ("good", "Good"), ("fair", "Fair")], widget=forms.Select(attrs={"class": "form-select"}))
    description = forms.CharField(max_length=2000, widget=forms.Textarea(attrs={"class": "form-control", "rows": 4}))
    lending_price = forms.DecimalField(required=False, min_value=Decimal("0"), max_value=Decimal("99999.99"), decimal_places=2, widget=forms.NumberInput(attrs={"class": "form-control", "min": "0", "step": "0.01"}))
    image = forms.ImageField(required=False, widget=forms.ClearableFileInput(attrs={"class": "form-control", "accept": "image/jpeg,image/png,image/webp"}))
    available = forms.BooleanField(required=False, initial=True, widget=forms.CheckboxInput(attrs={"class": "form-check-input"}))

    def clean_image(self):
        image = self.cleaned_data.get("image")
        if not image:
            return None
        if image.name.rsplit(".", 1)[-1].lower() not in {"jpg", "jpeg", "png", "webp"}:
            raise forms.ValidationError("Use a JPEG, PNG, or WebP image.")
        if image.size > 5 * 1024 * 1024:
            raise forms.ValidationError("Images must be 5 MB or smaller.")
        try:
            image.seek(0)
            with Image.open(image) as opened:
                if opened.format not in {"JPEG", "PNG", "WEBP"}:
                    raise forms.ValidationError("The uploaded file is not a supported image.")
                if opened.width > 6000 or opened.height > 6000:
                    raise forms.ValidationError("Image dimensions must not exceed 6000 by 6000 pixels.")
                opened.verify()
            image.seek(0)
            with Image.open(image) as opened:
                opened.load()
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
            raise forms.ValidationError("The uploaded image could not be decoded.")
        finally:
            image.seek(0)
        return image
