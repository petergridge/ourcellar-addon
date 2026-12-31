from django.db.models import Q
from django import forms
from django.utils import timezone
import django_filters
import cellar.models
import itertools
import re

class ProductFilter(django_filters.FilterSet):
    class Meta:
        model = cellar.models.Product
        exclude = ()

        
class ProductFilterEx(django_filters.FilterSet):
    ex = django_filters.CharFilter(label='', method='filter_ex')
    search_fields = [
        'name', 'year', 'vinyard', 'csr__country', 'csr__state', 'csr__region',
        'style__name', 'style__description',
    ]

    def filter_ex(self, qs, name, value):
        if value:
            q_parts = value.split()
            
            q_totals = Q()
            
            combinatorics = itertools.product([True, False], repeat=len(q_parts) - 1)
            possibilities = []
            for combination in combinatorics:
                i = 0
                one_such_combination = [q_parts[i]]
                for slab in combination:
                    i += 1
                    if not slab: # there is a join
                        one_such_combination[-1] += ' ' + q_parts[i]
                    else:
                        one_such_combination += [q_parts[i]]
                possibilities.append(one_such_combination)

            for p in possibilities:
                list1=self.search_fields
                list2=p
                perms = [zip(x,list2) for x in itertools.permutations(list1,len(list2))]
            
                for perm in perms:
                    q_part = Q()
                    for p in perm:
                        term = Q(**{p[0]+'__icontains': p[1]})
                        alternative = re.sub(r'\bdesert\b', 'dessert', p[1], flags=re.IGNORECASE)
                        if alternative != p[1]:
                            term |= Q(**{p[0]+'__icontains': alternative})
                        q_part = q_part & term
                    q_totals = q_totals | q_part

            qs = qs.filter(q_totals)
            
        return qs
        
    class Meta:
        model = cellar.models.Product
        fields = ['ex']


class IntegerFilter(django_filters.NumberFilter):
    field_class = forms.IntegerField


class ProductResearchForm(forms.Form):
    def clean(self):
        cleaned_data = super().clean()
        start = cleaned_data.get('drinking_window_start')
        end = cleaned_data.get('drinking_window_end')
        if start is not None and end is not None and end < start:
            self.add_error('drinking_window_end', 'End year cannot be earlier than start year.')
        return cleaned_data


class ProductResearchFilter(ProductFilterEx):
    research = django_filters.CharFilter(
        label='Research text', method='filter_research', max_length=200,
        widget=forms.TextInput(attrs={'class': 'form-control', 'form': 'product-search-form', 'placeholder': 'Tasting, serving, ratings, or notes'}),
    )
    drinking_window_start = IntegerFilter(
        label='Drinking window start', method='filter_drinking_window_start', min_value=1000, max_value=9999,
        widget=forms.NumberInput(attrs={'class': 'form-control', 'form': 'product-search-form', 'placeholder': 'e.g. 2025', 'inputmode': 'numeric'}),
    )
    drinking_window_end = IntegerFilter(
        label='Drinking window end', method='filter_drinking_window_end', min_value=1000, max_value=9999,
        widget=forms.NumberInput(attrs={'class': 'form-control', 'form': 'product-search-form', 'placeholder': 'e.g. 2035', 'inputmode': 'numeric'}),
    )
    drinkable_now = django_filters.BooleanFilter(
        label='Drinkable now', method='filter_drinkable_now',
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input', 'form': 'product-search-form'}),
    )

    def filter_research(self, queryset, name, value):
        matches = Q()
        for field in ('cellaring_notes', 'sensory_notes', 'serving_notes', 'ratings_notes', 'pricing_notes'):
            matches |= Q(**{f'{field}__icontains': value})
        return queryset.filter(matches)

    def filter_drinking_window_start(self, queryset, name, value):
        matching_ids = list(queryset.filter(drinking_window_end__gte=value).values_list('pk', flat=True))
        return queryset.filter(pk__in=matching_ids)

    def filter_drinking_window_end(self, queryset, name, value):
        matching_ids = list(queryset.filter(drinking_window_start__lte=value).values_list('pk', flat=True))
        return queryset.filter(pk__in=matching_ids)

    def filter_drinkable_now(self, queryset, name, value):
        if not value:
            return queryset
        current_year = timezone.localdate().year
        matching_ids = list(queryset.filter(drinking_window_start__lte=current_year, drinking_window_end__gte=current_year).values_list('pk', flat=True))
        matching_ids.extend(queryset.filter(drinking_window_start__lte=current_year, drinking_window_end__isnull=True).values_list('pk', flat=True))
        matching_ids.extend(queryset.filter(drinking_window_start__isnull=True, drinking_window_end__gte=current_year).values_list('pk', flat=True))
        matching_ids.extend(queryset.filter(drinking_window_start__isnull=True, drinking_window_end__isnull=True).values_list('pk', flat=True))
        return queryset.filter(pk__in=set(matching_ids))

    class Meta(ProductFilterEx.Meta):
        form = ProductResearchForm
        fields = ['ex', 'research', 'drinking_window_start', 'drinking_window_end', 'drinkable_now']

