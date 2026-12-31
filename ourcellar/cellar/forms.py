from django import forms
#from django.forms.models import ModelChoiceIterator
from cellar import models 
from cellar.wled import WLEDConfigurationError, validate_wled_address
from django.contrib.auth.models import User, Group
from django.forms.widgets import TextInput
#from django.core.validators import MinValueValidator, MaxValueValidator
from django_select2 import forms as s2forms
from django.db.models import Count, Q
#from django.db import models as dmodels
#from django.template import loader
from django.utils.safestring import mark_safe


def normalize_vintage(value):
    if value is None:
        return None
    text = str(value).strip()
    if text.upper().replace(' ', '') in {'NV', 'N/V', 'NO VINTAGE'}:
        return 'NV'
    try:
        year = int(text)
    except (TypeError, ValueError):
        return None
    if 1950 <= year <= 2100:
        return str(year)
    return None


class DateInput(forms.DateInput):
    input_type = 'date'

class UserForm(forms.Form):
    email = forms.EmailField(label="email", max_length=100,required=True,widget=forms.TextInput(attrs={"class":"p-1 form-control"}))
    firstname = forms.CharField(label="First name", max_length=100,required=True,widget=forms.TextInput(attrs={"class":"p-1 form-control"}))
    lastname = forms.CharField(label="Last name", max_length=100,required=True,widget=forms.TextInput(attrs={"class":"p-1 form-control"}))
    role = forms.ChoiceField(label="Role", required=True,widget=forms.Select(attrs={"class":"form-select"}), choices=(('Cellar_Admin','Cellar Admin'),
                                ('Cellar_User','Cellar User'),
                                ('Cellar_Guest','Cellar Guest')))
    class Meta:
       widgets = {
            'email': forms.TextInput(attrs={"class":"p-1 form-control"}),
            'firstname': forms.TextInput(attrs={"class":"p-1 form-control"}),
            'lastname': forms.TextInput(attrs={"class":"p-1 form-control"}),
            'role': forms.Select(attrs={"class":"p-1 form-control"}),
        }
       

class Cellar_Form(forms.ModelForm):
    class Meta:
        model = models.Cellar
        fields=[
            'name',
            'description',
            'owner',
        ]
        widgets = {
            'name': forms.TextInput(attrs={"class":"p-1 form-control"}),
            'description': forms.TextInput(attrs={"class":"p-1 form-control"}),
            'owner': forms.Select(attrs={"class":"p-1 form-control"}),
        }

class Cellar_Update_Form(forms.ModelForm):
    class Meta:
        model = models.Cellar
        fields=[
            'description',
            'owner',
            'name',
        ]
        widgets = {
            'name': forms.HiddenInput(),
            'description': forms.HiddenInput(),
            'owner': forms.Select(attrs={"class":"p-1 form-control"}),
        }

class CellarUser_Form(forms.ModelForm):
    class Meta:
        model = models.CellarUser
        fields=[
            'cellar',
            'user',
            'role',
        ]
        widgets = {
            'cellar': forms.HiddenInput(),
            'user': forms.Select(attrs={"class":"p-1 form-control"}),
            'role': forms.Select(attrs={"class":"p-1 form-control"}),
        }

    def __init__(self, *args, **kwargs):
        super(CellarUser_Form, self).__init__(*args, **kwargs)
        if self.instance:
            self.fields['role'].queryset = Group.objects.filter(name__in=('Cellar_User','Cellar_Admin','Cellar_Guest'))
        if self.instance:
            self.fields['user'].queryset = User.objects.exclude(username='ADMIN')

class CellarUser_Update_Form(forms.ModelForm):
    error_css_class = "form-control is-invalid"
    class Meta:
        model = models.CellarUser
        fields=[
            'cellar',
            'user',
            'role',
        ]
        widgets = {
            'cellar': forms.HiddenInput(),
            'user': forms.HiddenInput(),
            'role': forms.Select(attrs={"class":"form-select"}),
        }

    def __init__(self, *args, request=None, **kwargs):
        super(CellarUser_Update_Form, self).__init__(*args, **kwargs)
        if self.instance:
            self.fields['role'].queryset = Group.objects.filter(name__in=('Cellar_User','Cellar_Admin','Cellar_Guest'))
        if self.instance:
            self.fields['user'].queryset = User.objects.exclude(username='Admin')
        self.request = request  # perhaps you want to set the request in the Form

    def clean_role(self):
        cleaned_data = super().clean()
        role = self.cleaned_data['role']
        if cleaned_data['user'].username.lower() == self.request.session['owner'].lower():
            self.add_error("role", "User cannot update their own profile.")
        return role

