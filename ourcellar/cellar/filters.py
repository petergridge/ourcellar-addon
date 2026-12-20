from django.db.models import Q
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