# class PurchaseFilter(django_filters.FilterSet):
#     class Meta:
#         #model = cellar.models.Purchase
#         fields = {"name": ["exact", "contains"], "year": ["exact"]}



class PurchaseFilterEx(django_filters.FilterSet):
    ex = django_filters.CharFilter(label='', method='filter_ex')

    search_fields = ['purchased_on',
                     'product__name', 
                     'product__year',
                     'purchase_price', 
                     'purchased_by', 
                     'volume', ]

    def filter_ex(self, qs, name, value):
        if value:
            q_parts = value.split()
            
            q_totals = Q()
            
            combinatorics = itertools.product([True, False], repeat=len(q_parts) - 1)
            possibilities = []
            for combination in combinatorics:
                i = 0
                one_such_combination = [q_parts[i]]
                for slab in combination:
                    i += 1
                    if not slab: # there is a join
                        one_such_combination[-1] += ' ' + q_parts[i]
                    else:
                        one_such_combination += [q_parts[i]]
                possibilities.append(one_such_combination)

            for p in possibilities:
                list1=self.search_fields
                list2=p
                perms = [zip(x,list2) for x in itertools.permutations(list1,len(list2))]
            
                for perm in perms:
                    q_part = Q()
                    for p in perm:
                        q_part = q_part & Q(**{p[0]+'__icontains': p[1]})
                    q_totals = q_totals | q_part

            qs = qs.filter(q_totals)
            
        return qs
        
    class Meta:
        model = cellar.models.Purchase
        fields = ['ex']

class CSRFilterEx(django_filters.FilterSet):
    ex = django_filters.CharFilter(label='', method='filter_ex')

    search_fields = ['country',
                     'state', 
                     'region', ]

    def filter_ex(self, qs, name, value):
        if value:
            q_parts = value.split()
            
            q_totals = Q()
            
            combinatorics = itertools.product([True, False], repeat=len(q_parts) - 1)
            possibilities = []
            for combination in combinatorics:
                i = 0
                one_such_combination = [q_parts[i]]
                for slab in combination:
                    i += 1
                    if not slab: # there is a join
                        one_such_combination[-1] += ' ' + q_parts[i]
                    else:
                        one_such_combination += [q_parts[i]]
                possibilities.append(one_such_combination)

            for p in possibilities:
                list1=self.search_fields
                list2=p
                perms = [zip(x,list2) for x in itertools.permutations(list1,len(list2))]
            
                for perm in perms:
                    q_part = Q()
                    for p in perm:
                        q_part = q_part & Q(**{p[0]+'__icontains': p[1]})
                    q_totals = q_totals | q_part

            qs = qs.filter(q_totals)
            
        return qs
        
    class Meta:
        model = cellar.models.CountryStateRegion
        fields = ['ex']