class Rack_Form(forms.ModelForm):
    cellar = forms.ModelChoiceField(
        queryset=models.Cellar.objects.all(),
        required=False,
        widget=forms.HiddenInput(),
    )

    class Meta:
        model = models.Rack
        fields=[
            'name',
            'description',
            'cellar',
        ]
        widgets = {
            'name': forms.TextInput(),
            'description': forms.TextInput()
        }

class RackWLEDSettingsForm(forms.ModelForm):
    class Meta:
        model = models.RackWLEDSettings
        fields = ['enabled', 'address', 'x_segment', 'y_segment', 'x_start', 'y_start', 'x_step', 'y_step', 'leds_per_cell', 'brightness']
        labels = {
            'address': 'WLED controller IPv4 address',
            'x_segment': 'Column (X) segment ID',
            'y_segment': 'Row (Y) segment ID',
            'x_start': 'LED index for column 1',
            'y_start': 'LED index for row 1',
            'x_step': 'LED index step per column',
            'y_step': 'LED index step per row',
            'leds_per_cell': 'LEDs to light per cell on each axis',
        }
        help_texts = {
            'x_step': 'Use the LEDs per cell value for adjacent non-overlapping highlights. Use a negative value to reverse direction.',
            'y_step': 'Use the LEDs per cell value for adjacent non-overlapping highlights. Use a negative value to reverse direction.',
        }

    def clean_address(self):
        try:
            return validate_wled_address(self.cleaned_data['address'])
        except WLEDConfigurationError as exc:
            raise forms.ValidationError(str(exc)) from exc

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get('x_segment') is not None and cleaned_data.get('x_segment') == cleaned_data.get('y_segment'):
            self.add_error('y_segment', 'Choose a different segment for each axis.')
        for field in ('x_step', 'y_step'):
            if cleaned_data.get(field) == 0:
                self.add_error(field, 'The LED index step cannot be zero.')
        return cleaned_data


class Style_Form(forms.ModelForm):
    class Meta:
        model = models.Style
        fields=[
            'name',
            'description',
            'colour',
            'cellar',
        ]
        widgets = {
            'colour': TextInput(attrs={'type': 'color', "list":"colours"}),
            'cellar': forms.HiddenInput(),
            'name': forms.TextInput(),
            'description': forms.TextInput()
        }

class CSRWidget(s2forms.ModelSelect2Widget):
    search_fields = [
        "country__icontains",
        "state__icontains",
        "region__icontains",
    ]

class CSR_Form(forms.ModelForm):
    
    class Meta:
        model = models.CountryStateRegion
        fields=[
            'country',
            'state',
            'region',
            'cellar'
        ]
        widgets = {
            'cellar': forms.HiddenInput(),
            'country': forms.TextInput(attrs={"class":"p-1 form-control"}),
            'state': forms.TextInput(attrs={"class":"p-1 form-control"}),
            'region': forms.TextInput(attrs={"class":"p-1 form-control"}),
        }


PRODUCT_SOURCE_FIELDS = (
    'drinking_window_source', 'cellaring_notes_source', 'sensory_notes_source',
    'serving_notes_source', 'ratings_notes_source', 'pricing_notes_source',
)


class Product_Form(forms.ModelForm):

