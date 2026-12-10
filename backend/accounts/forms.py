
import re
from django import forms
from pymongo.errors import PyMongoError

from config.database import colleges_collection


class RegistrationForm(forms.Form):

    full_name = forms.CharField(
        max_length=100,
        min_length=3,
        widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "name"}),
    )

    email = forms.EmailField(widget=forms.EmailInput(attrs={"class": "form-control", "autocomplete": "email"}))

    mobile = forms.CharField(
        max_length=13,
        min_length=10,
        widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "tel", "inputmode": "tel"}),
    )

    college_id = forms.ChoiceField(
        choices=[("", "Select Your College")],
        label="Select Your College",
        required=True,
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    password = forms.CharField(
        min_length=8,
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "new-password"})
    )

    confirm_password = forms.CharField(
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "new-password"})
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.colleges_available = True
        try:
            colleges = colleges_collection.find({"is_active": True}).sort("name", 1)
            choices = [(str(college["_id"]), college["name"]) for college in colleges]
        except PyMongoError:
            self.colleges_available = False
            choices = []
        self.fields["college_id"].choices = [("", "Select Your College")] + choices

    def clean_full_name(self):
        name = self.cleaned_data["full_name"].strip()

        if not re.fullmatch(r"[A-Za-z ]+", name):
            raise forms.ValidationError(
                "Name should contain only letters and spaces."
            )

        return name

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()
    def clean_mobile(self):
        mobile = self.cleaned_data["mobile"].strip()

        if not re.fullmatch(r"(?:\+91)?[6-9]\d{9}", mobile):
            raise forms.ValidationError(
                "Enter a valid Indian mobile number."
            )

        return mobile

    def clean_college_id(self):
        value = self.cleaned_data["college_id"]
        if not self.colleges_available:
            raise forms.ValidationError("Colleges are temporarily unavailable. Please try again shortly.")
        return value

    def clean(self):
        cleaned_data = super().clean()

        password = cleaned_data.get("password")
        confirm_password = cleaned_data.get("confirm_password")

        if password and confirm_password and password != confirm_password:
            self.add_error(
                "confirm_password",
                "Passwords do not match."
            )

        return cleaned_data


class LoginForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={"class": "form-control", "autocomplete": "email"}))
    password = forms.CharField(widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "current-password"}))

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()
