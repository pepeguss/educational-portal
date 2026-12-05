from django import forms
from django.contrib.auth.forms import UsernameField
from django.contrib.auth.password_validation import validate_password

from .models import User


class AccountCreationForm(forms.ModelForm):
    password = forms.CharField(label='Пароль', strip=False, max_length=128)

    class Meta:
        model = User
        fields = ['full_name', 'username']
        field_classes = {'username': UsernameField}
        labels = {'username': 'Логин'}
        error_messages = {'username': {'unique': 'Этот логин уже занят.'}}

    def clean_full_name(self):
        return self.clean_single_line('full_name')

    def clean_password(self):
        return self.clean_single_line('password')

    def clean_single_line(self, field):
        value = self.cleaned_data[field]
        if not value and not self.fields[field].required:
            return value
        if not value.strip() or any(ord(char) < 32 or char in '\ufffe\uffff' for char in value):
            raise forms.ValidationError('Введите непустое значение в одну строку без управляющих символов.')
        return value

    def _post_clean(self):
        super()._post_clean()
        if password := self.cleaned_data.get('password'):
            try:
                validate_password(password, self.instance)
            except forms.ValidationError as error:
                self.add_error('password', error)


class AccountEditForm(AccountCreationForm):
    password = forms.CharField(
        label='Новый пароль',
        required=False,
        strip=False,
        max_length=128,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        help_text='Оставьте поле пустым, чтобы сохранить текущий пароль.',
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Older accounts, including superusers created from the command line, may have no name.
        self.fields['full_name'].required = bool(self.instance.full_name)
        self.fields['username'].widget.attrs.update({'autocapitalize': 'off', 'spellcheck': 'false'})
        for field in self.fields.values():
            field.widget.attrs['class'] = (
                'mt-1 w-full px-3 py-2 border border-gray-200 rounded-lg '
                'focus:ring-2 focus:ring-amber-500 outline-none'
            )