#    stock = forms.IntegerField(min_value=0, max_value=100,initial=0,widget=forms.NumberInput(attrs={"class":"p-1 form-control"}))
    current_value = forms.DecimalField(min_value=0, max_value=1000,decimal_places=2,initial=0,widget=forms.NumberInput(attrs={"class":"p-1 form-control"}))
    year = forms.CharField(max_length=10,initial='2020',widget=forms.TextInput(attrs={"class":"p-1 form-control","placeholder":"Year or NV"}))
    drinking_window_start = forms.IntegerField(required=False, min_value=1000, max_value=9999, widget=forms.NumberInput(attrs={"class":"p-1 form-control","inputmode":"numeric","placeholder":"Start year"}))
    drinking_window_end = forms.IntegerField(required=False, min_value=1000, max_value=9999, widget=forms.NumberInput(attrs={"class":"p-1 form-control","inputmode":"numeric","placeholder":"End year"}))

    def clean_year(self):
        value = self.cleaned_data['year'].strip()
        normalized = normalize_vintage(value)
        if normalized is None:
            raise forms.ValidationError('Enter a year from 1950 to 2100, or NV for no vintage.')
        return normalized

    def clean(self):
        cleaned_data = super().clean()
        start = cleaned_data.get('drinking_window_start')
        end = cleaned_data.get('drinking_window_end')
        if start is not None and end is not None and end < start:
            self.add_error('drinking_window_end', 'End year cannot be earlier than start year.')
        elif start is not None:
            cleaned_data['drinking_window'] = str(start) if end in (None, start) else f'{start}-{end}'
        elif end is not None:
            cleaned_data['drinking_window'] = str(end)
        return cleaned_data
   # producer_url = forms.CharChar(help_text='producer.com.au',widget=forms.TextInput(attrs={"class":"p-1 form-control"}))

    class Meta:
        model = models.Product
        fields = [
            'name',
            'year',
            'barcode',
            'bottle_volume_ml',
            'vinyard',
            'csr',
            'style',
            'current_value',
            'producer_url',
            'drinking_window',
            'drinking_window_start',
            'drinking_window_end',
            'drinking_window_source',
            'cellaring_notes',
            'cellaring_notes_source',
            'sensory_notes', 'sensory_notes_source',
            'serving_notes', 'serving_notes_source',
            'ratings_notes', 'ratings_notes_source',
            'pricing_notes', 'pricing_notes_source',
            'cellar',
        ]
        widgets = {
            'cellar': forms.HiddenInput(),
            'name': forms.TextInput(attrs={"class":"p-1 form-control"}),
            'barcode': forms.TextInput(attrs={"class":"p-1 form-control", "inputmode":"numeric", "autocomplete":"off"}),
            'bottle_volume_ml': forms.NumberInput(attrs={"class":"p-1 form-control", "min": 1, "max": 30000}),
            'vinyard': forms.TextInput(attrs={"class":"p-1 form-control"}),
            'producer_url': forms.TextInput(attrs={"class":"p-1 form-control",'placeholder': 'Search'}),
            'drinking_window': forms.HiddenInput(),
            'cellaring_notes': forms.Textarea(attrs={"class":"p-1 form-control", "rows": 3}),
            **{field: forms.HiddenInput() for field in PRODUCT_SOURCE_FIELDS},
            **{field: forms.Textarea(attrs={"class":"p-1 form-control", "rows": 2}) for field in (
                'sensory_notes', 'serving_notes', 'ratings_notes', 'pricing_notes',
            )},
            'current_value': forms.TextInput(attrs={"class":"p-1 form-control"}),
            'style': forms.Select(attrs={"class":"p-1 form-select"}),
            'csr': CSRWidget(attrs={"class":"p-1 form-control"}),
           
        }
    def __init__(self, *args, **kwargs):
        self._cellar = kwargs.pop('cellar',None)
        super().__init__(*args, **kwargs)

        if self.data.get('create_style') == 'on':
            self.fields['style'].required = False

        if self._cellar:
            if self.instance:
                self.fields['csr'].queryset = models.CountryStateRegion.objects.filter(Q(active=True, cellar_id=self._cellar)|Q(active=True, cellar_id=None))
            if self.instance:
                self.fields['style'].queryset = models.Style.objects.filter(Q(active=True, cellar_id=self._cellar)|Q(active=True, cellar_id=None))
        else:
            if self.instance:
                self.fields['csr'].queryset = models.CountryStateRegion.objects.filter(active=True)
            if self.instance:
                self.fields['style'].queryset = models.Style.objects.filter(active=True)

