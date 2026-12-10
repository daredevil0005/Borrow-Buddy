from django import forms
from django.utils import timezone


class BorrowRequestForm(forms.Form):
    requested_start_date = forms.DateField(widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}))
    expected_return_date = forms.DateField(widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}))
    message = forms.CharField(required=False, max_length=1000, widget=forms.Textarea(attrs={"class": "form-control", "rows": 4}))

    def clean(self):
        data = super().clean()
        start = data.get("requested_start_date")
        end = data.get("expected_return_date")
        if start and end and end <= start:
            self.add_error("expected_return_date", "Return date must be after the start date.")
        if start and start < timezone.localdate():
            self.add_error("requested_start_date", "Start date cannot be in the past.")
        return data
