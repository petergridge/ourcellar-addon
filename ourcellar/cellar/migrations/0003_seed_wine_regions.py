from django.db import migrations


WINE_REGIONS = {
    ('Australia', 'South Australia'): (
        'Adelaide Hills', 'Adelaide Plains', 'Barossa Valley', 'Clare Valley',
        'Coonawarra', 'Currency Creek', 'Eden Valley', 'Kangaroo Island',
        'Langhorne Creek', 'McLaren Vale', 'Mount Benson', 'Mount Gambier',
        'Padthaway', 'Riverland', 'Robe', 'Wrattonbully',
    ),
    ('Australia', 'Victoria'): (
        'Alpine Valleys', 'Beechworth', 'Bendigo', 'Geelong', 'Gippsland',
        'Glenrowan', 'Goulburn Valley', 'Grampians', 'Heathcote', 'Henty',
        'King Valley', 'Macedon Ranges', 'Mornington Peninsula', 'Murray Darling',
        'Pyrenees', 'Rutherglen', 'Strathbogie Ranges', 'Sunbury',
        'Upper Goulburn', 'Yarra Valley',
    ),
    ('Australia', 'New South Wales'): (
        'Cowra', 'Gundagai', 'Hilltops', 'Hunter Valley', 'Mudgee',
        'New England Australia', 'Orange', 'Perricoota', 'Riverina',
        'Shoalhaven Coast', 'Southern Highlands', 'Tumbarumba',
    ),
    ('Australia', 'Australian Capital Territory'): ('Canberra District',),
    ('Australia', 'Western Australia'): (
        'Blackwood Valley', 'Geographe', 'Great Southern', 'Manjimup',
        'Margaret River', 'Peel', 'Pemberton', 'Perth Hills', 'Swan Valley',
    ),
    ('Australia', 'Tasmania'): (
        'Coal River Valley', 'Derwent Valley', 'East Coast', 'Huon Valley',
        'North West Tasmania', 'Tamar Valley',
    ),
    ('Australia', 'Queensland'): ('Granite Belt', 'South Burnett'),
    ('New Zealand', 'South Island'): (
        'Canterbury', 'Central Otago', 'Marlborough', 'Nelson', 'North Canterbury',
        'Waitaki Valley',
    ),
    ('New Zealand', 'North Island'): (
        'Auckland', 'Gisborne', "Hawke's Bay", 'Martinborough', 'Wairarapa',
    ),
    ('France', 'Nouvelle-Aquitaine'): ('Bordeaux', 'Bergerac'),
    ('France', 'Bourgogne-Franche-Comte'): ('Burgundy', 'Chablis'),
    ('France', 'Grand Est'): ('Alsace', 'Champagne'),
    ('France', 'Auvergne-Rhone-Alpes'): ('Beaujolais', 'Northern Rhone'),
    ('France', 'Provence-Alpes-Cote d\'Azur'): ('Provence', 'Southern Rhone'),
    ('France', 'Pays de la Loire'): ('Loire Valley',),
    ('France', 'Occitanie'): ('Languedoc', 'Roussillon'),
    ('Italy', 'Tuscany'): ('Chianti', 'Montalcino', 'Bolgheri'),
    ('Italy', 'Piedmont'): ('Barolo', 'Barbaresco', "Barbera d'Asti"),
    ('Italy', 'Veneto'): ('Valpolicella', 'Soave', 'Prosecco'),
    ('Italy', 'Sicily'): ('Etna',),
    ('Spain', 'La Rioja'): ('Rioja',),
    ('Spain', 'Castile and Leon'): ('Ribera del Duero', 'Rueda', 'Toro'),
    ('Spain', 'Catalonia'): ('Priorat', 'Penedes'),
    ('Spain', 'Galicia'): ('Rias Baixas',),
    ('Portugal', 'Northern Portugal'): ('Douro', 'Vinho Verde'),
    ('Portugal', 'Alentejo'): ('Alentejo',),
    ('Germany', 'Rhineland-Palatinate'): ('Mosel', 'Pfalz', 'Rheinhessen'),
    ('Germany', 'Hesse'): ('Rheingau',),
    ('United States', 'California'): ('Napa Valley', 'Sonoma County', 'Paso Robles', 'Santa Barbara County'),
    ('United States', 'Oregon'): ('Willamette Valley',),
    ('United States', 'Washington'): ('Columbia Valley', 'Walla Walla Valley'),
    ('South Africa', 'Western Cape'): ('Stellenbosch', 'Franschhoek', 'Paarl', 'Swartland', 'Walker Bay'),
    ('Argentina', 'Mendoza'): ('Mendoza', 'Uco Valley'),
    ('Argentina', 'Salta'): ('Cafayate',),
    ('Chile', 'Valparaiso'): ('Casablanca Valley',),
    ('Chile', 'Metropolitan Region'): ('Maipo Valley',),
    ('Chile', 'O\'Higgins'): ('Colchagua Valley',),
}


def seed_wine_regions(apps, schema_editor):
    region_model = apps.get_model('cellar', 'CountryStateRegion')
    regions = region_model.objects.using(schema_editor.connection.alias)
    for (country, state), names in WINE_REGIONS.items():
        for name in names:
            if not regions.filter(country__iexact=country, state__iexact=state, region__iexact=name).exists():
                regions.create(country=country, state=state, region=name, cellar=None)


class Migration(migrations.Migration):
    dependencies = [('cellar', '0002_location_inventory2')]

    operations = [migrations.RunPython(seed_wine_regions, migrations.RunPython.noop)]