class Product_Update_Form(forms.ModelForm):

    drinking_window_start = forms.IntegerField(required=False, min_value=1000, max_value=9999, widget=forms.NumberInput(attrs={"class":"p-1 form-control","inputmode":"numeric","placeholder":"Start year"}))
    drinking_window_end = forms.IntegerField(required=False, min_value=1000, max_value=9999, widget=forms.NumberInput(attrs={"class":"p-1 form-control","inputmode":"numeric","placeholder":"End year"}))
    current_value = forms.DecimalField(min_value=0, max_value=1000,decimal_places=2,initial=0,widget=forms.NumberInput(attrs={"class":"p-1 form-control"}))
    year = forms.CharField(max_length=10,initial='2020',widget=forms.TextInput(attrs={"class":"p-1 form-control","placeholder":"Year or NV"}))

    def clean_year(self):
        value = self.cleaned_data['year'].strip()
        normalized = normalize_vintage(value)
        if normalized is None:
            raise forms.ValidationError('Enter a year from 1950 to 2100, or NV for no vintage.')
        return normalized

    def clean(self):
        cleaned_data = super().clean()
        start = cleaned_data.get('drinking_window_start')
        end = cleaned_data.get('drinking_window_end')
        if start is not None and end is not None and end < start:
            self.add_error('drinking_window_end', 'End year cannot be earlier than start year.')
        elif start is not None:
            cleaned_data['drinking_window'] = str(start) if end in (None, start) else f'{start}-{end}'
        elif end is not None:
            cleaned_data['drinking_window'] = str(end)
        for field in PRODUCT_SOURCE_FIELDS:
            if field not in self.data:
                cleaned_data[field] = getattr(self.instance, field)
        if 'barcode' not in self.data:
            cleaned_data['barcode'] = self.instance.barcode
        return cleaned_data

    class Meta:
        model = models.Product
        fields = [
            'name',
            'year',
            'barcode',
            'bottle_volume_ml',
            'vinyard',
            'csr',
            'style',
            'current_value',
            'producer_url',
            'drinking_window',
            'drinking_window_start',
            'drinking_window_end',
            'drinking_window_source',
            'cellaring_notes',
            'cellaring_notes_source',
            'sensory_notes', 'sensory_notes_source',
            'serving_notes', 'serving_notes_source',
            'ratings_notes', 'ratings_notes_source',
            'pricing_notes', 'pricing_notes_source',
            'cellar',
        ]
        widgets = {
            'cellar': forms.HiddenInput(),
            'name': forms.TextInput(attrs={"class":"p-1 form-control"}),
            'barcode': forms.TextInput(attrs={"class":"p-1 form-control", "inputmode":"numeric", "autocomplete":"off"}),
            'bottle_volume_ml': forms.NumberInput(attrs={"class":"p-1 form-control", "min": 1, "max": 30000}),
            'vinyard': forms.TextInput(attrs={"class":"p-1 form-control"}),
            'producer_url': forms.TextInput(attrs={"class":"p-1 form-control",'placeholder': 'example.com.au'}),
            'drinking_window': forms.HiddenInput(),
            'cellaring_notes': forms.Textarea(attrs={"class":"p-1 form-control", "rows": 3}),
            **{field: forms.HiddenInput() for field in PRODUCT_SOURCE_FIELDS},
            **{field: forms.Textarea(attrs={"class":"p-1 form-control", "rows": 2}) for field in (
                'sensory_notes', 'serving_notes', 'ratings_notes', 'pricing_notes',
            )},
            'current_value': forms.TextInput(attrs={"class":"p-1 form-control"}),
            'style': forms.Select(attrs={"class":"p-1 form-select"}),
            'csr': CSRWidget(attrs={"class":"p-1 form-control",'placeholder': 'Select Country, State, Region'}),
        }
    def __init__(self, *args, **kwargs):
        self._cellar = kwargs.pop('cellar',None)
        super().__init__(*args, **kwargs)

        if self._cellar:
            if self.instance:
                self.fields['csr'].queryset = models.CountryStateRegion.objects.filter(Q(active=True, cellar_id=self._cellar)|Q(active=True, cellar_id=None))
            if self.instance:
                self.fields['style'].queryset = models.Style.objects.filter(Q(active=True, cellar_id=self._cellar)|Q(active=True, cellar_id=None))
        else:
            if self.instance:
                self.fields['csr'].queryset = models.CountryStateRegion.objects.filter(active=True)
            if self.instance:
                self.fields['style'].queryset = models.Style.objects.filter(active=True)


class Purchase_Form(forms.ModelForm):

    class Meta:
        model = models.Purchase

        fields = [
            'cellar',
            'product', 
            'purchased_by', 
            'purchased_on', 
            'volume',
            'purchase_price', 
            ]
        widgets = {
            'product': forms.Select(attrs={"class":"p-1 form-control'"}),
            'purchased_on': DateInput(attrs={"class":"p-1 form-control"}),
            'purchased_by': forms.TextInput(attrs={"class":" p-1 form-control"}),
            'cellar': forms.HiddenInput(),
            'purchase_price':forms.NumberInput(attrs={"class":"p-1 form-control"}),
            'volume': forms.NumberInput(attrs={"class":"p-1 form-control"})
        }

    def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.fields["product"].disabled = True

class Purchase_Update_Form(forms.ModelForm):

    class Meta:
        model = models.Purchase

        fields = [
            'cellar',
            'product',
            'purchase_price', 
            'purchased_by', 
            'purchased_on', 
            'volume',]
        widgets = {
            'product': forms.Select(attrs={"class":"p-1 form-control'"}),
            'purchased_on': DateInput(attrs={"class":"p-1 form-control"}),
            'purchased_by': forms.TextInput(attrs={"class":"p-1 form-control"}),
            'cellar': forms.HiddenInput(),
            'purchase_price':forms.NumberInput(attrs={"class":"p-1 form-control"}),
            'volume': forms.NumberInput(attrs={"class":"p-1 form-control"})
        }
    def __init__(self, *args, **kwargs):
        super(Purchase_Update_Form, self).__init__(*args, **kwargs)
        self.fields['product'].disabled = True
        self.fields['volume'].required = True
        unracked = models.Inventory.objects.filter(
            purchase=self.instance, status=models.Inventory.UNRACKED,
        ).count() if self.instance.pk else 0
        self.fields['volume'].widget.attrs.update({
            'min': max(0, (self.instance.volume or 0) - unracked),
            'step': 1,
        })

    def clean_volume(self):
        return models.Purchase.valid_volume(
            self.instance.volume or 0, self.cleaned_data['volume'], self.instance.pk,
        )
    
class Request_Form(forms.ModelForm):
    class Meta:
        model = models.Request
        fields = [
            'requested_on', 
            ]


