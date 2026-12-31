import csv
import json
from datetime import timedelta
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.apps import apps
from django.contrib.staticfiles import finders
from django.core.management import call_command
from django.utils import timezone
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.contrib.auth.models import Group, User

from cellar.bootstrap import create_default_cellar_and_rack, ensure_cellar_roles
from cellar.filters import ProductResearchFilter
from cellar.vision import MAX_IMAGE_BYTES, VisionAPIError, VisionConfigurationError, extract_product_from_image
from cellar.wine_research import WineResearchError, find_wine_details
from cellar.wled import PICK_LIGHT_COLORS, WLEDConfigurationError, WLEDError, build_cell_segments, build_pick_segments, sync_pick_lights
from cellar_project.ingress import IngressPrefixMiddleware
from cellar.models import Cellar, CellarUser, CountryStateRegion, Inventory, InventoryLocation, Location, Product, ProductLabelImage, Purchase, Rack, RackWLEDSettings, Request, RequestInventory, Style
from help.models import Function, Menu, MenuItem, Role, RoleFunction, UserRole

# Create your tests here.


class WLEDMappingTests(SimpleTestCase):
	def test_maps_rack_coordinates_to_segment_relative_leds(self):
		settings = SimpleNamespace(x_segment=0, y_segment=1, x_start=1, y_start=8, x_step=2, y_step=-2)
		self.assertEqual(build_cell_segments(3, 4, settings, {0: 12, 1: 10}), [
			{'id': 0, 'i': [0, 12, '000000', 7, '00FF00']},
			{'id': 1, 'i': [0, 10, '000000', 4, '00FF00']},
		])

	def test_rejects_missing_segments_and_out_of_range_coordinates(self):
		settings = SimpleNamespace(x_segment=0, y_segment=1, x_start=0, y_start=0, x_step=1, y_step=1)
		for row, column, lengths in ((1, 1, {0: 3}), (1, 4, {0: 3, 1: 3}), (0, 1, {0: 3, 1: 3})):
			with self.subTest(row=row, column=column, lengths=lengths):
				with self.assertRaises(WLEDConfigurationError):
					build_cell_segments(row, column, settings, lengths)

	def test_maps_configured_led_run_in_forward_and_reverse_directions(self):
		settings = SimpleNamespace(
			x_segment=0, y_segment=1, x_start=10, y_start=50,
			x_step=20, y_step=-20, leds_per_cell=20,
		)
		self.assertEqual(build_cell_segments(2, 2, settings, {0: 100, 1: 100}), [
			{'id': 0, 'i': [0, 100, '000000', 30, 50, '00FF00']},
			{'id': 1, 'i': [0, 100, '000000', 11, 31, '00FF00']},
		])

	def test_rejects_led_run_outside_segment(self):
		settings = SimpleNamespace(
			x_segment=0, y_segment=1, x_start=5, y_start=5,
			x_step=1, y_step=1, leds_per_cell=20,
		)
		with self.assertRaises(WLEDConfigurationError):
			build_cell_segments(1, 1, settings, {0: 10, 1: 10})

	def test_maps_six_cells_to_distinct_colors_and_clears_each_segment_first(self):
		settings = SimpleNamespace(
			x_segment=0, y_segment=1, x_start=0, y_start=0,
			x_step=20, y_step=20, leds_per_cell=20,
		)
		cells = [(row, column) for row, column in ((1, 1), (1, 2), (2, 1), (2, 2), (3, 1), (3, 2))]
		segments = build_pick_segments(cells, settings, {0: 200, 1: 200})
		self.assertEqual(segments[0]['i'][:3], [0, 200, '000000'])
		self.assertEqual(segments[0]['i'][3:], [
			0, 20, PICK_LIGHT_COLORS[0]['hex'],
			20, 40, PICK_LIGHT_COLORS[1]['hex'],
			0, 20, PICK_LIGHT_COLORS[2]['hex'],
			20, 40, PICK_LIGHT_COLORS[3]['hex'],
			0, 20, PICK_LIGHT_COLORS[4]['hex'],
			20, 40, PICK_LIGHT_COLORS[5]['hex'],
		])
		self.assertEqual(len({color['hex'] for color in PICK_LIGHT_COLORS}), 6)
		with self.assertRaises(WLEDConfigurationError):
			build_pick_segments(cells + [(4, 1)], settings, {0: 200, 1: 200})

	def test_sends_multiple_colored_cell_ranges_to_wled(self):
		settings = SimpleNamespace(
			address="192.168.1.20", x_segment=0, y_segment=1,
			x_start=0, y_start=0, x_step=20, y_step=20,
			leds_per_cell=20, brightness=64,
		)
		state = MagicMock()
		state.__enter__.return_value.read.return_value = json.dumps({
			"seg": [{"id": 0, "len": 200}, {"id": 1, "len": 200}],
		}).encode()
		success = MagicMock()
		success.__enter__.return_value.read.return_value = b'{"success": true}'
		with patch("cellar.wled.request.build_opener") as build_opener:
			open_url = build_opener.return_value.open
			open_url.side_effect = [state, success, success]
			sync_pick_lights(settings, cells=[(1, 1), (2, 2)])
		payload = json.loads(open_url.call_args_list[2].args[0].data)
		self.assertEqual(payload["seg"], [
			{"id": 0, "i": [0, 200, "000000", 0, 20, PICK_LIGHT_COLORS[0]["hex"], 20, 40, PICK_LIGHT_COLORS[1]["hex"]]},
			{"id": 1, "i": [0, 200, "000000", 0, 20, PICK_LIGHT_COLORS[0]["hex"], 20, 40, PICK_LIGHT_COLORS[1]["hex"]]},
		])

	def test_sends_sequential_segment_updates_and_clears_only_those_segments(self):
		settings = SimpleNamespace(address='192.168.1.20', x_segment=0, y_segment=1, x_start=0, y_start=0, x_step=1, y_step=1, brightness=64)
		state = MagicMock()
		state.__enter__.return_value.read.return_value = json.dumps({'seg': [{'id': 0, 'len': 5}, {'id': 1, 'len': 4}]}).encode()
		success = MagicMock()
		success.__enter__.return_value.read.return_value = b'{"success": true}'
		with patch('cellar.wled.request.build_opener') as build_opener:
			open_url = build_opener.return_value.open
			open_url.side_effect = [state, success, success, success]
			sync_pick_lights(settings, row=2, column=3)
			sync_pick_lights(settings)
		self.assertEqual(open_url.call_count, 4)
		self.assertEqual(open_url.call_args_list[0].args[0].get_method(), 'GET')
		power = json.loads(open_url.call_args_list[1].args[0].data)
		pixels = json.loads(open_url.call_args_list[2].args[0].data)
		clear = json.loads(open_url.call_args_list[3].args[0].data)
		self.assertEqual(power['bri'], 64)
		self.assertEqual(pixels['seg'][0]['i'], [0, 5, '000000', 2, '00FF00'])
		self.assertEqual(pixels['seg'][1]['i'], [0, 4, '000000', 1, '00FF00'])
		self.assertEqual(clear, {'seg': [{'id': 0, 'on': False}, {'id': 1, 'on': False}]})

	def test_rejects_non_private_addresses_and_offline_controllers(self):
		settings = SimpleNamespace(address='127.0.0.1', x_segment=0, y_segment=1)
		with patch('cellar.wled.request.build_opener') as build_opener:
			with self.assertRaises(WLEDConfigurationError):
				sync_pick_lights(settings)
			build_opener.assert_not_called()
		settings.address = '192.168.1.20'
		with patch('cellar.wled.request.build_opener') as build_opener:
			build_opener.return_value.open.side_effect = OSError('offline')
			with self.assertRaises(WLEDError):
				sync_pick_lights(settings)


@override_settings(VISION_API_KEY="test-key", VISION_API_URL="https://api.openai.com/v1/chat/completions", VISION_MODEL="vision-model", RESEARCH_MODEL="research-model")
class WineResearchTests(TestCase):
	def setUp(self):
		self.owner = User.objects.create_user(username="wine-research-owner")
		create_default_cellar_and_rack(self.owner)
		self.cellar = Cellar.objects.get(owner=self.owner)
		self.style = Style.objects.create(name="Research Style", cellar=self.cellar)
		self.client.force_login(self.owner)
		self.client.get("/cellar/r")

	def test_attached_identity_research_returns_and_saves_numeric_drinking_period(self):
		product = Product.objects.create(
			cellar=self.cellar, name="C.W. Ferguson", year="2021", style=self.style,
			vinyard="Houghton", csr=CountryStateRegion.objects.create(cellar=self.cellar, country="Australia", state="Western Australia", region="Frankland River"),
		)
		with patch("cellar.views.find_wine_details", return_value={
			"match_status": "confirmed", "matched_name": "C.W. Ferguson", "matched_vintage": "2021",
			"drinking_window_start": "2025", "drinking_window_end": "2032",
			"citations": [{"title": "Wine source", "url": "https://example.com/wine"}],
		}) as search:
			response = self.client.post("/cellar/product/find-wine-details/", {
				"name": "C.W. Ferguson", "vinyard": "Houghton", "year": "2021",
				"region": "Australia, Western Australia, Frankland River", "categories": ["cellaring"],
			})
		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()["drinking_window_start"], "2025")
		self.assertEqual(response.json()["drinking_window_end"], "2032")
		search.assert_called_once()

		data = {
			"name": product.name, "year": product.year, "cellar": self.cellar.pk,
			"bottle_volume_ml": "750", "barcode": "", "vinyard": product.vinyard,
			"csr": product.csr.pk, "style": self.style.pk, "current_value": "0",
			"producer_url": "", "drinking_window_start": "2025", "drinking_window_end": "2032",
			"drinking_window_source": "OpenAI web research",
		}
		self.assertEqual(self.client.post(f"/cellar/product/{product.pk}/", data).status_code, 302)
		product.refresh_from_db()
		self.assertEqual(product.drinking_window_start, 2025)
		self.assertEqual(product.drinking_window_end, 2032)

	def test_search_does_not_change_product_until_explicit_apply(self):
		product = Product.objects.create(
			cellar=self.cellar, name="Research Wine", year="2020", style=self.style,
			cellaring_notes="Existing notes",
		)
		with patch("cellar.views.find_wine_details", return_value={
			"match_status": "confirmed", "matched_name": "Research Wine", "matched_vintage": "2020",
			"drinking_window_start": 2025, "drinking_window_end": 2035, "cellaring_notes": "Store at 12 C",
			"citations": [{"title": "Producer", "url": "https://example.com/wine"}],
		}) as search:
			response = self.client.post("/cellar/product/find-wine-details/", {
				"name": "Research Wine", "vinyard": "Producer", "year": "2020", "region": "Test Region",
			})
		self.assertEqual(response.status_code, 200)
		search.assert_called_once()
		product.refresh_from_db()

		self.assertEqual(product.cellaring_notes, "Existing notes")
		self.assertEqual(response.json()["citations"][0]["url"], "https://example.com/wine")

	def test_research_model_selection_and_fallback(self):
		provider_response = MagicMock()
		provider_response.__enter__.return_value.read.return_value = json.dumps({
			"status": "completed",
			"output": [
				{"type": "web_search_call", "status": "completed"},
				{"type": "message", "content": [{"type": "output_text", "text": '{"match_status":"uncertain","matched_name":"","matched_vintage":"","drinking_window_start":"","drinking_window_end":"","cellaring_notes":""}', "annotations": [{"type": "url_citation", "url": "https://example.com/wine", "title": "Source"}]}]},
			],
		}).encode()
		for research_model, expected_model in (("research-model", "research-model"), ("", "vision-model")):
			with self.subTest(research_model=research_model), override_settings(RESEARCH_MODEL=research_model):
				with patch("cellar.wine_research.request.build_opener") as opener:
					opener.return_value.open.return_value = provider_response
					find_wine_details({"name": "Wine", "year": "2020", "vinyard": "Producer"})
				provider_request = opener.return_value.open.call_args.args[0]
				payload = json.loads(provider_request.data)
				self.assertEqual(payload["model"], expected_model)

	def test_research_returns_structured_drinking_window_years(self):
		provider_response = MagicMock()
		provider_response.__enter__.return_value.read.return_value = json.dumps({
			"status": "completed",
			"output": [
				{"type": "web_search_call", "status": "completed"},
				{"type": "message", "content": [{"type": "output_text", "text": '{"match_status":"confirmed","matched_name":"Wine","matched_vintage":"2020","drinking_window_start":"2025","drinking_window_end":"2035","cellaring_notes":"Store cool"}', "annotations": [{"type": "url_citation", "url": "https://example.com/wine", "title": "Source"}]}]},
			],
		}).encode()
		with patch("cellar.wine_research.request.build_opener") as opener:
			opener.return_value.open.return_value = provider_response
			result = find_wine_details({"name": "Wine", "year": "2020", "vinyard": "Producer", "categories": ["cellaring"]})

		self.assertEqual(result["drinking_window_start"], "2025")
		self.assertEqual(result["drinking_window_end"], "2035")
		payload = json.loads(opener.return_value.open.call_args.args[0].data)
		schema = payload["text"]["format"]["schema"]["properties"]
		self.assertIn("drinking_window_start", schema)
		self.assertIn("drinking_window_end", schema)
		self.assertIn("minimum", schema["drinking_window_start"])
		self.assertIn("maximum", schema["drinking_window_end"])

		provider_response.__enter__.return_value.read.return_value = json.dumps({
			"status": "completed",
			"output": [
				{"type": "web_search_call", "status": "completed"},
				{"type": "message", "content": [{"type": "output_text", "text": '{"match_status":"confirmed","matched_name":"Wine","matched_vintage":"2020","drinking_window_start":2028,"drinking_window_end":2028,"cellaring_notes":""}', "annotations": [{"type": "url_citation", "url": "https://example.com/wine", "title": "Source"}]}]},
			],
		}).encode()
		with patch("cellar.wine_research.request.build_opener") as opener:
			opener.return_value.open.return_value = provider_response
			single_year = find_wine_details({"name": "Wine", "year": "2020", "vinyard": "Producer", "categories": ["cellaring"]})
		self.assertEqual(single_year["drinking_window_start"], "2028")
		self.assertEqual(single_year["drinking_window_end"], "2028")

		provider_response.__enter__.return_value.read.return_value = json.dumps({
			"status": "completed",
			"output": [
				{"type": "web_search_call", "status": "completed"},
				{"type": "message", "content": [{"type": "output_text", "text": '{"match_status":"confirmed","matched_name":"Wine","matched_vintage":"2020","drinking_window_start":2035,"drinking_window_end":2025,"cellaring_notes":""}', "annotations": [{"type": "url_citation", "url": "https://example.com/wine", "title": "Source"}]}]},
			],
		}).encode()
		with patch("cellar.wine_research.request.build_opener") as opener:
			opener.return_value.open.return_value = provider_response
			invalid = find_wine_details({"name": "Wine", "year": "2020", "vinyard": "Producer", "categories": ["cellaring"]})
		self.assertEqual(invalid["drinking_window_start"], "")
		self.assertEqual(invalid["drinking_window_end"], "")

		provider_response.__enter__.return_value.read.return_value = json.dumps({
			"status": "completed",
			"output": [
				{"type": "web_search_call", "status": "completed"},
				{"type": "message", "content": [{"type": "output_text", "text": '{"match_status":"confirmed","matched_name":"Houghton C.W. Ferguson Cabernet Sauvignon Malbec","matched_vintage":"2021","drinking_window_start":2026,"drinking_window_end":2036,"cellaring_notes":"Houghton recommends cellaring for 5 to 15 years."}', "annotations": [{"type": "url_citation", "url": "https://houghton-wines.com.au/products/2021-houghton-cw-ferguson-cabernet-sauvignon-malbec", "title": "Houghton"}]}]},
			],
		}).encode()
		with patch("cellar.wine_research.request.build_opener") as opener:
			opener.return_value.open.return_value = provider_response
			relative = find_wine_details({"name": "C.W. Ferguson", "year": "2021", "vinyard": "Houghton", "categories": ["cellaring"]})
		self.assertEqual(relative["drinking_window_start"], "2026")
		self.assertEqual(relative["drinking_window_end"], "2036")

	def test_selected_categories_and_matching_guards(self):
		identity = {"name": "Wine", "year": "2020", "barcode": "0123456789012", "categories": ["sensory", "pricing"], "bottle_volume_ml": "750"}
		result = {"match_status": "confirmed", "matched_name": "Wine", "matched_vintage": "2020", "matched_bottle_volume_ml": "750", "sensory_notes": "Cherry", "pricing_notes": "$20"}
		provider_response = MagicMock()
		with patch("cellar.wine_research.request.build_opener") as opener:
			opener.return_value.open.return_value = provider_response
			for vintage, volume, expected_sensory, expected_price in (("2020", "750", "Cherry", "$20"), ("2019", "750", "", ""), ("2020", "1500", "Cherry", "")):
				with self.subTest(vintage=vintage, volume=volume):
					result.update(matched_vintage=vintage, matched_bottle_volume_ml=volume)
					provider_response.__enter__.return_value.read.return_value = json.dumps({"status": "completed", "output": [
						{"type": "web_search_call", "status": "completed"},
						{"type": "message", "content": [{"type": "output_text", "text": json.dumps(result), "annotations": [{"type": "url_citation", "url": "https://example.com/wine", "title": "Source"}]}]},
					]}).encode()
					response = find_wine_details(identity)
					self.assertEqual(response["sensory_notes"], expected_sensory)
					self.assertEqual(response["pricing_notes"], expected_price)
			payload = json.loads(opener.return_value.open.call_args.args[0].data)
			schema = payload["text"]["format"]["schema"]["properties"]
			self.assertIn("Barcode: 0123456789012", payload["input"])
			self.assertIn("does not prove a vintage match", payload["instructions"])
			self.assertIn("sensory_notes", schema)
			self.assertIn("pricing_notes", schema)
			self.assertNotIn("serving_notes", schema)

	def test_pricing_requires_bottle_size(self):
		with self.assertRaises(WineResearchError):
			find_wine_details({"name": "Wine", "year": "2020", "categories": ["pricing"]})

	def test_search_requires_name_and_vintage(self):
		with patch("cellar.views.find_wine_details") as search:
			response = self.client.post("/cellar/product/find-wine-details/", {"name": "Wine only"})
		self.assertEqual(response.status_code, 400)
		search.assert_not_called()

	def test_search_validates_and_forwards_categories(self):
		with patch("cellar.views.find_wine_details", return_value={}) as search:
			response = self.client.post("/cellar/product/find-wine-details/", {
				"name": "Wine", "year": "2020", "barcode": "0123456789012", "categories": ["sensory", "pricing"], "bottle_volume_ml": "750",
			})
			self.assertEqual(response.status_code, 200)
			self.assertEqual(search.call_args.args[0]["categories"], ["sensory", "pricing"])
			self.assertEqual(search.call_args.args[0]["bottle_volume_ml"], "750")
			self.assertEqual(search.call_args.args[0]["barcode"], "0123456789012")
			search.reset_mock()
			for data in ({"categories": ["unknown"]}, {"categories": ["pricing"]}, {"categories": ["pricing"], "bottle_volume_ml": "0"}, {"barcode": "123abc"}, {"barcode": "1" * 33}):
				with self.subTest(data=data):
					response = self.client.post("/cellar/product/find-wine-details/", {"name": "Wine", "year": "2020", **data})
					self.assertEqual(response.status_code, 400)
			search.assert_not_called()

	def test_product_form_renders_research_categories_and_fields(self):
		response = self.client.get("/cellar/product/add/")
		self.assertEqual(response.status_code, 200)
		for category in ("cellaring", "sensory", "serving", "ratings", "pricing"):
			self.assertContains(response, f'value="{category}"')
		for field in ("sensory_notes", "serving_notes", "ratings_notes", "pricing_notes"):
			self.assertContains(response, f'id="id_{field}"')
			self.assertContains(response, f'data-wine-field="{field}"')
		self.assertContains(response, 'id="research-volume"')
		self.assertContains(response, 'researched-note-link-previews')
		self.assertContains(response, 'appendLinkedText')
		self.assertContains(response, 'const appendLinkedText = (container, text) =>')
		self.assertContains(response, 'link.rel = \'noopener noreferrer\'')
		self.assertContains(response, 'id="id_barcode"')
		self.assertContains(response, 'id="id_drinking_window_start"')
		self.assertContains(response, 'drinking_window_start')
		self.assertContains(response, 'drinking_window_end')
		self.assertContains(response, 'Drinking window: ${start}${end !== start')
		self.assertContains(response, 'id="id_drinking_window_end"')
		self.assertContains(response, 'id="label-scan-content" class="product-assist-content" hidden')
		self.assertContains(response, 'id="wine-details-content" class="product-assist-content" hidden')
		self.assertContains(response, 'aria-controls="label-scan-content" aria-expanded="false"')
		self.assertContains(response, 'aria-controls="wine-details-content" aria-expanded="false"')

	def test_label_panel_reopens_for_catalog_creation_after_validation_error(self):
		response = self.client.post("/cellar/product/add/", {
			"name": "Invalid vintage", "year": "1949", "cellar": self.cellar.pk,
			"style": "", "csr": "", "current_value": "0", "create_style": "on",
			"create_style_name": "New style", "vinyard": "", "producer_url": "",
		})
		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'aria-controls="label-scan-content" aria-expanded="true"')
		self.assertContains(response, 'data-year-preselected="true"')
		self.assertNotContains(response, 'id="label-scan-content" class="product-assist-content" hidden')
		self.assertContains(response, 'id="create-style-name" name="create_style_name" value="New style"')

	def test_product_form_persists_applied_details_and_sources(self):
		response = self.client.post("/cellar/product/add/", {
			"name": "Sourced Wine", "year": "2020", "cellar": self.cellar.pk,
			"bottle_volume_ml": "750",
			"barcode": "0123456789012",
			"vinyard": "Producer", "style": self.style.pk, "csr": "", "current_value": "0",
			"producer_url": "", "drinking_window_start": "2025", "drinking_window_end": "2035",
			"drinking_window_source": "https://example.com/window",
			"cellaring_notes": "Store cool", "cellaring_notes_source": "https://example.com/storage",
			"sensory_notes": "Cherry", "sensory_notes_source": "https://example.com/sensory",
			"serving_notes": "Serve cool", "serving_notes_source": "https://example.com/serving",
			"ratings_notes": "Critic: 90 points", "ratings_notes_source": "https://example.com/rating",
			"pricing_notes": "750 ml: $20", "pricing_notes_source": "https://example.com/price",
		})
		self.assertEqual(response.status_code, 302)
		product = Product.objects.get(name="Sourced Wine")

		self.assertEqual(product.drinking_window_start, 2025)
		self.assertEqual(product.drinking_window_end, 2035)
		self.assertEqual(product.bottle_volume_ml, 750)
		self.assertEqual(product.barcode, "0123456789012")
		self.assertIn("example.com/storage", product.cellaring_notes_source)
		self.assertEqual(product.sensory_notes, "Cherry")
		self.assertEqual(product.serving_notes, "Serve cool")
		self.assertEqual(product.ratings_notes, "Critic: 90 points")
		self.assertEqual(product.pricing_notes, "750 ml: $20")
		self.assertIn("example.com/price", product.pricing_notes_source)

	def test_product_barcode_validation_and_update_preservation(self):
		product = Product.objects.create(cellar=self.cellar, name="Barcode Wine", year="2020", style=self.style, barcode="0012345678905")
		url = f"/cellar/product/{product.pk}/"
		data = {"name": product.name, "year": product.year, "cellar": self.cellar.pk, "style": self.style.pk,
			"current_value": "0", "vinyard": "", "csr": "", "producer_url": ""}
		self.assertEqual(self.client.post(url, data).status_code, 302)
		product.refresh_from_db()
		self.assertEqual(product.barcode, "0012345678905")
		invalid = self.client.post(url, {**data, "barcode": "12A34"})
		self.assertEqual(invalid.status_code, 200)
		self.assertIn("barcode", invalid.context["form"].errors)
		product.refresh_from_db()
		self.assertEqual(product.barcode, "0012345678905")
		self.assertEqual(self.client.post(url, {**data, "barcode": ""}).status_code, 302)
		product.refresh_from_db()
		self.assertEqual(product.barcode, "")

	def test_product_sources_are_hidden_and_preserved_on_edit(self):
		source_fields = ("drinking_window_source", "cellaring_notes_source", "sensory_notes_source", "serving_notes_source", "ratings_notes_source", "pricing_notes_source")
		product = Product.objects.create(cellar=self.cellar, name="Hidden Sources", year="2020", style=self.style,
			**{field: f"Existing {field}" for field in source_fields})
		for url in ("/cellar/product/add/", f"/cellar/product/{product.pk}/"):
			page = self.client.get(url)
			self.assertEqual(page.status_code, 200)
			for field in source_fields:
				self.assertTrue(page.context["form"][field].is_hidden)
				self.assertContains(page, f'id="id_{field}"')
		data = {"name": product.name, "year": product.year, "cellar": self.cellar.pk, "style": self.style.pk,
			"current_value": "0", "vinyard": "", "csr": "", "producer_url": ""}
		self.assertEqual(self.client.post(f"/cellar/product/{product.pk}/", data).status_code, 302)
		product.refresh_from_db()
		for field in source_fields:
			self.assertEqual(getattr(product, field), f"Existing {field}")
		self.assertEqual(self.client.post(f"/cellar/product/{product.pk}/", {**data, "sensory_notes_source": "New source"}).status_code, 302)
		product.refresh_from_db()
		self.assertEqual(product.sensory_notes_source, "New source")
		self.assertEqual(product.pricing_notes_source, "Existing pricing_notes_source")


class ProductResearchFilterTests(TestCase):
	def setUp(self):
		owner = User.objects.create_user(username="research-filter-owner")
		create_default_cellar_and_rack(owner)
		self.cellar = Cellar.objects.get(owner=owner)
		self.style = Style.objects.create(name="Research Filter Style", cellar=self.cellar)
		self.wines = [
			Product.objects.create(cellar=self.cellar, style=self.style, name="Classic", drinking_window_start=2025, drinking_window_end=2035, sensory_notes="Cherry and spice"),
			Product.objects.create(cellar=self.cellar, style=self.style, name="En dash", drinking_window_start=2027, drinking_window_end=2030, serving_notes="Serve with duck"),
			Product.objects.create(cellar=self.cellar, style=self.style, name="Single year", drinking_window_start=2028, drinking_window_end=2028, ratings_notes="Critic score 92"),
			Product.objects.create(cellar=self.cellar, style=self.style, name="Unknown", cellaring_notes="Store cool"),
			Product.objects.create(cellar=self.cellar, style=self.style, name="Private source", drinking_window_source="Secret Source"),
		]

	def test_searches_researched_fields_without_source_fields(self):
		for query, expected in (("cherry", "Classic"), ("duck", "En dash"), ("92", "Single year"), ("cool", "Unknown")):
			with self.subTest(query=query):
				filtered = ProductResearchFilter({'research': query}, queryset=Product.objects.filter(cellar=self.cellar))
				self.assertEqual(list(filtered.qs.values_list('name', flat=True)), [expected])
		filtered = ProductResearchFilter({'research': 'Secret Source'}, queryset=Product.objects.filter(cellar=self.cellar))
		self.assertFalse(filtered.qs.exists())

	def test_matches_start_end_drinking_window_overlap(self):
		filtered = ProductResearchFilter({'drinking_window_start': '2028', 'drinking_window_end': '2030'}, queryset=Product.objects.filter(cellar=self.cellar))
		self.assertTrue(filtered.form.is_valid())
		self.assertCountEqual(filtered.qs.values_list('name', flat=True), ['Classic', 'En dash', 'Single year'])
		start_only = ProductResearchFilter({'drinking_window_start': '2031'}, queryset=Product.objects.filter(cellar=self.cellar))
		self.assertEqual(list(start_only.qs.values_list('name', flat=True)), ['Classic'])
		end_only = ProductResearchFilter({'drinking_window_end': '2026'}, queryset=Product.objects.filter(cellar=self.cellar))
		self.assertCountEqual(end_only.qs.values_list('name', flat=True), ['Classic'])
		invalid = ProductResearchFilter({'drinking_window_start': '2035', 'drinking_window_end': '2025'}, queryset=Product.objects.filter(cellar=self.cellar))
		self.assertFalse(invalid.form.is_valid())
		self.assertIn('End year cannot be earlier', str(invalid.form.errors))
		combined = ProductResearchFilter({'ex': 'Classic', 'research': 'cherry', 'drinking_window_start': '2028', 'drinking_window_end': '2030'}, queryset=Product.objects.filter(cellar=self.cellar))
		self.assertEqual(list(combined.qs.values_list('name', flat=True)), ['Classic'])

	def test_filters_wines_in_their_drinkable_period_only(self):
		from django.utils import timezone
		current_year = timezone.localdate().year
		Product.objects.create(cellar=self.cellar, style=self.style, name='Drinkable range', drinking_window_start=current_year - 1, drinking_window_end=current_year + 1)
		Product.objects.create(cellar=self.cellar, style=self.style, name='Drinkable single year', drinking_window_start=current_year, drinking_window_end=current_year)
		Product.objects.create(cellar=self.cellar, style=self.style, name='Expired', drinking_window_start=current_year - 5, drinking_window_end=current_year - 1)
		Product.objects.create(cellar=self.cellar, style=self.style, name='Future', drinking_window_start=current_year + 1, drinking_window_end=current_year + 5)
		Product.objects.create(cellar=self.cellar, style=self.style, name='Started window', drinking_window_start=current_year - 2)
		Product.objects.create(cellar=self.cellar, style=self.style, name='Ending window', drinking_window_end=current_year + 2)
		Product.objects.create(cellar=self.cellar, style=self.style, name='Unknown window')

		filtered = ProductResearchFilter({'drinkable_now': 'on'}, queryset=Product.objects.filter(cellar=self.cellar))
		self.assertTrue(filtered.form.is_valid())
		names = set(filtered.qs.values_list('name', flat=True))
		self.assertIn('Drinkable range', names)
		self.assertIn('Drinkable single year', names)
		self.assertIn('Started window', names)
		self.assertIn('Ending window', names)
		self.assertIn('Unknown window', names)
		self.assertNotIn('Expired', names)
		self.assertNotIn('Future', names)

	def test_products_page_combines_research_and_drinking_window_scope(self):
		self.client.force_login(self.cellar.owner)
		self.client.get('/cellar/r')
		other = User.objects.create_user(username='other-research-filter-owner')
		other_cellar = Cellar.objects.create(name='Other research cellar', owner=other)
		Product.objects.create(cellar=other_cellar, style=self.style, name='Other cellar wine', drinking_window_start=2025, drinking_window_end=2035, sensory_notes='Cherry')
		response = self.client.get('/cellar/product/list/', {'research': 'cherry', 'drinking_window_start': '2028', 'drinking_window_end': '2030'})
		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'id="advanced-product-search" class="advanced-product-search" open')
		self.assertContains(response, 'name="drinking_window_start"')
		self.assertContains(response, 'name="drinking_window_end"')
		self.assertNotContains(response, 'drinking window contains')
		self.assertContains(response, 'name="drinkable_now"')
		self.assertContains(response, 'form="product-search-form"')
		self.assertEqual(response.context['filtered_product_count'], 1)
		self.assertEqual([row.record.name for row in response.context['table'].rows], ['Classic'])
		self.assertTrue(response.context['table'].columns['drinking_window_start'].visible)
		self.assertTrue(response.context['table'].columns['drinking_window_end'].visible)
		self.assertNotContains(response, 'Other cellar wine')
		unfiltered = self.client.get('/cellar/product/list/')
		self.assertFalse(unfiltered.context['table'].columns['drinking_window_start'].visible)
		self.assertFalse(unfiltered.context['table'].columns['drinking_window_end'].visible)
		drinkable = self.client.get('/cellar/product/list/', {'drinkable_now': 'on'})
		self.assertContains(drinkable, 'name="drinkable_now"')
		self.assertContains(drinkable, 'id="advanced-product-search" class="advanced-product-search" open')
		self.assertIn('Classic', [row.record.name for row in drinkable.context['table'].rows])
		invalid = self.client.get('/cellar/product/list/', {'drinking_window_start': '2035', 'drinking_window_end': '2025'})
		self.assertEqual(invalid.context['filtered_product_count'], 0)
		self.assertEqual(len(invalid.context['table'].rows), 0)
		self.assertContains(invalid, 'End year cannot be earlier')
		self.assertContains(invalid, 'Displaying 0 of')
		self.assertNotContains(invalid, 'Add a product to start tracking inventory.')
		self.wines[0].active = False
		self.wines[0].save(update_fields=['active'])
		archived = self.client.get('/cellar/product/list/archived', {'research': 'cherry', 'drinking_window_start': '2028', 'drinking_window_end': '2030'})
		self.assertEqual([row.record.name for row in archived.context['table'].rows], ['Classic'])
		self.assertContains(archived, 'href="/cellar/product/list/archived"')


class VisionClientTests(SimpleTestCase):
	@override_settings(VISION_API_KEY="test-key", VISION_API_URL="https://vision.example/v1/chat/completions", VISION_MODEL="vision-model")
	def test_sends_up_to_six_label_views_in_one_request(self):
		provider_response = MagicMock()
		provider_response.__enter__.return_value.read.return_value = json.dumps({
			"choices": [{"message": {"content": '{"name":"Six View Wine"}'}}],
		}).encode()
		views = [(f"view-{index}".encode(), "image/jpeg") for index in range(4)]
		with patch("cellar.vision.request.urlopen", return_value=provider_response) as open_url:
			result = extract_product_from_image(b"front", "image/jpeg", b"back", "image/png", additional_images=views)
		payload = json.loads(open_url.call_args.args[0].data)
		images = [block for block in payload["messages"][0]["content"] if block["type"] == "image_url"]
		self.assertEqual(result["name"], "Six View Wine")
		self.assertEqual(len(images), 6)
		self.assertEqual(images[-1]["image_url"]["url"], "data:image/jpeg;base64,dmlldy0z")
		open_url.assert_called_once()
		with self.assertRaises(VisionAPIError):
			extract_product_from_image(b"front", "image/jpeg", b"back", "image/png", additional_images=views + [(b"extra", "image/jpeg")])

	@override_settings(
		VISION_API_KEY="test-key",
		VISION_API_URL="https://vision.example/v1/chat/completions",
		VISION_MODEL="test-model",
		VISION_TIMEOUT_SECONDS=15,
	)
	def test_extracts_structured_label_data_from_provider(self):
		provider_response = MagicMock()
		provider_response.__enter__.return_value.read.return_value = json.dumps({
			"choices": [{
				"message": {
					"content": '{"name":"Label Wine","year":2020,"confidence":{"name":0.9}}',
				},
			}],
		}).encode("utf-8")
		with patch("cellar.vision.request.urlopen", return_value=provider_response) as open_url:
			result = extract_product_from_image(b"jpeg-data", "image/jpeg")
		provider_request = open_url.call_args.args[0]
		payload = json.loads(provider_request.data)
		self.assertEqual(result["name"], "Label Wine")
		self.assertEqual(payload["model"], "test-model")
		self.assertIn("bottle_volume_ml", payload["messages"][0]["content"][0]["text"])
		self.assertIn("barcode must be a string", payload["messages"][0]["content"][0]["text"])
		self.assertIn("the string NV if the label explicitly says non-vintage", payload["messages"][0]["content"][0]["text"])
		self.assertEqual(payload["response_format"], {"type": "json_object"})
		self.assertEqual(
			payload["messages"][0]["content"][1]["image_url"]["url"],
			"data:image/jpeg;base64,anBlZy1kYXRh",
		)
		self.assertEqual(provider_request.get_header("Authorization"), "Bearer test-key")
		open_url.assert_called_once_with(provider_request, timeout=15)

	@override_settings(VISION_API_KEY="test-key", VISION_API_URL="https://api.openai.com/v1/chat/completions", VISION_MODEL="test-model")
	def test_sends_front_and_back_images_together(self):
		provider_response = MagicMock()
		provider_response.__enter__.return_value.read.return_value = json.dumps({
			"choices": [{"message": {"content": '{"name":"Dual Label Wine","year":2024}'}}],
		}).encode("utf-8")
		with patch("cellar.vision.request.urlopen", return_value=provider_response) as open_url:
			result = extract_product_from_image(
				b"front", "image/jpeg", back_image_bytes=b"back", back_content_type="image/png",
			)
		payload = json.loads(open_url.call_args.args[0].data)
		images = [block for block in payload["messages"][0]["content"] if block["type"] == "image_url"]
		self.assertEqual(result["name"], "Dual Label Wine")
		self.assertEqual(len(images), 2)
		self.assertIn("base64,", images[0]["image_url"]["url"])
		self.assertIn("base64,", images[1]["image_url"]["url"])

	@override_settings(VISION_API_KEY="test-key", VISION_API_URL="https://api.openai.com/v1", VISION_MODEL="test-model")
	def test_normalizes_openai_base_url(self):
		provider_response = MagicMock()
		provider_response.__enter__.return_value.read.return_value = json.dumps({
			"choices": [{"message": {"content": '{"name":"OpenAI Wine","year":2024}'}}],
		}).encode("utf-8")
		with patch("cellar.vision.request.urlopen", return_value=provider_response) as open_url:
			result = extract_product_from_image(b"jpeg-data", "image/jpeg")
		provider_request = open_url.call_args.args[0]
		self.assertEqual(result["name"], "OpenAI Wine")
		self.assertEqual(provider_request.full_url, "https://api.openai.com/v1/chat/completions")

	@override_settings(VISION_API_KEY="test-key", VISION_API_URL="https://vision.example/v1/chat/completions", VISION_MODEL="test-model")
	def test_reports_provider_http_errors_with_safe_detail(self):
		from urllib import error
		for status, expected in (
			(400, "The vision provider rejected the request payload"),
			(401, "The vision provider rejected the API key"),
			(403, "The vision provider denied label access"),
			(429, "The vision provider is rate limiting requests"),
		):
			with self.subTest(status=status):
				provider_error = error.HTTPError(
					"https://vision.example/v1/chat/completions",
					status,
					"Provider rejected",
					{},
					MagicMock(read=MagicMock(return_value=json.dumps({"error": {"message": "Model not available"}}).encode("utf-8"))),
				)
				if status == 429:
					provider_error.headers = {"Retry-After": "1"}
					with patch("cellar.vision.request.urlopen", side_effect=provider_error), patch("cellar.vision.time.sleep", return_value=None):
						with self.assertRaisesRegex(VisionAPIError, expected):
							extract_product_from_image(b"jpeg-data", "image/jpeg")
				else:
					with patch("cellar.vision.request.urlopen", side_effect=provider_error):
						with self.assertRaisesRegex(VisionAPIError, expected):
							extract_product_from_image(b"jpeg-data", "image/jpeg")

	@override_settings(VISION_API_KEY="test-key", VISION_API_URL="https://api.openai.com/v1/chat/completions", VISION_MODEL="test-model")
	def test_retries_once_after_openai_rate_limit(self):
		from urllib import error
		rate_limited = error.HTTPError(
			"https://api.openai.com/v1/chat/completions",
			429,
			"Rate limited",
			{"Retry-After": "1"},
			MagicMock(read=MagicMock(return_value=json.dumps({"error": {"message": "Rate limit reached"}}).encode("utf-8"))),
		)
		provider_response = MagicMock()
		provider_response.__enter__.return_value.read.return_value = json.dumps({
			"choices": [{"message": {"content": '{"name":"Retried Wine","year":2024}'}}],
		}).encode("utf-8")
		with patch("cellar.vision.request.urlopen", side_effect=[rate_limited, provider_response]) as open_url, patch("cellar.vision.time.sleep", return_value=None):
			result = extract_product_from_image(b"jpeg-data", "image/jpeg")
		self.assertEqual(result["name"], "Retried Wine")
		self.assertEqual(open_url.call_count, 2)

	@override_settings(VISION_API_KEY="test-key", VISION_API_URL="https://vision.example/v1/chat/completions", VISION_MODEL="test-model")
	def test_retries_payload_without_unsupported_options(self):
		from urllib import error
		rejected = error.HTTPError(
			"https://vision.example/v1/chat/completions",
			400,
			"Unsupported options",
			{},
			MagicMock(read=MagicMock(return_value=json.dumps({"error": {"message": "response_format not supported"}}).encode("utf-8"))),
		)
		provider_response = MagicMock()
		provider_response.__enter__.return_value.read.return_value = json.dumps({
			"choices": [{"message": {"content": '{"name":"Compatible Wine","year":2021}'}}],
		}).encode("utf-8")
		with patch("cellar.vision.request.urlopen", side_effect=[rejected, provider_response]) as open_url:
			result = extract_product_from_image(b"jpeg-data", "image/jpeg")
		self.assertEqual(result["name"], "Compatible Wine")
		first_payload = json.loads(open_url.call_args_list[0].args[0].data)
		second_payload = json.loads(open_url.call_args_list[1].args[0].data)
		self.assertIn("response_format", first_payload)
		self.assertNotIn("response_format", second_payload)
		self.assertNotIn("temperature", second_payload)

	@override_settings(VISION_API_KEY="test-key", VISION_API_URL="https://vision.example/v1/chat/completions", VISION_MODEL="test-model")
	def test_parses_gemini_style_response(self):
		provider_response = MagicMock()
		provider_response.__enter__.return_value.read.return_value = json.dumps({
			"candidates": [{"content": {"parts": [{"text": '{"name":"Gemini Wine","year":2022}'}]}}],
		}).encode("utf-8")
		with patch("cellar.vision.request.urlopen", return_value=provider_response):
			result = extract_product_from_image(b"jpeg-data", "image/jpeg")
		self.assertEqual(result["name"], "Gemini Wine")

	@override_settings(VISION_API_KEY="test-key", VISION_API_URL="https://vision.example/v1/chat/completions", VISION_MODEL="test-model")
	def test_parses_anthropic_style_response(self):
		provider_response = MagicMock()
		provider_response.__enter__.return_value.read.return_value = json.dumps({
			"content": [{"type": "text", "text": '{"name":"Anthropic Wine","year":2023}'}],
		}).encode("utf-8")
		with patch("cellar.vision.request.urlopen", return_value=provider_response):
			result = extract_product_from_image(b"jpeg-data", "image/jpeg")
		self.assertEqual(result["name"], "Anthropic Wine")

	@override_settings(VISION_API_KEY="test-key", VISION_API_URL="https://vision.example/v1/chat/completions", VISION_MODEL="test-model")
	def test_reports_provider_unreadable_response(self):
		provider_response = MagicMock()
		provider_response.__enter__.return_value.read.return_value = b"not-json"
		with patch("cellar.vision.request.urlopen", return_value=provider_response):
			with self.assertRaisesRegex(VisionAPIError, "invalid JSON"):
				extract_product_from_image(b"jpeg-data", "image/jpeg")


class IngressSortLinkTests(SimpleTestCase):
	def test_reservation_script_is_discoverable_for_deployment(self):
		self.assertIsNotNone(finders.find("cartmodal.js"))
		with TemporaryDirectory() as directory:
			with override_settings(STATIC_ROOT=directory):
				call_command("collectstatic", interactive=False, verbosity=0)
			self.assertIn("async function RequestModal()", (Path(directory) / "cartmodal.js").read_text(encoding="utf-8"))

	def test_query_only_links_keep_the_current_ingress_path(self):
		def application(environ, start_response):
			start_response("200 OK", [("Content-Type", "text/html; charset=utf-8")])
			return [b'<a href="?sort=name">Name</a>']

		response_data = {}
		def start_response(status, headers, exc_info=None):
			response_data["status"] = status

		environ = {
			"REMOTE_ADDR": "172.30.32.2",
			"HTTP_X_FORWARDED_PREFIX": "/api/hassio_ingress/test-token",
			"PATH_INFO": "/cellar/product/list/",
		}
		body = b"".join(IngressPrefixMiddleware(application)(environ, start_response))
		self.assertEqual(response_data["status"], "200 OK")
		self.assertIn(
			b'href="/api/hassio_ingress/test-token/cellar/product/list/?sort=name"',
			body,
		)

	def test_query_only_links_keep_the_current_path_on_lan(self):
		def application(environ, start_response):
			start_response("200 OK", [("Content-Type", "text/html; charset=utf-8")])
			return [b'<a href="?sort=name">Name</a>']

		response_data = {}
		def start_response(status, headers, exc_info=None):
			response_data["status"] = status

		environ = {
			"REMOTE_ADDR": "192.168.1.10",
			"PATH_INFO": "/cellar/product/list/",
		}
		body = b"".join(IngressPrefixMiddleware(application)(environ, start_response))
		self.assertEqual(response_data["status"], "200 OK")
		self.assertIn(b'href="/cellar/product/list/?sort=name"', body)


@override_settings(ALLOWED_HOSTS=['homeassistant.local', '.ui.nabu.casa'], CSRF_TRUSTED_ORIGINS=['https://*.ui.nabu.casa'])
class IngressCsrfTests(TestCase):
	def setUp(self):
		self.user = User.objects.create_user(username="ingress-csrf-user", password="test-password")

	def _login_through_ingress(self, host, origin, scheme="http", remote_addr="172.30.32.2", include_token=True):
		client = Client(enforce_csrf_checks=True)
		client.get("/accounts/login/", HTTP_HOST=host, secure=(scheme == "https"))
		token = client.cookies["csrftoken"].value
		result = {}
		def application(environ, start_response):
			data = {"username": self.user.username, "password": "test-password"}
			if include_token:
				data["csrfmiddlewaretoken"] = token
			response = client.post("/accounts/login/", data,
				HTTP_HOST=host, HTTP_ORIGIN=environ["HTTP_ORIGIN"], secure=(scheme == "https"))
			result["status"] = response.status_code
			start_response("200 OK", [("Content-Type", "text/plain")])
			return [b""]
		environ = {
			"REMOTE_ADDR": remote_addr, "HTTP_X_FORWARDED_PREFIX": "/api/hassio_ingress/token",
			"HTTP_HOST": host, "HTTP_ORIGIN": origin, "wsgi.url_scheme": scheme,
		}
		list(IngressPrefixMiddleware(application)(environ, lambda status, headers, exc_info=None: None))
		return result["status"]

	def test_local_http_ingress_login(self):
		self.assertEqual(self._login_through_ingress("homeassistant.local:8123", "null"), 302)
		self.assertEqual(self._login_through_ingress("homeassistant.local:8123", "http://homeassistant.local:8123"), 302)

	def test_remote_https_ingress_login(self):
		self.assertEqual(self._login_through_ingress("example.ui.nabu.casa", "https://example.ui.nabu.casa", "http"), 302)
		self.assertEqual(self._login_through_ingress("example.ui.nabu.casa", "null", "https"), 302)
		self.assertEqual(self._login_through_ingress("example.ui.nabu.casa", "null", "http"), 302)

	def test_untrusted_origins_are_rejected(self):
		self.assertEqual(self._login_through_ingress("homeassistant.local:8123", "https://evil.example"), 403)
		self.assertEqual(self._login_through_ingress("homeassistant.local:8123", "null", remote_addr="192.0.2.1"), 403)
		self.assertEqual(self._login_through_ingress("homeassistant.local:8123", "null", include_token=False), 403)


class VarietyRemovalMigrationTests(TransactionTestCase):
	def test_upgrade_preserves_products_inventory_and_roles(self):
		executor = MigrationExecutor(connection)
		previous = [("cellar", "0003_seed_wine_regions"), ("help", "0003_alter_menuitem_parent")]
		target = [("cellar", "0009_rename_ui_brand"), ("help", "0003_alter_menuitem_parent")]
		executor.migrate(previous)
		try:
			old_apps = executor.loader.project_state(previous).apps
			cellar = old_apps.get_model("cellar", "Cellar").objects.create(name="Existing Cellar")
			old_styles = old_apps.get_model("cellar", "Style").objects
			old_styles.filter(name__iexact="Pinot Noir").delete()
			custom_style = old_styles.create(name="pinot noir", description="Custom", colour="#123456", active=False, cellar=cellar)
			empty_rack = old_apps.get_model("cellar", "Rack").objects.create(name="Existing Empty Rack", cellar=cellar)
			style = old_apps.get_model("cellar", "Style").objects.create(name="Existing Style")
			product = old_apps.get_model("cellar", "Product").objects.create(cellar=cellar, style=style, name="Existing Wine")
			variety = old_apps.get_model("cellar", "Variety").objects.create(name="Existing Variety")
			product.variety.add(variety)
			requester = old_apps.get_model("auth", "User").objects.create(username="old-requester")
			pick_list = old_apps.get_model("cellar", "Request").objects.create(cellar=cellar, requested_by=requester)
			inventory = old_apps.get_model("cellar", "Inventory").objects.create(cellar=cellar, product=product, request=pick_list, status="R")
			full_rack = old_apps.get_model("cellar", "Rack").objects.create(name="Existing Full Rack", cellar=cellar)
			location = old_apps.get_model("cellar", "Location").objects.create(rack=full_rack, row=1, column=1, inventory2=inventory)
			item = old_apps.get_model("cellar", "RequestInventory").objects.create(request=pick_list, location=location, inventory=inventory)
			menu = old_apps.get_model("help", "Menu").objects.create(name="Existing Menu", brand="OurCellar")
			function = old_apps.get_model("help", "Function").objects.create(namespace="cellar", name="variety-list")
			role = old_apps.get_model("help", "Role").objects.create(name="Existing Role", menu=menu, home=function)
			old_apps.get_model("help", "RoleFunction").objects.create(role=role, function=function)
			old_apps.get_model("help", "MenuItem").objects.create(menu=menu, function=function, name="Varieties", order=1)
			executor = MigrationExecutor(connection)
			executor.migrate(target)
			new_apps = executor.loader.project_state(target).apps
			self.assertTrue(new_apps.get_model("cellar", "Product").objects.filter(pk=product.pk, name="Existing Wine").exists())
			self.assertTrue(new_apps.get_model("cellar", "Inventory").objects.filter(pk=inventory.pk, product_id=product.pk).exists())
			self.assertTrue(new_apps.get_model("cellar", "Style").objects.filter(pk=custom_style.pk, name="pinot noir", description="Custom", colour="#123456", active=False, cellar_id=cellar.pk).exists())
			self.assertEqual(new_apps.get_model("cellar", "Style").objects.filter(name__iexact="Pinot Noir").count(), 1)
			self.assertTrue(new_apps.get_model("cellar", "RequestInventory").objects.filter(pk=item.pk, request_id=pick_list.pk, location_id=location.pk, inventory_id=inventory.pk).exists())
			self.assertTrue(new_apps.get_model("cellar", "Location").objects.filter(pk=location.pk, capacity=2, inventory2_id=inventory.pk).exists())
			new_apps.get_model("auth", "User").objects.get(pk=requester.pk).delete()
			self.assertTrue(new_apps.get_model("cellar", "Request").objects.filter(pk=pick_list.pk).exists())
			self.assertTrue(new_apps.get_model("cellar", "Inventory").objects.filter(pk=inventory.pk, request_id=pick_list.pk).exists())
			self.assertTrue(new_apps.get_model("cellar", "Location").objects.filter(rack_id=empty_rack.pk, row=1, column=1, active=True).exists())
			self.assertIsNone(new_apps.get_model("help", "Role").objects.get(pk=role.pk).home_id)
			self.assertEqual(new_apps.get_model("help", "Role").objects.get(pk=role.pk).menu_id, menu.pk)
			self.assertEqual(new_apps.get_model("help", "Menu").objects.get(pk=menu.pk).brand, "HA Cellar")
			self.assertFalse(new_apps.get_model("help", "Function").objects.filter(pk=function.pk).exists())
			self.assertNotIn("cellar_variety", connection.introspection.table_names())
			self.assertNotIn("cellar_product_variety", connection.introspection.table_names())
		finally:
			MigrationExecutor(connection).migrate(target)


class LabelViewMigrationTests(TransactionTestCase):
	def test_upgrade_preserves_existing_label_images(self):
		previous = [("cellar", "0019_product_bottle_volume_ml")]
		target = [("cellar", "0020_alter_productlabelimage_side")]
		executor = MigrationExecutor(connection)
		executor.migrate(previous)
		try:
			old_apps = executor.loader.project_state(previous).apps
			cellar = old_apps.get_model("cellar", "Cellar").objects.create(name="Existing label cellar")
			style = old_apps.get_model("cellar", "Style").objects.create(name="Existing label style", cellar=cellar)
			product = old_apps.get_model("cellar", "Product").objects.create(cellar=cellar, style=style, name="Existing label wine")
			old_images = old_apps.get_model("cellar", "ProductLabelImage").objects
			front = old_images.create(product=product, side="front", image="labels/front.jpg")
			back = old_images.create(product=product, side="back", image="labels/back.jpg")
			executor = MigrationExecutor(connection)
			executor.migrate(target)
			new_images = executor.loader.project_state(target).apps.get_model("cellar", "ProductLabelImage").objects
			self.assertEqual(new_images.get(pk=front.pk).image.name, "labels/front.jpg")
			self.assertEqual(new_images.get(pk=back.pk).image.name, "labels/back.jpg")
			for side in ("front_left", "front_right", "back_left", "back_right"):
				new_images.create(product_id=product.pk, side=side, image=f"labels/{side}.jpg")
			self.assertEqual(new_images.filter(product_id=product.pk).count(), 6)
		finally:
			executor = MigrationExecutor(connection)
			executor.migrate(executor.loader.graph.leaf_nodes())


class ProductBarcodeMigrationTests(TransactionTestCase):
	def test_upgrade_preserves_existing_products(self):
		previous = [("cellar", "0020_alter_productlabelimage_side")]
		target = [("cellar", "0021_product_barcode")]
		executor = MigrationExecutor(connection)
		executor.migrate(previous)
		try:
			old_apps = executor.loader.project_state(previous).apps
			cellar = old_apps.get_model("cellar", "Cellar").objects.create(name="Existing barcode cellar")
			style = old_apps.get_model("cellar", "Style").objects.create(name="Existing barcode style", cellar=cellar)
			product = old_apps.get_model("cellar", "Product").objects.create(cellar=cellar, style=style, name="Existing barcode wine", year="NV")
			executor = MigrationExecutor(connection)
			executor.migrate(target)
			new_products = executor.loader.project_state(target).apps.get_model("cellar", "Product").objects
			upgraded = new_products.get(pk=product.pk)
			self.assertEqual((upgraded.name, upgraded.year, upgraded.barcode), ("Existing barcode wine", "NV", ""))
		finally:
			executor = MigrationExecutor(connection)
			executor.migrate(executor.loader.graph.leaf_nodes())


class DefaultCellarBootstrapTests(TestCase):
	def test_main_navigation_hides_cellars_but_keeps_racks(self):
		owner = User.objects.create_user(username="single-cellar-navigation-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		self.client.force_login(owner)
		for path in ("/cellar/r", "/cellar/cellar/list/"):
			with self.subTest(path=path):
				response = self.client.get(path)
				self.assertEqual(response.status_code, 200)
				self.assertContains(response, '<meta name="viewport" content="width=device-width, initial-scale=1">')
				navigation = response.content.decode().split("</nav>", 1)[0]
				self.assertNotIn(">Cellars</a>", navigation)
				self.assertNotIn("/cellar/cellar/set/", navigation)
				self.assertIn("Racks", navigation)
		self.assertTrue(Cellar.objects.filter(pk=cellar.pk, name="My Cellar").exists())
		self.assertTrue(Rack.objects.filter(cellar=cellar, name="Default Rack").exists())

	def test_cellar_links_are_hidden_in_saved_dropdowns(self):
		owner = User.objects.create_user(username="nested-cellar-navigation-user")
		create_default_cellar_and_rack(owner)
		menu = Menu.objects.get(name="OurCellar")
		parent = MenuItem.objects.create(menu=menu, name="Manage", order=50)
		MenuItem.objects.create(menu=menu, parent=parent, function=Function.objects.get(namespace="cellar", name="cellar-list"), name="Cellar Settings", order=1)
		MenuItem.objects.create(menu=menu, parent=parent, function=Function.objects.get(namespace="cellar", name="rack-list"), name="Rack Settings", order=2)
		self.client.force_login(owner)
		response = self.client.get("/cellar/r")
		self.assertContains(response, "Rack Settings")
		self.assertNotContains(response, "Cellar Settings")
		self.assertTrue(MenuItem.objects.filter(parent=parent, name="Cellar Settings").exists())

	def test_setup_page_offers_rack_creation_without_cellar_controls(self):
		owner = User.objects.create_user(username="single-cellar-setup-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		Rack.objects.filter(cellar=cellar).delete()
		self.client.force_login(owner)
		response = self.client.get("/cellar/r")
		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'href="/cellar/rack/add/">Create rack</a>')
		self.assertNotContains(response, "Create a cellar")
		self.assertTrue(Cellar.objects.filter(pk=cellar.pk).exists())

	def test_ha_cellar_brand_in_app_and_admin(self):
		owner = User.objects.create_superuser(username="brand-admin-user", password="test-password")
		create_default_cellar_and_rack(owner)
		self.client.force_login(owner)
		self.assertContains(self.client.get("/cellar/r"), 'class="navbar-brand" href="/cellar/r">HA Cellar</a>')
		admin_role = Role.objects.get(name="Admin", namespace="cellar")
		self.client.get(f"/help/role/{admin_role.pk}/")
		admin_page = self.client.get("/admin/")
		self.assertContains(admin_page, "HA Cellar Admin")
		self.assertContains(admin_page, "HA Cellar Administration")

	def test_brand_migration_preserves_custom_menu_names(self):
		owner = User.objects.create_user(username="brand-upgrade-user")
		create_default_cellar_and_rack(owner)
		menu = Menu.objects.get(name="OurCellar")
		menu.brand = "OurCellar"
		menu.save(update_fields=["brand"])
		custom_menu = Menu.objects.create(name="Custom Menu", brand="Custom Brand", brand_target="cellar:home")
		role = Role.objects.get(name="Full Access", namespace="cellar")
		migration = import_module("cellar.migrations.0009_rename_ui_brand")
		migration.rename_ui_brand(apps, SimpleNamespace(connection=connection))
		migration.rename_ui_brand(apps, SimpleNamespace(connection=connection))
		menu.refresh_from_db()
		custom_menu.refresh_from_db()
		role.refresh_from_db()
		self.assertEqual(menu.brand, "HA Cellar")
		self.assertEqual(custom_menu.brand, "Custom Brand")
		self.assertEqual(role.menu_id, menu.pk)

	def test_cell_capacity_limits_positions_and_preserves_second_bottle(self):
		owner = User.objects.create_user(username="capacity-model-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		location = Location.objects.get(rack=rack, row=1, column=1)
		self.assertEqual(location.capacity, 2)
		self.assertEqual(len(location.inventories), 2)
		style = Style.objects.create(name="Capacity Model Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Capacity Model Wine", style=style)
		bottle = Inventory.objects.create(cellar=cellar, product=product)
		location.inventory2 = bottle
		location.save(update_fields=["inventory2"])
		with self.assertRaises(IntegrityError), transaction.atomic():
			Location.objects.filter(pk=location.pk).update(capacity=1)
		location.refresh_from_db()
		self.assertEqual(location.capacity, 2)
		self.assertEqual(location.inventory2_id, bottle.pk)
		location.inventory2 = None
		location.capacity = 1
		location.save(update_fields=["inventory2", "capacity"])
		self.assertEqual(len(location.inventories), 1)

	def test_configure_capacities_for_new_and_existing_cells(self):
		owner = User.objects.create_user(username="rack-capacity-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		self.client.force_login(owner)
		url = f"/cellar/rack/configure/{rack.pk}/"
		page = self.client.get(url)
		self.assertContains(page, 'aria-label="New cell capacity"')
		self.assertContains(page, 'aria-label="Rack cell click mode"')
		self.assertContains(page, 'id="click-mode-1"')
		self.assertContains(page, 'id="click-mode-2"')
		self.assertContains(page, 'id="click-mode-disable"')
		self.assertNotContains(page, 'id="cellSettingsModal"')
		response = self.client.post(url, {"action": "ar", "new_capacity": "1"})
		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'id="new-capacity-1" value="1" checked')
		self.assertEqual(Location.objects.get(rack=rack, row=2, column=1).capacity, 1)
		self.assertEqual(self.client.post(url, {"action": "ac", "new_capacity": "2"}).status_code, 200)
		self.assertEqual(set(Location.objects.filter(rack=rack, column=2).values_list("capacity", flat=True)), {2})
		mode_response = self.client.post(url, {
			"action": "update_cell", "cellid": Location.objects.get(rack=rack, row=1, column=1).pk,
			"cell_capacity": "2", "click_mode": "disable",
		})
		self.assertContains(mode_response, 'id="click-mode-disable" value="disable" checked')
		location = Location.objects.get(rack=rack, row=1, column=2)
		response = self.client.post(url, {"action": "update_cell", "cellid": location.pk, "cell_capacity": "1", "cell_active": "on"})
		self.assertEqual(response.status_code, 200)
		location.refresh_from_db()
		self.assertEqual(location.capacity, 1)
		self.assertTrue(location.active)
		self.assertEqual(self.client.post(url, {"action": "update_cell", "cellid": location.pk, "cell_capacity": "2", "cell_active": "on"}).status_code, 200)
		location.refresh_from_db()
		self.assertEqual(location.capacity, 2)
		self.assertEqual(self.client.post(url, {"action": "update_cell", "cellid": location.pk, "cell_capacity": "1"}).status_code, 200)
		location.refresh_from_db()
		self.assertEqual(location.capacity, 1)
		self.assertFalse(location.active)
		self.assertEqual(self.client.post(url, {"action": "update_cell", "cellid": location.pk, "cell_capacity": "2", "cell_active": "on"}).status_code, 200)
		location.refresh_from_db()
		self.assertEqual(location.capacity, 2)
		self.assertTrue(location.active)
		self.assertEqual(self.client.post(url, {"action": "ar", "new_capacity": "3"}).status_code, 400)
		self.assertEqual(self.client.post(url, {"action": "update_cell", "cellid": location.pk, "cell_capacity": "0"}).status_code, 400)
		other_rack = Rack.objects.create(cellar=cellar, name="Other Capacity Rack")
		other_cell = Location.objects.get(rack=other_rack, row=1, column=1)
		self.assertEqual(self.client.post(url, {"action": "update_cell", "cellid": other_cell.pk, "cell_capacity": "1"}).status_code, 404)
		other_cell.refresh_from_db()
		self.assertEqual(other_cell.capacity, 2)

	def test_rack_wled_settings_validate_and_require_cellar_access(self):
		owner = User.objects.create_user(username="rack-wled-settings-owner")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		url = f"/cellar/rack/{rack.pk}/wled/"
		self.assertEqual(self.client.get(url).status_code, 200)
		self.assertContains(self.client.get(f"/cellar/rack/configure/{rack.pk}/"), f'href="{url}"')
		data = {
			"enabled": "on", "address": "192.168.1.20", "x_segment": 0, "y_segment": 1,
			"x_start": 2, "y_start": 8, "x_step": 2, "y_step": -1, "leds_per_cell": 20, "brightness": 64,
		}
		response = self.client.post(url, data)
		self.assertEqual(response.status_code, 302)
		settings_record = RackWLEDSettings.objects.get(rack=rack)
		self.assertTrue(settings_record.enabled)
		self.assertEqual((settings_record.address, settings_record.y_step, settings_record.leds_per_cell), ("192.168.1.20", -1, 20))
		with patch("cellar.views.sync_pick_lights") as sync:
			response = self.client.post(url, dict(data, action="test"))
			self.assertRedirects(response, url, fetch_redirect_response=False)
			sync.assert_called_once_with(settings_record, row=1, column=1)
		with patch("cellar.views.sync_pick_lights", side_effect=WLEDError("Controller offline")):
			response = self.client.post(url, dict(data, action="test"), follow=True)
			self.assertContains(response, "Controller offline")
		for field, value in (("address", "127.0.0.1"), ("y_segment", 0), ("x_step", 0),
							 ("leds_per_cell", 0), ("leds_per_cell", 501)):
			with self.subTest(field=field):
				invalid = dict(data, **{field: value})
				response = self.client.post(url, invalid)
				self.assertEqual(response.status_code, 200)
				self.assertIn(field, response.context["form"].errors)
		read_only = Role.objects.get(name="Read Only", namespace="cellar")
		self.client.get(f"/help/role/{read_only.pk}/")
		self.assertEqual(self.client.get(url).status_code, 403)
		self.assertEqual(self.client.post(url, data).status_code, 403)

	def test_default_cell_highlight_matches_twenty_led_section(self):
		owner = User.objects.create_user(username="wled-run-default-owner")
		create_default_cellar_and_rack(owner)
		rack = Rack.objects.get(cellar__owner=owner)
		settings = RackWLEDSettings.objects.create(rack=rack, address="192.168.1.20")
		self.assertEqual((settings.leds_per_cell, settings.x_step, settings.y_step), (20, 20, 20))

	def test_wled_tracks_next_reserved_cell_and_clears_after_picking(self):
		owner = User.objects.create_user(username="rack-wled-picking-owner")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		settings_record = RackWLEDSettings.objects.create(rack=rack, enabled=True, address="192.168.1.20")
		style = Style.objects.create(name="WLED Pick Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="WLED Pick Wine", style=style)
		pick_list = Request.objects.create(cellar=cellar)
		first_bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.RESERVED, request=pick_list)
		second_bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.RESERVED, request=pick_list)
		first_location = Location.objects.get(rack=rack, row=1, column=1)
		first_location.inventory = first_bottle
		first_location.save(update_fields=["inventory"])
		second_location = Location.objects.create(rack=rack, row=2, column=2, inventory=second_bottle)
		RequestInventory.objects.create(request=pick_list, location=first_location, inventory=first_bottle)
		RequestInventory.objects.create(request=pick_list, location=second_location, inventory=second_bottle)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		page = self.client.get(f"/cellar/request/pick/{pick_list.pk}/")
		self.assertContains(page, 'id="wled-status"')
		self.assertContains(page, 'id="wled-refresh"')
		self.assertContains(page, 'id="wled-off"')
		self.assertContains(page, 'id="wled-legend"')
		self.assertContains(page, 'id="pick-light-colors"')
		self.assertEqual(page.context["pick_light_colors"], [color["hex"] for color in PICK_LIGHT_COLORS])
		self.assertContains(page, f'data-pick-cell-row="{second_location.row}" data-pick-cell-column="{second_location.column}"')
		self.assertContains(page, 'data-pick-row="2"')
		self.assertContains(page, 'data-pick-column="2"')
		self.assertContains(page, 'if (!reloadAfterPick) updatePickHighlights();')
		self.assertContains(page, "result.total > result.cells.length")
		self.assertContains(page, "cell.color_name")
		url = f"/cellar/rack/{rack.pk}/wled/sync/"
		with patch("cellar.views.sync_pick_lights") as sync:
			response = self.client.post(url, {"request_id": pick_list.pk})
			self.assertEqual(response.json(), {
				"status": "OK", "row": 2, "column": 2, "total": 2,
				"cells": [
					{"row": 2, "column": 2, "color": PICK_LIGHT_COLORS[0]["hex"], "color_name": PICK_LIGHT_COLORS[0]["name"]},
					{"row": 1, "column": 1, "color": PICK_LIGHT_COLORS[1]["hex"], "color_name": PICK_LIGHT_COLORS[1]["name"]},
				],
			})
			sync.assert_called_with(settings_record, cells=[(2, 2), (1, 1)])
			pick = self.client.post(
				f"/cellar/pick/{second_location.pk}/",
				data=json.dumps({"payload": {"slot": 1, "request": pick_list.pk}}),
				content_type="application/json", HTTP_X_REQUESTED_WITH="XMLHttpRequest",
			)
			self.assertEqual(pick.status_code, 200)
			response = self.client.post(url, {"request_id": pick_list.pk})
			self.assertEqual(response.json()["cells"], [
				{"row": 1, "column": 1, "color": PICK_LIGHT_COLORS[0]["hex"], "color_name": PICK_LIGHT_COLORS[0]["name"]},
			])
			sync.assert_called_with(settings_record, cells=[(1, 1)])
			pick = self.client.post(
				f"/cellar/pick/{first_location.pk}/",
				data=json.dumps({"payload": {"slot": 1, "request": pick_list.pk}}),
				content_type="application/json", HTTP_X_REQUESTED_WITH="XMLHttpRequest",
			)
			self.assertEqual(pick.status_code, 200)
			response = self.client.post(url, {"request_id": pick_list.pk})
			self.assertEqual(response.json(), {"status": "OK", "row": None, "column": None, "cells": [], "total": 0})
			sync.assert_called_with(settings_record)

	def test_wled_sync_highlights_at_most_six_pending_cells_and_reports_total(self):
		owner = User.objects.create_user(username="rack-wled-six-cell-owner")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		settings_record = RackWLEDSettings.objects.create(rack=rack, enabled=True, address="192.168.1.20")
		style = Style.objects.create(name="WLED Six Cell Style", cellar=cellar)
		pick_list = Request.objects.create(cellar=cellar)
		locations = [Location.objects.get(rack=rack, row=1, column=1)]
		for coordinate in range(2, 8):
			locations.append(Location.objects.create(rack=rack, row=coordinate, column=coordinate))
		for location in locations:
			product = Product.objects.create(cellar=cellar, name=f"Cell {location.column}", style=style)
			bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.RESERVED, request=pick_list)
			location.inventory = bottle
			location.save(update_fields=["inventory"])
			RequestInventory.objects.create(request=pick_list, location=location, inventory=bottle)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		with patch("cellar.views.sync_pick_lights") as sync:
			response = self.client.post(f"/cellar/rack/{rack.pk}/wled/sync/", {"request_id": pick_list.pk})
		self.assertEqual(response.status_code, 200)
		payload = response.json()
		self.assertEqual(payload["total"], 7)
		self.assertEqual(len(payload["cells"]), 6)
		self.assertEqual([(cell["row"], cell["column"]) for cell in payload["cells"]], [
			(7, 7), (6, 6), (5, 5), (4, 4), (3, 3), (2, 2),
		])
		self.assertEqual([cell["color"] for cell in payload["cells"]], [color["hex"] for color in PICK_LIGHT_COLORS])
		sync.assert_called_once_with(settings_record, cells=[(coordinate, coordinate) for coordinate in range(7, 1, -1)])
		pick_response = self.client.post(
			f"/cellar/pick/{locations[-1].pk}/",
			data=json.dumps({"payload": {"slot": 1, "request": pick_list.pk}}),
			content_type="application/json", HTTP_X_REQUESTED_WITH="XMLHttpRequest",
		)
		self.assertEqual(pick_response.status_code, 200)
		with patch("cellar.views.sync_pick_lights") as sync:
			response = self.client.post(f"/cellar/rack/{rack.pk}/wled/sync/", {"request_id": pick_list.pk})
		self.assertEqual(response.json()["total"], 6)
		self.assertEqual([(cell["row"], cell["column"]) for cell in response.json()["cells"]], [
			(coordinate, coordinate) for coordinate in range(6, 0, -1)
		])
		self.assertEqual(response.json()["cells"][0]["color"], PICK_LIGHT_COLORS[0]["hex"])
		sync.assert_called_once_with(settings_record, cells=[(coordinate, coordinate) for coordinate in range(6, 0, -1)])

	def test_pick_highlight_data_handles_shared_coordinates_without_wled(self):
		owner = User.objects.create_user(username="pick-highlight-shared-coordinates")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Pick Highlight Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Pick Highlight Wine", style=style)
		pick_list = Request.objects.create(cellar=cellar)
		for row, column in ((1, 1), (2, 1), (2, 2)):
			location, _ = Location.objects.get_or_create(rack=rack, row=row, column=column)
			bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.RESERVED, request=pick_list)
			location.inventory = bottle
			location.save(update_fields=["inventory"])
			RequestInventory.objects.create(request=pick_list, location=location, inventory=bottle)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		page = self.client.get(f"/cellar/request/pick/{pick_list.pk}/")
		self.assertEqual(page.status_code, 200)
		self.assertEqual(page.context["pick_light_colors"], [color["hex"] for color in PICK_LIGHT_COLORS])
		self.assertEqual([(cell.row, cell.column) for cell in page.context["cells"]], [(2, 1), (2, 2), (1, 1)])
		self.assertContains(page, 'data-pick-row="2"', count=1)
		self.assertContains(page, 'data-pick-column="1"', count=1)
		self.assertContains(page, 'colors.get(coordinate).push(color)')
		self.assertContains(page, 'linear-gradient(to right,')
		self.assertNotContains(page, 'id="wled-status"')

	def test_wled_sync_handles_offline_and_rejects_unauthorized_requests(self):
		owner = User.objects.create_user(username="rack-wled-offline-owner")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		RackWLEDSettings.objects.create(rack=rack, enabled=True, address="192.168.1.20")
		pick_list = Request.objects.create(cellar=cellar)
		style = Style.objects.create(name="WLED Offline Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="WLED Offline Wine", style=style)
		bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.RESERVED, request=pick_list)
		location = Location.objects.get(rack=rack, row=1, column=1)
		location.inventory = bottle
		location.save(update_fields=["inventory"])
		RequestInventory.objects.create(request=pick_list, location=location, inventory=bottle)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		url = f"/cellar/rack/{rack.pk}/wled/sync/"
		self.assertEqual(self.client.get(url).status_code, 405)
		self.assertEqual(self.client.post(url, {"request_id": "invalid"}).status_code, 400)
		with patch("cellar.views.sync_pick_lights", side_effect=WLEDError("Controller offline")):
			response = self.client.post(url, {"request_id": pick_list.pk})
		self.assertEqual(response.status_code, 502)
		self.assertEqual(response.json()["message"], "Controller offline")
		with patch("cellar.views.sync_pick_lights", side_effect=WLEDError("Controller offline")):
			pick = self.client.post(
				f"/cellar/pick/{location.pk}/",
				data=json.dumps({"payload": {"slot": 1, "request": pick_list.pk}}),
				content_type="application/json", HTTP_X_REQUESTED_WITH="XMLHttpRequest",
			)
		self.assertEqual(pick.status_code, 200)
		bottle.refresh_from_db()
		self.assertEqual(bottle.status, Inventory.SUPPLIED)
		other_owner = User.objects.create_user(username="rack-wled-other-owner")
		other_cellar = Cellar.objects.create(name="Other WLED Cellar", owner=other_owner)
		other_rack = Rack.objects.create(cellar=other_cellar, name="Other WLED Rack")
		RackWLEDSettings.objects.create(rack=other_rack, enabled=True, address="192.168.1.21")
		other_list = Request.objects.create(cellar=other_cellar)
		self.assertEqual(self.client.post(f"/cellar/rack/{other_rack.pk}/wled/sync/", {"request_id": other_list.pk}).status_code, 404)
		self.assertEqual(self.client.get(f"/cellar/rack/{other_rack.pk}/wled/").status_code, 404)
		read_only = Role.objects.get(name="Read Only", namespace="cellar")
		self.client.get(f"/help/role/{read_only.pk}/")
		with patch("cellar.views.sync_pick_lights") as sync:
			self.assertEqual(self.client.post(url, {"request_id": pick_list.pk}).status_code, 403)
			sync.assert_not_called()

	def test_wled_sync_requires_csrf(self):
		owner = User.objects.create_user(username="rack-wled-csrf-owner")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		RackWLEDSettings.objects.create(rack=rack, enabled=True, address="192.168.1.20")
		pick_list = Request.objects.create(cellar=cellar)
		client = Client(enforce_csrf_checks=True)
		client.force_login(owner)
		client.get("/cellar/r")
		url = f"/cellar/rack/{rack.pk}/wled/sync/"
		with patch("cellar.views.sync_pick_lights") as sync:
			self.assertEqual(client.post(url, {"request_id": pick_list.pk}).status_code, 403)
			sync.assert_not_called()
			token = client.cookies["csrftoken"].value
			self.assertEqual(client.post(url, {"request_id": pick_list.pk}, HTTP_X_CSRFTOKEN=token).status_code, 200)
			sync.assert_called_once()

	def test_inventory_popup_can_highlight_only_an_active_cell_in_the_active_cellar(self):
		owner = User.objects.create_user(username="wled-cell-highlight-owner")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		settings_record = RackWLEDSettings.objects.create(rack=rack, enabled=True, address="192.168.1.20")
		cell = Location.objects.get(rack=rack, row=1, column=1)
		self.client.force_login(owner)
		page = self.client.get("/cellar/r")
		self.assertContains(page, "const wledEnabled = true;")
		with patch("cellar.views.sync_pick_lights") as sync:
			response = self.client.post("/cellar/rack/wled/highlight/", {"cell_id": cell.pk})
		self.assertEqual(response.json(), {"status": "OK", "row": 1, "column": 1})
		sync.assert_called_once_with(settings_record, row=1, column=1)
		other_cellar = Cellar.objects.create(name="Other Highlight Cellar", owner=owner)
		other_rack = Rack.objects.create(cellar=other_cellar, name="Other Highlight Rack")
		other_cell = Location.objects.get(rack=other_rack, row=1, column=1)
		with patch("cellar.views.sync_pick_lights") as sync:
			self.assertEqual(self.client.post("/cellar/rack/wled/highlight/", {"cell_id": other_cell.pk}).status_code, 404)
			sync.assert_not_called()
		read_only = Role.objects.get(name="Read Only", namespace="cellar")
		self.client.get(f"/help/role/{read_only.pk}/")
		with patch("cellar.views.sync_pick_lights") as sync:
			self.assertEqual(self.client.post("/cellar/rack/wled/highlight/", {"cell_id": cell.pk}).status_code, 403)
			sync.assert_not_called()

	def test_wled_cell_highlight_requires_csrf_and_reports_controller_errors(self):
		owner = User.objects.create_user(username="wled-highlight-csrf-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		RackWLEDSettings.objects.create(rack=rack, enabled=True, address="192.168.1.20")
		cell = Location.objects.get(rack=rack, row=1, column=1)
		client = Client(enforce_csrf_checks=True)
		client.force_login(owner)
		client.get("/cellar/r")
		url = "/cellar/rack/wled/highlight/"
		with patch("cellar.views.sync_pick_lights") as sync:
			self.assertEqual(client.post(url, {"cell_id": cell.pk}).status_code, 403)
			sync.assert_not_called()
			token = client.cookies["csrftoken"].value
			response = client.post(url, {"cell_id": cell.pk}, HTTP_X_CSRFTOKEN=token)
			self.assertEqual(response.status_code, 200)
			self.assertEqual(sync.call_count, 1)
		with patch("cellar.views.sync_pick_lights", side_effect=WLEDError("Controller offline")):
			response = client.post(url, {"cell_id": cell.pk}, HTTP_X_CSRFTOKEN=token)
		self.assertEqual(response.status_code, 502)
		self.assertEqual(response.json()["message"], "Controller offline")

	def test_configure_adds_columns_on_either_edge_preserving_bottles(self):
		owner = User.objects.create_user(username="rack-insert-column-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		other_rack = Rack.objects.create(cellar=cellar, name="Unchanged Insert Rack")
		other_cell = Location.objects.get(rack=other_rack, row=1, column=1)
		style = Style.objects.create(name="Insert Column Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Insert Column Wine", style=style)
		in_stock = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.INSTOCK)
		pick_list = Request.objects.create(cellar=cellar)
		reserved = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.RESERVED, request=pick_list)
		first_cell = Location.objects.get(rack=rack, row=1, column=1)
		first_cell.inventory = in_stock
		first_cell.save(update_fields=["inventory"])
		second_cell = Location.objects.create(rack=rack, row=2, column=2, inventory2=reserved)
		link = RequestInventory.objects.create(request=pick_list, location=second_cell, inventory=reserved)
		InventoryLocation.objects.create(cellar=cellar, location=second_cell, inventory=reserved)
		self.client.force_login(owner)
		url = f"/cellar/rack/configure/{rack.pk}/"
		page = self.client.get(url)
		self.assertContains(page, "Add column left")
		self.assertContains(page, "Add column right")

		response = self.client.post(url, {"action": "acl", "new_capacity": "disable"})
		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'id="new-capacity-disable" value="disable" checked')
		self.assertEqual(Location.objects.filter(rack=rack, column=1, active=False).count(), 2)
		first_cell.refresh_from_db()
		second_cell.refresh_from_db()
		link.refresh_from_db()
		other_cell.refresh_from_db()
		self.assertEqual((first_cell.row, first_cell.column, first_cell.inventory_id), (1, 2, in_stock.pk))
		self.assertEqual((second_cell.row, second_cell.column, second_cell.inventory2_id), (2, 3, reserved.pk))
		self.assertEqual(link.location_id, second_cell.pk)
		self.assertTrue(InventoryLocation.objects.filter(inventory=reserved, location=second_cell).exists())
		self.assertEqual(other_cell.column, 1)

		response = self.client.post(url, {"action": "ac", "new_capacity": "1"})
		self.assertEqual(response.status_code, 200)
		self.assertEqual(Location.objects.filter(rack=rack, column=4, active=True, capacity=1).count(), 2)
		first_cell.refresh_from_db()
		second_cell.refresh_from_db()
		self.assertEqual((first_cell.column, second_cell.column), (2, 3))
		self.assertEqual(self.client.post(url, {"action": "acl", "new_capacity": "3"}).status_code, 400)
		first_cell.refresh_from_db()
		self.assertEqual(first_cell.column, 2)
		with patch("cellar.models.Location.save", side_effect=IntegrityError("Unable to create cell")):
			with self.assertRaises(IntegrityError):
				self.client.post(url, {"action": "acl", "new_capacity": "2"})
		first_cell.refresh_from_db()
		second_cell.refresh_from_db()
		self.assertEqual((first_cell.column, second_cell.column), (2, 3))
		self.assertEqual(self.client.post(url, {"action": "acl", "new_capacity": "2"}).status_code, 200)
		self.assertEqual(Location.objects.filter(rack=rack, column=1, active=True, capacity=2).count(), 2)
		first_cell.refresh_from_db()
		second_cell.refresh_from_db()
		self.assertEqual((first_cell.column, second_cell.column), (3, 4))

	def test_rack_capacity_and_disabled_new_cells(self):
		owner = User.objects.create_user(username="rack-total-capacity-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		self.client.force_login(owner)
		url = f"/cellar/rack/configure/{rack.pk}/"
		page = self.client.get(url)
		self.assertContains(page, 'id="new-capacity-disable"')
		first_cell = Location.objects.get(rack=rack, row=1, column=1)
		response = self.client.post(url, {
			"action": "update_cell", "cellid": first_cell.pk,
			"cell_capacity": "1", "cell_active": "on",
		})
		self.assertEqual(response.status_code, 200)
		self.assertEqual(self.client.post(url, {"action": "ar", "new_capacity": "2"}).status_code, 200)
		response = self.client.post(url, {"action": "ac", "new_capacity": "disable"})
		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'id="new-capacity-disable" value="disable" checked')
		self.assertEqual(Location.objects.filter(rack=rack, column=2, active=False).count(), 2)
		response = self.client.post(url, {"action": "ar", "new_capacity": "disable"})
		self.assertEqual(response.status_code, 200)
		self.assertEqual(Location.objects.filter(rack=rack, row=3, active=False).count(), 2)

		list_page = self.client.get("/cellar/rack/list/")
		self.assertContains(list_page, "Bottle capacity")
		row = next(row for row in list_page.context["table"].rows if row.record.pk == rack.pk)
		self.assertEqual(row.record.bottle_capacity, 3)
		self.assertEqual(row.get_cell("bottle_capacity"), 3)
		new_cell = Location.objects.get(rack=rack, row=3, column=1)
		response = self.client.post(url, {
			"action": "update_cell", "cellid": new_cell.pk,
			"cell_capacity": "1", "cell_active": "on", "new_capacity": "disable",
		})
		self.assertContains(response, 'id="new-capacity-disable" value="disable" checked')
		list_page = self.client.get("/cellar/rack/list/")
		row = next(row for row in list_page.context["table"].rows if row.record.pk == rack.pk)
		self.assertEqual(row.record.bottle_capacity, 4)
		Location.objects.filter(rack=rack).update(active=False)
		empty_rack = Rack.objects.create(cellar=cellar, name="Rack With No Cells")
		Location.objects.filter(rack=empty_rack).delete()
		list_page = self.client.get("/cellar/rack/list/")
		capacities = {row.record.pk: row.record.bottle_capacity for row in list_page.context["table"].rows}
		self.assertEqual(capacities[rack.pk], 0)
		self.assertEqual(capacities[empty_rack.pk], 0)

	def test_purchase_price_is_optional_and_still_creates_inventory(self):
		owner = User.objects.create_user(username="optional-purchase-price-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Optional Price Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Optional Price Wine", style=style)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		page = self.client.get(f"/cellar/purchase/add/{product.pk}/")
		self.assertEqual(page.status_code, 200)
		self.assertFalse(page.context["form"].fields["purchase_price"].required)
		response = self.client.post(
			f"/cellar/purchase/add/{product.pk}/",
			{
				"cellar": cellar.pk,
				"product": product.pk,
				"purchase_price": "",
				"purchased_by": "",
				"purchased_on": "2026-12-20 12:00:00",
				"volume": 3,
			},
		)
		self.assertRedirects(response, "/cellar/product/list/")
		purchase = Purchase.objects.get(product=product)
		self.assertIsNone(purchase.purchase_price)
		self.assertEqual(Inventory.objects.filter(purchase=purchase, status=Inventory.UNRACKED).count(), 3)

	def test_purchase_edit_limits_reductions_to_its_unracked_bottles(self):
		owner = User.objects.create_user(username="purchase-volume-limit-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Purchase Volume Limit Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Purchase Volume Limit Wine", style=style)
		purchase = Purchase.objects.create(cellar=cellar, product=product, volume=5)
		bottles = [Inventory.objects.create(cellar=cellar, product=product, purchase=purchase) for _ in range(5)]
		for bottle, status in zip(bottles, (Inventory.INSTOCK, Inventory.RESERVED, Inventory.SUPPLIED)):
			bottle.status = status
			bottle.save(update_fields=["status"])
		other_purchase = Purchase.objects.create(cellar=cellar, product=product, volume=4)
		for _ in range(4):
			Inventory.objects.create(cellar=cellar, product=product, purchase=other_purchase)
		self.assertEqual(Inventory.objects.filter(purchase=purchase, status=Inventory.UNRACKED).count(), 2)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		url = f"/cellar/purchase/{purchase.pk}/"
		page = self.client.get(url)
		self.assertEqual(page.status_code, 200)
		self.assertEqual(page.context["form"].instance.pk, purchase.pk)
		volume_field = page.context["form"]["volume"]
		self.assertEqual(volume_field.field.widget.input_type, "number")
		self.assertEqual(volume_field.field.widget.attrs["min"], 3)
		self.assertEqual(volume_field.field.widget.attrs["step"], 1)
		self.assertEqual(volume_field.value(), 5)
		self.assertIn('type="number"', str(volume_field))
		self.assertIn('min="3"', str(volume_field))
		self.assertIn('step="1"', str(volume_field))

		data = {
			"cellar": cellar.pk, "purchase_price": "", "purchased_by": "",
			"purchased_on": "2026-12-20", "volume": 2,
		}
		response = self.client.post(url, data)
		self.assertEqual(response.status_code, 200)
		self.assertFormError(response.context["form"], "volume", "Only unracked products can be removed from this purchase")
		purchase.refresh_from_db()
		self.assertEqual(purchase.volume, 5)
		self.assertEqual(Inventory.objects.filter(purchase=purchase, status=Inventory.UNRACKED).count(), 2)
		self.assertEqual(Inventory.objects.filter(purchase=other_purchase, status=Inventory.UNRACKED).count(), 4)

		for invalid in ("", "abc", "-1"):
			data["volume"] = invalid
			response = self.client.post(url, data)
			self.assertEqual(response.status_code, 200)
			self.assertIn("volume", response.context["form"].errors)
		purchase.refresh_from_db()
		self.assertEqual(purchase.volume, 5)

		bottles[3].status = Inventory.INSTOCK
		bottles[3].save(update_fields=["status"])
		data["volume"] = 3
		response = self.client.post(url, data)
		self.assertFormError(response.context["form"], "volume", "Only unracked products can be removed from this purchase")
		self.assertEqual(response.context["form"]["volume"].field.widget.attrs["min"], 4)
		bottles[3].status = Inventory.UNRACKED
		bottles[3].save(update_fields=["status"])

		data["volume"] = 3
		response = self.client.post(url, data)
		self.assertEqual(response.status_code, 302)
		purchase.refresh_from_db()
		self.assertEqual(purchase.volume, 3)
		self.assertEqual(Inventory.objects.filter(purchase=purchase, status=Inventory.UNRACKED).count(), 0)
		self.assertEqual(Inventory.objects.filter(purchase=purchase, status=Inventory.DELETED).count(), 2)
		self.assertEqual(self.client.get(url).context["form"]["volume"].field.widget.attrs["min"], 3)

		data["volume"] = 6
		self.assertEqual(self.client.post(url, data).status_code, 302)
		self.assertEqual(Inventory.objects.filter(purchase=purchase, status=Inventory.UNRACKED).count(), 3)
		other_url = f"/cellar/purchase/{other_purchase.pk}/"
		self.assertEqual(self.client.get(other_url).context["form"]["volume"].field.widget.attrs["min"], 0)
		data["volume"] = 0
		self.assertEqual(self.client.post(other_url, data).status_code, 302)
		other_purchase.refresh_from_db()
		self.assertEqual(other_purchase.volume, 0)
		self.assertEqual(Inventory.objects.filter(purchase=other_purchase, status=Inventory.UNRACKED).count(), 0)

	def test_configure_occupied_cell_requires_unrack_confirmation(self):
		owner = User.objects.create_user(username="rack-unrack-confirm-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		location = Location.objects.get(rack=rack, row=1, column=1)
		style = Style.objects.create(name="Rack Confirm Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Rack Confirm Wine", style=style)
		bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.INSTOCK)
		location.inventory = bottle
		location.save(update_fields=["inventory"])
		self.client.force_login(owner)
		url = f"/cellar/rack/configure/{rack.pk}/"

		page = self.client.get(url)
		self.assertContains(page, 'id="occupiedCellModal"')
		self.assertContains(page, "Unrack and apply")
		self.assertContains(page, ">Cancel</button>")

		blocked = self.client.post(url, {
			"action": "update_cell",
			"cellid": location.pk,
			"cell_capacity": str(location.capacity),
			"click_mode": "disable",
		})
		self.assertContains(blocked, "Cannot disable this cell while it contains a bottle")
		location.refresh_from_db()
		bottle.refresh_from_db()
		self.assertTrue(location.active)
		self.assertEqual(location.inventory_id, bottle.pk)
		self.assertEqual(bottle.status, Inventory.INSTOCK)

		confirmed = self.client.post(url, {
			"action": "unrack_cell",
			"cellid": location.pk,
			"cell_capacity": str(location.capacity),
			"click_mode": "disable",
		})
		self.assertContains(confirmed, "Bottle(s) unracked and the cell was updated")
		location.refresh_from_db()
		bottle.refresh_from_db()
		self.assertFalse(location.active)
		self.assertIsNone(location.inventory_id)
		self.assertEqual(bottle.status, Inventory.UNRACKED)

	def test_cannot_reduce_capacity_with_second_bottle_or_allocate_beyond_capacity(self):
		owner = User.objects.create_user(username="occupied-capacity-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		location = Location.objects.get(rack=rack, row=1, column=1)
		style = Style.objects.create(name="Occupied Capacity Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Occupied Capacity Wine", style=style)
		bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.RESERVED)
		location.inventory2 = bottle
		location.save(update_fields=["inventory2"])
		self.client.force_login(owner)
		url = f"/cellar/rack/configure/{rack.pk}/"
		response = self.client.post(url, {"action": "update_cell", "cellid": location.pk, "cell_capacity": "1", "cell_active": "on"})
		self.assertContains(response, "position 2 is occupied")
		location.refresh_from_db()
		self.assertEqual((location.capacity, location.inventory2_id), (2, bottle.pk))
		location.inventory2 = None
		location.capacity = 1
		location.save(update_fields=["inventory2", "capacity"])
		response = self.client.post(f"/cellar/rackproduct/{location.pk}/",
			data=f'{{"payload": {{"product_pk": {product.pk}, "slot": 2, "action": "allocate"}}}}',
			content_type="application/json", HTTP_X_REQUESTED_WITH="XMLHttpRequest")
		self.assertEqual(response.status_code, 400)
		location.refresh_from_db()
		self.assertIsNone(location.inventory2_id)

	def test_single_capacity_renders_one_slot_across_rack_views(self):
		owner = User.objects.create_user(username="single-slot-views-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		location = Location.objects.get(rack=rack, row=1, column=1)
		location.capacity = 1
		location.save(update_fields=["capacity"])
		style = Style.objects.create(name="Single Slot Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Single Slot Wine", style=style)
		bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.INSTOCK)
		location.inventory = bottle
		location.save(update_fields=["inventory"])
		self.client.force_login(owner)
		for path in ("/cellar/r", f"/cellar/rack/productview/{product.pk}/", "/cellar/request/pick/"):
			with self.subTest(path=path):
				response = self.client.get(path)
				self.assertEqual(response.status_code, 200)
				self.assertContains(response, "single-capacity")
				self.assertNotContains(response, f'id="slot-{location.pk}-2"')

	def test_rack_views_share_cell_pair_outline(self):
		owner = User.objects.create_user(username="rack-outline-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Outline Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Outline Wine", style=style)
		bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.INSTOCK)
		location = Location.objects.get(rack=rack, row=1, column=1)
		location.inventory = bottle
		location.save(update_fields=["inventory"])
		self.client.force_login(owner)
		for path in ("/cellar/r", f"/cellar/rack/productview/{product.pk}/?mode=allocate",
			f"/cellar/rack/productview/{product.pk}/?mode=unrack", "/cellar/request/pick/"):
			with self.subTest(path=path):
				response = self.client.get(path)
				self.assertEqual(response.status_code, 200)
				self.assertContains(response, 'class="cell-pair')
				self.assertContains(response, 'box-shadow: 0 0 0 1px #495057;')

	def test_admin_mode_is_staff_only_and_restricts_extracts(self):
		staff = User.objects.create_superuser(username="admin-mode-user", password="test-password")
		create_default_cellar_and_rack(staff)
		admin_role = Role.objects.get(name="Admin", namespace="cellar")
		self.assertTrue(UserRole.objects.filter(user=staff, role=admin_role).exists())
		self.client.force_login(staff)
		extract_paths = (
			"/cellar/product/export/", "/cellar/product/import/", "/cellar/style/export/",
			"/cellar/style/import/", "/cellar/csr/export/", "/cellar/csr/import/",
			"/cellar/inventory/stocktake/", "/cellar/inventory/insurance/", "/cellar/inventory/used/",
		)
		for path in (*extract_paths, "/admin/"):
			with self.subTest(mode="Full Access", path=path):
				self.assertEqual(self.client.get(path).status_code, 403)
		self.assertNotContains(self.client.get("/cellar/cellar/list/"), "Extracts")
		read_only_role = Role.objects.get(name="Read Only", namespace="cellar")
		self.client.get(f"/help/role/{read_only_role.pk}/")
		for path in (*extract_paths, "/admin/"):
			with self.subTest(mode="Read Only", path=path):
				self.assertEqual(self.client.get(path).status_code, 403)
		self.assertEqual(self.client.get(f"/help/role/{admin_role.pk}/").status_code, 302)
		page = self.client.get("/cellar/r")
		self.assertContains(page, "Access: Admin")
		self.assertContains(page, "Extracts")
		self.assertContains(page, 'href="/admin/">Admin</a>')
		for path in (*extract_paths, "/admin/"):
			with self.subTest(mode="Admin", path=path):
				self.assertEqual(self.client.get(path).status_code, 200)
		self.assertContains(self.client.get("/cellar/product/list/"), 'href="/cellar/product/add/"')
		self.assertContains(self.client.get("/cellar/cellar/list/"), "Extracts")
		ensure_cellar_roles(staff)
		self.assertTrue(UserRole.objects.get(user=staff, role=admin_role).active)
		regular = User.objects.create_user(username="non-admin-mode-user")
		ensure_cellar_roles(regular)
		self.assertFalse(UserRole.objects.filter(user=regular, role=admin_role).exists())
		UserRole.objects.create(user=regular, role=admin_role)
		self.client.force_login(regular)
		self.assertEqual(self.client.get(f"/help/role/{admin_role.pk}/").status_code, 403)
		self.assertTrue(UserRole.objects.get(user=regular, role__name="Full Access", role__namespace="cellar").active)

	def test_stocktake_and_insurance_exports_include_unracked_inventory(self):
		owner = User.objects.create_superuser(
			username="unracked-export-admin",
			email="unracked-export@example.com",
			password="test-password",
		)
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Unracked Export Style", cellar=cellar)
		product = Product.objects.create(
			cellar=cellar,
			name="Unracked Export Wine",
			year=2022,
			style=style,
			current_value="12.50",
		)
		unracked = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.UNRACKED)
		in_stock = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.INSTOCK)
		reserved = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.RESERVED)
		first_location = Location.objects.get(rack=rack, row=1, column=1)
		first_location.inventory = in_stock
		first_location.save(update_fields=["inventory"])
		second_location = Location.objects.create(rack=rack, row=1, column=2)
		second_location.inventory2 = reserved
		second_location.save(update_fields=["inventory2"])
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		admin_role = Role.objects.get(name="Admin", namespace="cellar")
		self.client.get(f"/help/role/{admin_role.pk}/")

		stocktake_rows = list(csv.reader(self.client.get("/cellar/inventory/stocktake/").content.decode().splitlines()))
		self.assertEqual(len(stocktake_rows), 4)
		unracked_rows = [row for row in stocktake_rows[1:] if row[3] == "Unracked"]
		self.assertEqual(len(unracked_rows), 1, stocktake_rows)
		self.assertEqual(unracked_rows[0][1:3], ["Unracked Export Wine", "2022"])
		self.assertEqual(unracked_rows[0][4:], ["", ""])
		self.assertTrue(any(row[3] == rack.name for row in stocktake_rows[1:]))

		insurance_rows = list(csv.reader(self.client.get("/cellar/inventory/insurance/").content.decode().splitlines()))
		self.assertEqual(len(insurance_rows), 2)
		self.assertEqual(insurance_rows[1][1:4], ["Unracked Export Wine", "2022", "3"])
		self.assertEqual(insurance_rows[1][4:], ["12.50", "37.50"])
		self.assertTrue(Inventory.objects.filter(pk=unracked.pk, status=Inventory.UNRACKED).exists())

	def test_used_export_shows_picked_bottles_until_returned(self):
		owner = User.objects.create_superuser(username="used-export-admin", password="test-password")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Used Export Style", cellar=cellar)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		admin_role = Role.objects.get(name="Admin", namespace="cellar")
		self.client.get(f"/help/role/{admin_role.pk}/")

		old_rack = Rack.objects.create(cellar=cellar, name="Old Used Export Rack")
		old_location = Location.objects.get(rack=old_rack, row=1, column=1)
		old_request = Request.objects.create(cellar=cellar, active=False)
		bottles = []
		for column, name in enumerate(("Kept Picked", "Return Unracked", "Return Original"), start=1):
			product = Product.objects.create(cellar=cellar, name=name, year=2020, style=style)
			bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.INSTOCK)
			location, _ = Location.objects.get_or_create(rack=rack, row=1, column=column)
			location.inventory = bottle
			location.save(update_fields=["inventory"])
			InventoryLocation.objects.create(cellar=cellar, location=location, inventory=bottle)
			payload = {"slot": 1}
			if column == 1:
				RequestInventory.objects.create(request=old_request, location=old_location, inventory=bottle)
			if column == 2:
				reservation = self.client.post(
					f"/cellar/request/product/{product.pk}/",
					data=json.dumps({"payload": {"volume": 1}}),
					content_type="application/json",
					HTTP_X_REQUESTED_WITH="XMLHttpRequest",
				)
				self.assertEqual(reservation.status_code, 200)
				payload["request"] = reservation.json()["request_id"]
			response = self.client.post(
				f"/cellar/pick/{location.pk}/",
				data=json.dumps({"payload": payload}),
				content_type="application/json",
				HTTP_X_REQUESTED_WITH="XMLHttpRequest",
			)
			self.assertEqual(response.status_code, 200)
			bottles.append(bottle)

		orphan_product = Product.objects.create(cellar=cellar, name="Missing History", year=2021, style=style)
		Inventory.objects.create(cellar=cellar, product=orphan_product, status=Inventory.SUPPLIED)
		legacy_product = Product.objects.create(cellar=cellar, name="Legacy Location", year=2021, style=style)
		legacy_bottle = Inventory.objects.create(product=legacy_product, status=Inventory.SUPPLIED)
		legacy_location = Location.objects.get(rack=rack, row=1, column=1)
		InventoryLocation.objects.create(cellar=cellar, location=legacy_location, inventory=legacy_bottle)
		request_product = Product.objects.create(cellar=cellar, name="Legacy Pick List", year=2021, style=style)
		legacy_request = Request.objects.create(cellar=cellar)
		request_bottle = Inventory.objects.create(product=request_product, status=Inventory.SUPPLIED, request=legacy_request)
		RequestInventory.objects.create(request=legacy_request, location=legacy_location, inventory=request_bottle)
		RequestInventory.objects.create(request=legacy_request, location=legacy_location, inventory=request_bottle)
		other_cellar = Cellar.objects.create(name="Other Used Export Cellar", owner=owner)
		other_product = Product.objects.create(cellar=other_cellar, name="Other Cellar Wine", style=style)
		Inventory.objects.create(cellar=other_cellar, product=other_product, status=Inventory.SUPPLIED)
		Inventory.objects.create(cellar=cellar, product=other_product, status=Inventory.INSTOCK)

		bottles[0].last_actioned = timezone.now() - timedelta(days=40)
		bottles[0].save(update_fields=["last_actioned"])

		response = self.client.get("/cellar/inventory/used/")
		self.assertEqual(response.status_code, 200)
		rows = list(csv.reader(response.content.decode().splitlines()))
		self.assertEqual(rows[0], ["Cellar", "Product", "Year", "Rack", "last_actioned"])
		self.assertCountEqual([row[1] for row in rows[1:]], [
			"Kept Picked", "Return Unracked", "Return Original", "Missing History", "Legacy Location", "Legacy Pick List",
		])
		filtered = self.client.get(
			"/cellar/inventory/used/",
			{"from": (timezone.now() - timedelta(days=30)).date().isoformat()},
		)
		filtered_rows = list(csv.reader(filtered.content.decode().splitlines()))
		self.assertNotIn("Kept Picked", [row[1] for row in filtered_rows[1:]])

		for row in rows[1:]:
			self.assertEqual(row[0], cellar.name)
			self.assertEqual(row[3], "" if row[1] == "Missing History" else rack.name)
			self.assertTrue(row[4])

		for bottle, destination in zip(bottles[1:], ("unracked", "original")):
			response = self.client.post(
				f"/cellar/request/return/{bottle.pk}/", {"destination": destination},
			)
			self.assertEqual(response.status_code, 302)
		rows = list(csv.reader(self.client.get("/cellar/inventory/used/").content.decode().splitlines()))
		self.assertCountEqual([row[1] for row in rows[1:]], [
			"Kept Picked", "Missing History", "Legacy Location", "Legacy Pick List",
		])

	def test_location_cannot_assign_the_same_bottle_to_two_slots(self):
		owner = User.objects.create_user(username="rack-slot-constraint-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Rack Slot Constraint Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Rack Slot Constraint Wine", style=style)
		bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.INSTOCK)
		location = Location.objects.get(rack=rack, row=1, column=1)
		location.inventory = bottle
		location.save(update_fields=["inventory"])
		other_location = Location.objects.create(rack=rack, row=1, column=2)
		with self.assertRaises(IntegrityError):
			with transaction.atomic():
				other_location.inventory = bottle
				other_location.save(update_fields=["inventory"])
		with self.assertRaises(IntegrityError):
			with transaction.atomic():
				location.inventory2 = bottle
				location.save(update_fields=["inventory2"])

	def test_product_create_saves_front_and_back_label_images(self):
		owner = User.objects.create_user(username="saved-label-create-owner")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Saved Create Label Style", cellar=cellar)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		response = self.client.post(
			"/cellar/product/add/",
			{
				"cellar": cellar.pk,
				"name": "Saved Front Back Wine",
				"year": "2024",
				"vinyard": "",
				"csr": "",
				"style": style.pk,
				"current_value": "25.00",
				"producer_url": "",
				"save_label_images": "on",
				"front_label_image": SimpleUploadedFile("front.jpg", b"front-file", content_type="image/jpeg"),
				"back_label_image": SimpleUploadedFile("back.png", b"back-file", content_type="image/png"),
			},
		)
		self.assertEqual(response.status_code, 302)
		product = Product.objects.get(name="Saved Front Back Wine", cellar=cellar)
		front = ProductLabelImage.objects.get(product=product, side=ProductLabelImage.FRONT)
		back = ProductLabelImage.objects.get(product=product, side=ProductLabelImage.BACK)
		with front.image.open("rb") as front_file:
			self.assertEqual(front_file.read(), b"front-file")
		with back.image.open("rb") as back_file:
			self.assertEqual(back_file.read(), b"back-file")

	def test_saved_front_and_back_label_images_are_cellar_scoped(self):
		owner = User.objects.create_user(username="label-image-owner")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Saved Label Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Saved Label Wine", style=style)
		front = ProductLabelImage.objects.create(
			product=product, side=ProductLabelImage.FRONT, uploaded_by=owner,
		)
		front.image.save("front.jpg", SimpleUploadedFile("front.jpg", b"front-image", content_type="image/jpeg"), save=True)
		back = ProductLabelImage.objects.create(
			product=product, side=ProductLabelImage.BACK, uploaded_by=owner,
		)
		back.image.save("back.png", SimpleUploadedFile("back.png", b"back-image", content_type="image/png"), save=True)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		front_response = self.client.get(f"/cellar/product/label-image/{front.pk}/")
		back_response = self.client.get(f"/cellar/product/label-image/{back.pk}/")
		self.assertEqual(front_response.status_code, 200)
		self.assertEqual(back_response.status_code, 200)
		product_response = self.client.get(f"/cellar/product/{product.pk}/")
		self.assertContains(product_response, 'class="label-thumbnail-button"')
		self.assertContains(product_response, f'/cellar/product/label-image/{front.pk}/')
		self.assertContains(product_response, f'/cellar/product/label-image/{back.pk}/')
		self.assertContains(product_response, 'data-label-image-url="/cellar/product/label-image/')
		self.assertContains(product_response, "document.addEventListener('click', function (event)")

		other_owner = User.objects.create_user(username="other-label-image-owner")
		other_cellar = Cellar.objects.create(name="Other Label Cellar", owner=other_owner)
		other_product = Product.objects.create(cellar=other_cellar, name="Other Label Wine", style=style)
		other_image = ProductLabelImage.objects.create(
			product=other_product, side=ProductLabelImage.FRONT, uploaded_by=other_owner,
		)
		other_image.image.save("other.jpg", SimpleUploadedFile("other.jpg", b"other", content_type="image/jpeg"), save=True)
		self.assertEqual(
			self.client.get(f"/cellar/product/label-image/{other_image.pk}/").status_code,
			403,
		)

	def test_product_edit_removes_selected_image_and_can_replace_another(self):
		with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
			owner = User.objects.create_user(username="edit-label-removal-user")
			create_default_cellar_and_rack(owner)
			cellar = Cellar.objects.get(owner=owner)
			style = Style.objects.create(name="Edit Label Style", cellar=cellar)
			product = Product.objects.create(cellar=cellar, name="Edit Label Wine", style=style)
			front = ProductLabelImage.objects.create(product=product, side=ProductLabelImage.FRONT)
			front.image.save("front.jpg", SimpleUploadedFile("front.jpg", b"front"))
			back = ProductLabelImage.objects.create(product=product, side=ProductLabelImage.BACK)
			back.image.save("back.jpg", SimpleUploadedFile("back.jpg", b"back"))
			front_path, back_path = Path(front.image.path), Path(back.image.path)
			self.client.force_login(owner)
			self.client.get("/cellar/r")
			url = f"/cellar/product/{product.pk}/"
			page = self.client.get(url)
			self.assertContains(page, 'name="remove_label_sides"', count=2)
			data = {"cellar": cellar.pk, "name": product.name, "year": "2020", "vinyard": "",
				"csr": "", "style": style.pk, "current_value": "0", "producer_url": "",
				"remove_label_sides": "front"}
			with self.captureOnCommitCallbacks(execute=True):
				invalid = self.client.post(url, {**data, "name": ""})
			self.assertEqual(invalid.status_code, 200)
			self.assertTrue(front_path.exists())
			self.assertContains(invalid, 'id="remove-label-front" checked')
			with self.captureOnCommitCallbacks(execute=True):
				response = self.client.post(url, data)
			self.assertEqual(response.status_code, 302)
			self.assertFalse(front_path.exists())
			self.assertFalse(ProductLabelImage.objects.filter(pk=front.pk).exists())
			self.assertTrue(back_path.exists())
			with self.captureOnCommitCallbacks(execute=True):
				response = self.client.post(url, {**data, "remove_label_sides": "back", "save_label_images": "on",
					"back_label_image": SimpleUploadedFile("back.jpg", b"new-back", content_type="image/jpeg")})
			self.assertEqual(response.status_code, 302)
			self.assertFalse(back_path.exists())
			replacement = ProductLabelImage.objects.get(product=product, side=ProductLabelImage.BACK)
			with replacement.image.open("rb") as saved_image:
				self.assertEqual(saved_image.read(), b"new-back")

	def test_image_removal_rejects_other_cellars_and_read_only(self):
		with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
			owner = User.objects.create_user(username="label-removal-access-user")
			create_default_cellar_and_rack(owner)
			cellar = Cellar.objects.get(owner=owner)
			other_cellar = Cellar.objects.create(name="Other Label Removal Cellar", owner=owner)
			style = Style.objects.create(name="Label Removal Access Style", cellar=cellar)
			other = Product.objects.create(cellar=other_cellar, name="Other Label Removal Wine", style=style)
			image = ProductLabelImage.objects.create(product=other, side=ProductLabelImage.FRONT)
			image.image.save("other.jpg", SimpleUploadedFile("other.jpg", b"other"))
			image_path = Path(image.image.path)
			self.client.force_login(owner)
			self.client.get("/cellar/r")
			self.assertEqual(self.client.get(f"/cellar/product/{other.pk}/").status_code, 404)
			self.assertEqual(self.client.post(f"/cellar/product/delete/{other.pk}/", {"delete_label_images": "on"}).status_code, 404)
			self.assertTrue(image_path.exists())
			product = Product.objects.create(cellar=cellar, name="Read Only Label Wine", style=style)
			read_only = Role.objects.get(name="Read Only", namespace="cellar")
			self.client.get(f"/help/role/{read_only.pk}/")
			self.assertEqual(self.client.post(f"/cellar/product/{product.pk}/", {"remove_label_sides": "front"}).status_code, 403)
			self.assertEqual(self.client.post(f"/cellar/product/delete/{product.pk}/", {"delete_label_images": "on"}).status_code, 403)

	def test_promoting_user_to_staff_adds_admin_without_changing_active_role(self):
		user = User.objects.create_user(username="promoted-admin-user")
		create_default_cellar_and_rack(user)
		user.is_staff = True
		user.save(update_fields=["is_staff"])
		self.client.force_login(user)
		response = self.client.get("/cellar/r")
		admin_role = Role.objects.get(name="Admin", namespace="cellar")
		self.assertContains(response, f'href="/help/role/{admin_role.pk}/"')
		self.assertTrue(UserRole.objects.get(user=user, role__name="Full Access", role__namespace="cellar").active)
		self.assertFalse(UserRole.objects.get(user=user, role=admin_role).active)

	def test_role_sync_removes_legacy_extract_permissions(self):
		staff = User.objects.create_superuser(username="admin-upgrade-user", password="test-password")
		create_default_cellar_and_rack(staff)
		full_role = Role.objects.get(name="Full Access", namespace="cellar")
		read_only = Role.objects.get(name="Read Only", namespace="cellar")
		admin_role = Role.objects.get(name="Admin", namespace="cellar")
		function = Function.objects.get(namespace="cellar", name="product-export")
		legacy = Function.objects.create(namespace="cellar", name="cellar:product-export")
		for role in (full_role, read_only):
			RoleFunction.objects.create(role=role, function=function)
			RoleFunction.objects.create(role=role, function=legacy)
		ensure_cellar_roles(staff)
		self.assertFalse(RoleFunction.objects.filter(role__in=(full_role, read_only), function__in=(function, legacy)).exists())
		self.assertTrue(RoleFunction.objects.filter(role=admin_role, function=function).exists())
		self.assertTrue(UserRole.objects.get(user=staff, role=full_role).active)
		self.assertFalse(UserRole.objects.get(user=staff, role=admin_role).active)

	def test_admin_role_cannot_be_used_after_staff_revocation(self):
		staff = User.objects.create_superuser(username="revoked-admin-user", password="test-password")
		create_default_cellar_and_rack(staff)
		admin_role = Role.objects.get(name="Admin", namespace="cellar")
		full_role = Role.objects.get(name="Full Access", namespace="cellar")
		self.client.force_login(staff)
		self.client.get(f"/help/role/{admin_role.pk}/")
		staff.is_staff = False
		staff.save(update_fields=["is_staff"])
		self.assertEqual(self.client.get("/cellar/product/export/").status_code, 403)
		self.assertEqual(self.client.get(f"/help/role/{admin_role.pk}/").status_code, 403)
		self.assertEqual(self.client.get(f"/help/role/{full_role.pk}/").status_code, 302)
		self.assertTrue(UserRole.objects.get(user=staff, role=full_role).active)
		self.assertEqual(self.client.get("/cellar/product/export/").status_code, 403)

	def test_variety_model_and_product_field_are_removed(self):
		with self.assertRaises(LookupError):
			apps.get_model("cellar", "Variety")
		self.assertNotIn("variety", {field.name for field in Product._meta.get_fields()})

	def test_removing_variety_functions_preserves_roles(self):
		owner = User.objects.create_user(username="removed-variety-menu-user")
		create_default_cellar_and_rack(owner)
		role = Role.objects.get(name="Full Access", namespace="cellar")
		function = Function.objects.create(namespace="cellar", name="cellar:variety-list")
		MenuItem.objects.create(menu=role.menu, function=function, name="Varieties", order=10)
		RoleFunction.objects.create(role=role, function=function)
		role.home = function
		role.save(update_fields=["home"])
		migration = import_module("cellar.migrations.0004_remove_variety")
		migration.remove_variety_functions(apps, SimpleNamespace(connection=connection))
		role.refresh_from_db()
		self.assertIsNone(role.home_id)
		self.assertFalse(Function.objects.filter(pk=function.pk).exists())
		self.assertFalse(RoleFunction.objects.filter(function_id=function.pk).exists())
		self.assertTrue(UserRole.objects.filter(user=owner, role=role).exists())

	def test_navigation_hides_reference_pages_and_case_for_existing_menus(self):
		owner = User.objects.create_user(username="navigation-user")
		create_default_cellar_and_rack(owner)
		menu = Menu.objects.get(name="OurCellar")
		self.assertFalse(MenuItem.objects.filter(menu=menu, function__name__in=("style-list", "csr-list")).exists())
		for function_name, label in (("style-list", "Styles"), ("csr-list", "Regions")):
			function = Function.objects.get(namespace="cellar", name=function_name)
			MenuItem.objects.create(menu=menu, function=function, name=label, order=10)
		self.client.force_login(owner)

		response = self.client.get("/cellar/product/list/")

		self.assertEqual(response.status_code, 200)
		navigation = response.content.decode().split("</nav>", 1)[0]
		for label in ("Styles", "Varieties", "Regions", "Case"):
			self.assertNotIn(f">{label}</a>", navigation)
		self.assertIn(">Products</a>", navigation)
		for path in ("/cellar/style/list/", "/cellar/csr/list/"):
			self.assertContains(response, f'href="{path}"')

		legacy_response = self.client.get("/cellar/cellar/list/")
		self.assertEqual(legacy_response.status_code, 200)
		legacy_navigation = legacy_response.content.decode().split("</nav>", 1)[0]
		for label in ("Styles", "Varieties", "Regions", "Case"):
			self.assertNotIn(label, legacy_navigation)

	def test_rack_configuration_cannot_remove_last_row_or_column(self):
		owner = User.objects.create_user(username="minimum-rack-user")
		create_default_cellar_and_rack(owner)
		rack = Rack.objects.get(cellar__owner=owner)
		self.client.force_login(owner)
		url = f"/cellar/rack/configure/{rack.pk}/"
		response = self.client.get(url)
		self.assertEqual(response.status_code, 200)
		self.assertFalse(response.context["can_remove_row"])
		self.assertFalse(response.context["can_remove_column"])
		for action in ("dr", "dc"):
			response = self.client.post(url, {"action": action})
			self.assertEqual(response.status_code, 200)
			self.assertTrue(Location.objects.filter(rack=rack, row=1, column=1).exists())
			self.assertEqual(Location.objects.filter(rack=rack).count(), 1)
		for action in ("ar", "ac"):
			self.assertEqual(self.client.post(url, {"action": action}).status_code, 200)
		self.assertEqual(Location.objects.filter(rack=rack).count(), 4)
		for action in ("dr", "dc"):
			self.assertEqual(self.client.post(url, {"action": action}).status_code, 200)
		self.assertEqual(Location.objects.filter(rack=rack).count(), 1)
		Location.objects.filter(rack=rack).update(row=3, column=3)
		response = self.client.get(url)
		self.assertFalse(response.context["can_remove_row"])
		self.assertFalse(response.context["can_remove_column"])
		for action in ("dr", "dc"):
			self.assertEqual(self.client.post(url, {"action": action}).status_code, 200)
		self.assertEqual(Location.objects.filter(rack=rack).count(), 1)

	def test_empty_rack_repair_preserves_existing_locations(self):
		owner = User.objects.create_user(username="repair-rack-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		healthy_rack = Rack.objects.get(cellar=cellar)
		healthy_location = Location.objects.get(rack=healthy_rack)
		empty_rack = Rack.objects.create(name="Empty Rack", cellar=cellar)
		archived_rack = Rack.objects.create(name="Archived Empty Rack", cellar=cellar, active=False)
		Location.objects.filter(rack__in=[empty_rack, archived_rack]).delete()
		migration = import_module("cellar.migrations.0005_repair_empty_racks")
		migration.repair_empty_racks(apps, SimpleNamespace(connection=connection))
		migration.repair_empty_racks(apps, SimpleNamespace(connection=connection))
		for rack in (empty_rack, archived_rack):
			self.assertEqual(Location.objects.filter(rack=rack).count(), 1)
			self.assertTrue(Location.objects.filter(rack=rack, row=1, column=1, active=True).exists())
		self.assertTrue(Location.objects.filter(pk=healthy_location.pk).exists())
		self.client.force_login(owner)
		self.assertEqual(self.client.get(f"/cellar/rack/configure/{empty_rack.pk}/").status_code, 200)
		self.assertEqual(self.client.get("/cellar/r").status_code, 200)

	def test_switching_racks_uses_next_without_referrer(self):
		owner = User.objects.create_user(username="rack-switch-no-referrer")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.create(cellar=cellar, name="Second Switch Rack")
		self.client.force_login(owner)
		response = self.client.get(f"/cellar/rack/set/{rack.pk}/", {"next": "/cellar/r"})
		self.assertRedirects(response, "/cellar/r", fetch_redirect_response=False)
		self.assertEqual(self.client.session["rack"], rack.pk)
		self.assertEqual(self.client.get(response.url).status_code, 200)
		fallback = self.client.get(f"/cellar/rack/set/{rack.pk}/")
		self.assertRedirects(fallback, "/cellar/r", fetch_redirect_response=False)
		unsafe = self.client.get(f"/cellar/rack/set/{rack.pk}/", {"next": "https://example.com/"})
		self.assertRedirects(unsafe, "/cellar/r", fetch_redirect_response=False)

	def test_switching_racks_from_configuration_opens_selected_rack(self):
		owner = User.objects.create_user(username="rack-config-switch-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		first_rack = Rack.objects.get(cellar=cellar)
		second_rack = Rack.objects.create(cellar=cellar, name="Second Config Rack")
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		page = self.client.get(f"/cellar/rack/configure/{first_rack.pk}/")
		self.assertContains(page, f'/cellar/rack/set/{second_rack.pk}/?next=/cellar/rack/configure/')
		response = self.client.get(f"/cellar/rack/set/{second_rack.pk}/", {"next": "/cellar/rack/configure/"}, follow=True)
		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.context["rack_pk"], second_rack.pk)
		self.assertEqual(self.client.session["rack"], second_rack.pk)

	def test_switching_racks_preserves_pick_list(self):
		owner = User.objects.create_user(username="rack-pick-switch-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		first_rack = Rack.objects.get(cellar=cellar)
		second_rack = Rack.objects.create(cellar=cellar, name="Second Pick Rack")
		style = Style.objects.create(name="Switch Pick Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Switch Pick Wine", style=style)
		pick_list = Request.objects.create(cellar=cellar)
		for rack in (first_rack, second_rack):
			bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.RESERVED, request=pick_list)
			location = Location.objects.get(rack=rack, row=1, column=1)
			location.inventory2 = bottle
			location.save(update_fields=["inventory2"])
			RequestInventory.objects.create(request=pick_list, location=location, inventory=bottle)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		default_page = self.client.get("/cellar/request/pick/")
		self.assertEqual(default_page.context["request_pk"], pick_list.pk)
		self.assertNotContains(default_page, 'id="RequestSelect"')
		self.assertContains(default_page, 'class="rack-slot active grouped-slot pick-highlight"')
		self.assertContains(default_page, 'data-pick-slots="2"')
		pick_url = f"/cellar/request/pick/{pick_list.pk}/"
		page = self.client.get(pick_url, {"rack": first_rack.pk})
		self.assertContains(page, f'/cellar/rack/set/{second_rack.pk}/?next={pick_url}')
		response = self.client.get(f"/cellar/rack/set/{second_rack.pk}/", {"next": pick_url}, follow=True)
		self.assertEqual(response.status_code, 200)
		self.assertEqual(self.client.session["rack"], second_rack.pk)
		location = Location.objects.get(rack=second_rack, row=1, column=1)
		self.assertContains(response, 'class="rack-slot active grouped-slot pick-highlight"')
		self.assertContains(response, 'data-pick-slots="2"')
		self.assertContains(response, "animation: pick-location-pulse 1.5s ease-in-out infinite")
		self.assertContains(response, "@media (prefers-reduced-motion: reduce)")

	def test_completed_pick_list_updates_stale_browser_without_unauthorized_error(self):
		owner = User.objects.create_user(username="stale-pick-list-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Stale Pick Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Stale Pick Wine", style=style)
		pick_list = Request.objects.create(cellar=cellar)
		bottle = Inventory.objects.create(
			cellar=cellar,
			product=product,
			status=Inventory.RESERVED,
			request=pick_list,
		)
		location = Location.objects.get(rack=rack, row=1, column=1)
		location.inventory = bottle
		location.save(update_fields=["inventory"])
		RequestInventory.objects.create(request=pick_list, location=location, inventory=bottle)
		self.client.force_login(owner)
		self.client.get("/cellar/r")

		first_pick = self.client.post(
			f"/cellar/pick/{location.pk}/",
			data=f'{{"payload": {{"slot": 1, "request": {pick_list.pk}}}}}',
			content_type="application/json",
			HTTP_X_REQUESTED_WITH="XMLHttpRequest",
		)
		self.assertEqual(first_pick.status_code, 200)
		stale_pick = self.client.post(
			f"/cellar/pick/{location.pk}/",
			data=f'{{"payload": {{"slot": 1, "request": {pick_list.pk}}}}}',
			content_type="application/json",
			HTTP_X_REQUESTED_WITH="XMLHttpRequest",
		)
		self.assertEqual(stale_pick.status_code, 409)
		self.assertEqual(stale_pick.json()["code"], "STALE_PICK_LIST")
		self.assertEqual(stale_pick.json()["redirect_url"], "/cellar/request/list/")
		self.assertNotEqual(stale_pick.json().get("message"), "Access denied.")

		stale_page = self.client.get(f"/cellar/request/pick/{pick_list.pk}/", follow=True)
		self.assertRedirects(stale_page, "/cellar/request/list/")
		self.assertContains(stale_page, "already been completed or updated on another device")

	def test_new_rack_uses_default_cellar_without_selector(self):
		owner = User.objects.create_user(username="default-cellar-rack-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		self.client.force_login(owner)
		page = self.client.get("/cellar/rack/add/")
		self.assertEqual(page.status_code, 200)
		self.assertTrue(page.context["form"].fields["cellar"].widget.is_hidden)
		self.assertNotContains(page, "Standalone rack (no cellar)")
		response = self.client.post("/cellar/rack/add/", {"name": "New Default Rack", "description": ""})
		self.assertEqual(response.status_code, 302)
		rack = Rack.objects.get(name="New Default Rack")
		self.assertEqual(rack.cellar_id, cellar.pk)
		self.assertTrue(Location.objects.filter(rack=rack, row=1, column=1).exists())

	def test_creates_standalone_rack_without_cellar(self):
		owner = User.objects.create_user(username="standalone-rack-user")
		ensure_cellar_roles(owner)
		self.client.force_login(owner)
		form_response = self.client.get("/cellar/rack/add/")
		self.assertEqual(form_response.status_code, 200)
		self.assertTrue(form_response.context["form"].fields["cellar"].widget.is_hidden)

		response = self.client.post(
			"/cellar/rack/add/",
			{"name": "Standalone Rack", "description": "", "cellar": ""},
		)

		self.assertEqual(response.status_code, 302)
		rack = Rack.objects.get(name="Standalone Rack")
		self.assertIsNone(rack.cellar_id)
		home_response = self.client.get("/cellar/r")
		self.assertEqual(home_response.status_code, 200)
		self.assertEqual(home_response.context["rack"], rack)
		rack_list_response = self.client.get("/cellar/rack/list/")
		self.assertEqual(rack_list_response.status_code, 200)
		self.assertContains(rack_list_response, "Standalone Rack")
	def test_root_landing_routes_to_login_or_cellar(self):
		anonymous_response = self.client.get("/")
		self.assertRedirects(anonymous_response, "/accounts/login/", fetch_redirect_response=False)

		owner = User.objects.create_user(username="root-landing-user")
		create_default_cellar_and_rack(owner)
		self.client.force_login(owner)
		authenticated_response = self.client.get("/")
		self.assertRedirects(authenticated_response, "/cellar/r", fetch_redirect_response=False)

	def test_creates_owned_cellar_rack_and_initial_location_idempotently(self):
		owner = User.objects.create_user(username="cellar-admin")

		create_default_cellar_and_rack(owner)
		create_default_cellar_and_rack(owner)

		cellar = Cellar.objects.get(name="My Cellar")
		rack = Rack.objects.get(name="Default Rack")
		self.assertEqual(cellar.owner, owner)
		self.assertEqual(rack.cellar, cellar)
		self.assertTrue(rack.active)
		self.assertTrue(Group.objects.filter(name="Cellar_Admin").exists())
		self.assertTrue(CellarUser.objects.filter(cellar=cellar, user=owner).exists())
		self.assertTrue(
			UserRole.objects.filter(
				user=owner,
				role__namespace="cellar",
				active=True,
			).exists()
		)
		self.assertTrue(Menu.objects.filter(brand_target="cellar:home").exists())
		self.assertSetEqual(
			set(UserRole.objects.filter(user=owner, role__namespace="cellar").values_list("role__name", flat=True)),
			{"Read Only", "Full Access"},
		)
		self.assertTrue(Location.objects.filter(rack=rack, row=1, column=1).exists())
		self.assertEqual(Cellar.objects.filter(name="My Cellar").count(), 1)
		self.assertEqual(Rack.objects.filter(name="Default Rack").count(), 1)

	def test_uses_existing_owned_cellar_when_it_has_no_rack(self):
		owner = User.objects.create_user(username="cellar-owner")
		cellar_admin_group = Group.objects.create(name="Cellar_Admin")
		cellar = Cellar.objects.create(
			name="Existing Cellar",
			owner=owner,
			cellar_group=cellar_admin_group,
		)

		create_default_cellar_and_rack(owner)

		rack = Rack.objects.get(name="Default Rack")
		self.assertEqual(rack.cellar, cellar)

	def test_links_existing_orphaned_default_rack_to_new_owned_cellar(self):
		owner = User.objects.create_user(username="orphan-rack-owner")
		orphaned_rack = Rack.objects.create(cellar=None, name="Default Rack")

		create_default_cellar_and_rack(owner)

		cellar = Cellar.objects.get(owner=owner)
		orphaned_rack.refresh_from_db()
		self.assertEqual(orphaned_rack.cellar, cellar)
		self.assertTrue(CellarUser.objects.filter(cellar=cellar, user=owner).exists())

	def test_authenticated_default_rack_route_loads(self):
		owner = User.objects.create_user(username="rack-view-user")
		create_default_cellar_and_rack(owner)
		self.client.force_login(owner)

		response = self.client.get("/cellar/r")

		self.assertEqual(
			response.status_code,
			200,
			f"Resolver: {response.resolver_match}; body: {response.content[:500]!r}",
		)
		self.assertEqual(response.context["rack"].name, "Default Rack")
		self.assertNotContains(response, 'href="/admin/"')
		for label in ("Racks", "Products", "Purchases", "Pick lists", "Inventory"):
			self.assertContains(response, label)
		self.assertContains(response, 'href="/cellar/product/list/"')
		for visible_url in (
			'/cellar/rack/list/',
			'/cellar/product/list/',
			'/cellar/purchase/list/',
		):
			self.assertContains(response, f'href="{visible_url}"')
		for path in (
			"/cellar/cellar/list/",
			"/cellar/rack/list/",
			"/cellar/product/list/",
			"/cellar/style/list/",
			"/cellar/csr/add/",
		):
			with self.subTest(path=path):
				self.assertEqual(self.client.get(path).status_code, 200)

	def test_migrates_old_qualified_function_names(self):
		owner = User.objects.create_user(username="legacy-navigation-owner")
		menu = Menu.objects.create(name="OurCellar", brand="OurCellar", brand_target="cellar:home")
		legacy_function = Function.objects.create(
			name="cellar:product-list",
			namespace="cellar",
			menu_candidate=True,
		)
		MenuItem.objects.create(menu=menu, function=legacy_function, name="Products", order=1)

		create_default_cellar_and_rack(owner)

		self.assertTrue(Function.objects.filter(namespace="cellar", name="product-list").exists())
		self.assertFalse(Function.objects.filter(namespace="cellar", name="cellar:product-list").exists())
		self.assertTrue(MenuItem.objects.filter(function__name="product-list").exists())

	def test_default_styles_are_seeded_and_available_in_product_form(self):
		self.assertEqual(Style.objects.filter(cellar__isnull=True).count(), 45)
		self.assertTrue(Style.objects.filter(name="Pinot Noir", description="Red", colour="#C62828", active=True, cellar__isnull=True).exists())
		self.assertTrue(Style.objects.filter(name="Champagne", description="Sparkling", colour="#F7E7CE", active=True, cellar__isnull=True).exists())
		owner = User.objects.create_user(username="seeded-style-user")
		create_default_cellar_and_rack(owner)
		self.client.force_login(owner)
		response = self.client.get("/cellar/product/add/")
		self.assertEqual(response.status_code, 200)
		self.assertTrue(response.context["form"].fields["style"].queryset.filter(name="Pinot Noir").exists())

	def test_seeding_styles_preserves_existing_custom_records(self):
		owner = User.objects.create_user(username="existing-style-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		Style.objects.filter(name="Pinot Noir").delete()
		existing = Style.objects.create(name="pinot noir", description="Custom", colour="#123456", active=False, cellar=cellar)
		migration = import_module("cellar.migrations.0007_seed_default_styles")
		count = Style.objects.count()
		migration.seed_default_styles(apps, SimpleNamespace(connection=connection))
		migration.seed_default_styles(apps, SimpleNamespace(connection=connection))
		existing.refresh_from_db()
		self.assertEqual((existing.description, existing.colour, existing.active, existing.cellar_id), ("Custom", "#123456", False, cellar.pk))
		self.assertEqual(Style.objects.filter(name__iexact="Pinot Noir").count(), 1)
		self.assertEqual(Style.objects.count(), count)

	def test_style_list_links_multi_digit_primary_keys(self):
		owner = User.objects.create_user(username="style-list-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		self.client.force_login(owner)
		style = Style.objects.create(name="Test Style", cellar=cellar)

		response = self.client.get("/cellar/style/list/")

		self.assertEqual(response.status_code, 200)
		self.assertGreaterEqual(style.pk, 10)
		self.assertContains(response, f'href="/cellar/style/{style.pk}/"')

	def test_style_table_sorts_by_name_query_parameter(self):
		owner = User.objects.create_user(username="style-sort-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		Style.objects.create(name="Zeta Style", cellar=cellar)
		Style.objects.create(name="Alpha Style", cellar=cellar)
		self.client.force_login(owner)

		response = self.client.get("/cellar/style/list/?sort=name")

		self.assertEqual(response.status_code, 200)
		sorted_names = [row.record.name for row in response.context["table"].rows]
		self.assertEqual(sorted_names, list(Style.objects.order_by("name").values_list("name", flat=True)))
		self.assertLess(sorted_names.index("Alpha Style"), sorted_names.index("Zeta Style"))

	def test_style_search_matches_name_and_description_within_cellar(self):
		owner = User.objects.create_user(username="style-search-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		other = Cellar.objects.create(name="Other Style Search Cellar", owner=owner)
		matching = Style.objects.create(name="Special Search Wine", description="White blend", cellar=cellar)
		Style.objects.create(name="Other Search Wine", description="Red blend", cellar=cellar)
		Style.objects.create(name="Hidden Search Wine", description="White blend", cellar=other)
		self.client.force_login(owner)

		response = self.client.get("/cellar/style/list/", {"ex": "SEARCH white"})

		self.assertEqual(response.status_code, 200)
		self.assertEqual([row.record.pk for row in response.context["table"].rows], [matching.pk])
		self.assertContains(response, 'value="SEARCH white"')
		self.assertContains(response, 'href="/cellar/style/list/">Clear</a>')
		self.assertContains(self.client.get("/cellar/style/list/", {"ex": "no-such-style"}), "No styles found")
		sorted_response = self.client.get("/cellar/style/list/", {"ex": "search", "sort": "name"})
		names = [row.record.name for row in sorted_response.context["table"].rows]
		self.assertEqual(names, ["Other Search Wine", "Special Search Wine"])
		self.assertContains(sorted_response, "ex=search&amp;sort=")

	def test_style_list_shows_all_styles_without_pagination(self):
		owner = User.objects.create_user(username="style-unpaginated-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		for number in range(30):
			Style.objects.create(name=f"Style {number:02d}", cellar=cellar)
		self.client.force_login(owner)

		response = self.client.get("/cellar/style/list/?sort=-name&page=2")

		self.assertEqual(response.status_code, 200)
		self.assertEqual(len(response.context["table"].rows), Style.objects.count())
		self.assertContains(response, "Style 00")
		self.assertContains(response, "Style 29")
		self.assertFalse(hasattr(response.context["table"], "page"))
		self.assertEqual(
			[row.record.name for row in response.context["table"].rows],
			list(Style.objects.order_by("-name").values_list("name", flat=True)),
		)

	def test_cellar_and_rack_tables_sort_by_name(self):
		owner = User.objects.create_user(username="sort-list-user")
		create_default_cellar_and_rack(owner)
		cellar_admin_group = Group.objects.get(name="Cellar_Admin")
		Cellar.objects.create(name="Zeta Cellar", owner=owner, cellar_group=cellar_admin_group)
		Cellar.objects.create(name="Alpha Cellar", owner=owner, cellar_group=cellar_admin_group)
		cellar = Cellar.objects.get(name="My Cellar")
		Rack.objects.create(name="Zeta Rack", cellar=cellar)
		Rack.objects.create(name="Alpha Rack", cellar=cellar)
		self.client.force_login(owner)

		cellar_response = self.client.get("/cellar/cellar/list/?sort=name")
		rack_response = self.client.get("/cellar/rack/list/?sort=name")

		self.assertEqual(
			[row.record.name for row in cellar_response.context["table"].rows],
			["Alpha Cellar", "My Cellar", "Zeta Cellar"],
		)
		self.assertEqual(
			[row.record.name for row in rack_response.context["table"].rows],
			["Alpha Rack", "Default Rack", "Zeta Rack"],
		)

	def test_purchase_list_links_single_and_multi_digit_ids(self):
		owner = User.objects.create_user(username="purchase-link-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Purchase Link Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Purchase Link Wine", style=style)
		for purchase_id in (7, 123):
			Purchase.objects.create(pk=purchase_id, cellar=cellar, product=product, purchase_price="10.00", volume=0)
		self.client.force_login(owner)
		response = self.client.get("/cellar/purchase/list/")
		self.assertEqual(response.status_code, 200)
		for purchase_id in (7, 123):
			self.assertContains(response, f'href="/cellar/purchase/{purchase_id}/"')
			self.assertEqual(self.client.get(f"/cellar/purchase/{purchase_id}/").status_code, 200)

	def test_product_table_sorts_by_name(self):
		owner = User.objects.create_user(username="sort-products-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Sort Style", cellar=cellar)
		Product.objects.create(cellar=cellar, name="Zeta Product", style=style)
		Product.objects.create(cellar=cellar, name="Alpha Product", style=style)
		self.client.force_login(owner)

		response = self.client.get("/cellar/product/list/?sort=name")

		self.assertEqual(response.status_code, 200)
		self.assertEqual(
			[row.record.name for row in response.context["table"].rows],
			["Alpha Product", "Zeta Product"],
		)

	def test_copy_product_with_multi_digit_id_redirects_to_purchase(self):
		owner = User.objects.create_user(username="copy-multi-digit-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Copy Style", cellar=cellar)
		product = Product.objects.create(pk=99, cellar=cellar, name="Copy Wine", year=2020, style=style)
		self.client.force_login(owner)
		response = self.client.post(f"/cellar/product/copy/{product.pk}", {
			"name": product.name, "year": "2021", "cellar": cellar.pk,
			"style": style.pk, "vinyard": "Estate", "current_value": "10.00", "producer_url": "",
		})
		copied = Product.objects.get(cellar=cellar, name=product.name, year=2021)
		self.assertGreaterEqual(copied.pk, 100)
		self.assertRedirects(response, f"/cellar/purchase/add/{copied.pk}/", fetch_redirect_response=False)

	def test_product_accepts_nv_vintage_and_numeric_vintage(self):
		owner = User.objects.create_user(username="nv-vintage-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="NV Style", cellar=cellar)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		response = self.client.post("/cellar/product/add/", {
			"name": "Non Vintage Wine", "year": "NV", "cellar": cellar.pk,
			"style": style.pk, "vinyard": "", "current_value": "10.00", "producer_url": "",
		})
		self.assertEqual(response.status_code, 302)
		self.assertEqual(Product.objects.get(name="Non Vintage Wine").year, "NV")
		numeric_response = self.client.post("/cellar/product/add/", {
			"name": "Vintage Wine", "year": "2024", "cellar": cellar.pk,
			"style": style.pk, "vinyard": "", "current_value": "10.00", "producer_url": "",
		})
		self.assertEqual(numeric_response.status_code, 302)
		self.assertEqual(Product.objects.get(name="Vintage Wine").year, "2024")
		invalid_response = self.client.post("/cellar/product/add/", {
			"name": "Invalid Vintage Wine", "year": "1949", "cellar": cellar.pk,
			"style": style.pk, "vinyard": "", "current_value": "10.00", "producer_url": "",
		})
		self.assertEqual(invalid_response.status_code, 200)
		self.assertIn("year", invalid_response.context["form"].errors)

	def test_copy_product_preserves_nv_vintage(self):
		owner = User.objects.create_user(username="copy-nv-vintage-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="NV Copy Style", cellar=cellar)
		product = Product.objects.create(pk=99, cellar=cellar, name="NV Copy Wine", year="NV", style=style, bottle_volume_ml=750)
		self.client.force_login(owner)
		response = self.client.get(f"/cellar/product/copy/{product.pk}")
		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.context["form"].initial["year"], "NV")
		self.assertEqual(response.context["form"].initial["bottle_volume_ml"], 750)

	def test_create_and_duplicate_product_with_multi_digit_ids(self):
		owner = User.objects.create_user(username="create-multi-digit-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Create Style", cellar=cellar)
		original = Product.objects.create(pk=99, cellar=cellar, name="Existing Wine", year=2020, style=style)
		self.client.force_login(owner)
		data = {"name": original.name, "year": "2020", "cellar": cellar.pk,
			"style": style.pk, "vinyard": "", "current_value": "10.00", "producer_url": ""}
		duplicate = self.client.post("/cellar/product/add/", data)
		self.assertRedirects(duplicate, f"/cellar/product/{original.pk}/", fetch_redirect_response=False)
		data["name"] = "New Wine"
		created_response = self.client.post("/cellar/product/add/", data)
		created = Product.objects.get(cellar=cellar, name="New Wine")
		self.assertGreaterEqual(created.pk, 100)
		self.assertRedirects(created_response, f"/cellar/purchase/add/{created.pk}/", fetch_redirect_response=False)

	def test_product_create_can_create_style_and_region_from_identified_data(self):
		owner = User.objects.create_user(username="identified-catalog-create-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		response = self.client.post("/cellar/product/add/", {
			"name": "Identified Catalog Wine", "year": "2022", "cellar": cellar.pk,
			"style": "", "csr": "", "vinyard": "Estate", "current_value": "18.00",
			"producer_url": "", "create_style": "on", "create_style_name": "Coastal Red",
			"create_region": "on", "create_region_country": "Australia",
			"create_region_state": "Victoria", "create_region_region": "Granite Ridge",
		})
		self.assertEqual(response.status_code, 302, getattr(response, "context", None))
		product = Product.objects.get(cellar=cellar, name="Identified Catalog Wine")
		self.assertEqual(product.style.name, "Coastal Red")
		self.assertEqual(product.style.cellar_id, cellar.pk)
		self.assertEqual((product.csr.country, product.csr.state, product.csr.region),
			("Australia", "Victoria", "Granite Ridge"))
		self.assertEqual(product.csr.cellar_id, cellar.pk)

	def test_product_create_does_not_create_catalog_entries_without_explicit_selection(self):
		owner = User.objects.create_user(username="identified-catalog-opt-in-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		response = self.client.post("/cellar/product/add/", {
			"name": "Manual Catalog Wine", "year": "2022", "cellar": cellar.pk,
			"style": Style.objects.get(name="Pinot Noir").pk, "csr": "", "vinyard": "",
			"current_value": "0", "producer_url": "", "create_style_name": "Unchecked Style",
			"create_region_country": "Australia", "create_region_state": "Victoria",
			"create_region_region": "Unchecked Region",
		})
		self.assertEqual(response.status_code, 302)
		self.assertFalse(Style.objects.filter(name="Unchecked Style").exists())
		self.assertFalse(CountryStateRegion.objects.filter(region="Unchecked Region").exists())

	@override_settings(VISION_API_KEY="configured-key", VISION_API_URL="https://vision.example", VISION_MODEL="vision-model")
	def test_product_form_offers_ipad_label_capture(self):
		owner = User.objects.create_user(username="label-camera-user")
		create_default_cellar_and_rack(owner)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		response = self.client.get("/cellar/product/add/")
		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'id="front-label-image"')
		self.assertContains(response, 'id="back-label-image"')
		self.assertContains(response, 'data-label-view=', count=6)
		self.assertContains(response, 'data-clear-label-view=', count=6)
		for side in ('front_left', 'front_right', 'back_left', 'back_right'):
			self.assertContains(response, f'id="{side}-label-image"')
			self.assertContains(response, f'name="{side}_label_image"')
			self.assertContains(response, f'id="{side}-label-preview"')
		self.assertContains(response, 'id="save-label-images"')
		self.assertContains(response, 'data-default-year="2020"')
		self.assertContains(response, 'data-year-preselected="false"')
		self.assertContains(response, "result.year_defaulted && yearField.value.trim()")
		self.assertContains(response, "if (name === 'year' && retainYear) continue;")
		self.assertContains(response, 'No vintage was read; NV is a default and should be confirmed.')
		self.assertContains(response, 'id="create-style"')
		self.assertContains(response, 'id="create-region"')
		self.assertContains(response, 'enctype="multipart/form-data"')
		content = response.content.decode()
		form_start = content.index('<form method="POST" class="form-panel" id="product-form" enctype="multipart/form-data">')
		front_control = content.index('id="front-label-image"')
		form_end = content.index('</form>', form_start)
		self.assertLess(form_start, front_control)
		self.assertLess(front_control, form_end)
		self.assertContains(response, 'capture="environment"')
		self.assertContains(response, "/cellar/product/analyze-label/")
		self.assertContains(response, "Review every extracted value before saving")

	@override_settings(VISION_API_KEY="", VISION_API_URL="https://vision.example", VISION_MODEL="vision-model")
	def test_product_form_omits_label_capture_without_api_key(self):
		owner = User.objects.create_user(username="label-camera-disabled-user")
		create_default_cellar_and_rack(owner)
		self.client.force_login(owner)
		response = self.client.get("/cellar/product/add/")
		self.assertNotContains(response, 'id="label-image"')

	@patch("cellar.views.extract_product_from_image")
	def test_label_analysis_maps_existing_catalog_values(self, analyze_label):
		owner = User.objects.create_user(username="label-analysis-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Shiraz", cellar=cellar)
		region = CountryStateRegion.objects.create(
			cellar=cellar,
			country="Australia",
			state="South Australia",
			region="Barossa Valley",
		)
		analyze_label.return_value = {
			"name": "Reserve Shiraz",
			"year": 2021,
			"bottle_volume_ml": 750,
			"barcode": "0012345678905",
			"vinyard": "Example Estate",
			"country": "Australia",
			"state": "South Australia",
			"region": "Barossa Valley",
			"style": "shiraz",
			"producer_url": "https://example.com/wine",
			"raw_text": "EXAMPLE ESTATE RESERVE SHIRAZ 2021",
			"confidence": {"name": 0.96, "year": "invalid"},
		}
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		image = SimpleUploadedFile("label.jpg", b"jpeg-data", content_type="image/jpeg")
		response = self.client.post("/cellar/product/analyze-label/", {"label_image": image})
		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.json()["fields"], {
			"name": "Reserve Shiraz",
			"vinyard": "Example Estate",
			"producer_url": "https://example.com/wine",
			"year": "2021",
			"bottle_volume_ml": 750,
			"barcode": "0012345678905",
			"style": style.pk,
			"csr": region.pk,
		})
		self.assertEqual(response.json()["confidence"], {"name": 0.96})
		self.assertFalse(response.json()["year_defaulted"])
		self.assertEqual(response.json()["raw_text"], "EXAMPLE ESTATE RESERVE SHIRAZ 2021")
		analyze_label.assert_called_once_with(b"jpeg-data", "image/jpeg")
		for invalid_barcode in (None, 123456789, "12A34", "1" * 33):
			with self.subTest(invalid_barcode=invalid_barcode):
				analyze_label.return_value = {"barcode": invalid_barcode}
				invalid_response = self.client.post("/cellar/product/analyze-label/", {
					"label_image": SimpleUploadedFile("label.jpg", b"jpeg-data", content_type="image/jpeg"),
				})
				self.assertNotIn("barcode", invalid_response.json()["fields"])
		for invalid_volume in (None, True, 0, 30001, "750 ml", 1.5):
			with self.subTest(invalid_volume=invalid_volume):
				analyze_label.return_value = {"bottle_volume_ml": invalid_volume}
				invalid_response = self.client.post("/cellar/product/analyze-label/", {
					"label_image": SimpleUploadedFile("label.jpg", b"jpeg-data", content_type="image/jpeg"),
				})
				self.assertNotIn("bottle_volume_ml", invalid_response.json()["fields"])
		analyze_label.return_value = {"name": "NV Champagne", "year": "NV", "style": "Champagne", "raw_text": "NV"}
		nv_response = self.client.post(
			"/cellar/product/analyze-label/",
			{"label_image": SimpleUploadedFile("nv.jpg", b"jpeg-data", content_type="image/jpeg")},
		)
		self.assertEqual(nv_response.status_code, 200)
		self.assertEqual(nv_response.json()["fields"]["year"], "NV")
		self.assertFalse(nv_response.json()["year_defaulted"])
		for explicit_nv in ("no vintage", "non-vintage", "N/V"):
			with self.subTest(explicit_nv=explicit_nv):
				analyze_label.return_value = {"name": "Wine", "year": explicit_nv}
				explicit_response = self.client.post("/cellar/product/analyze-label/", {
					"label_image": SimpleUploadedFile("label.jpg", b"jpeg-data", content_type="image/jpeg"),
				})
				self.assertEqual(explicit_response.json()["fields"]["year"], "NV")
				self.assertFalse(explicit_response.json()["year_defaulted"])
		analyze_label.return_value = {"region": "Barossa Valley", "style": "Uncatalogued Style"}
		partial_region = self.client.post(
			"/cellar/product/analyze-label/",
			{"label_image": SimpleUploadedFile("partial.jpg", b"jpeg-data", content_type="image/jpeg")},
		)
		self.assertNotIn("csr", partial_region.json()["fields"])
		self.assertEqual(partial_region.json()["fields"]["year"], "NV")
		self.assertTrue(partial_region.json()["year_defaulted"])
		self.assertEqual(partial_region.json()["suggestions"]["region"], "Barossa Valley")
		for missing_year in (None, "", "unreadable", 1949, 2101):
			with self.subTest(missing_year=missing_year):
				analyze_label.return_value = {"name": "Wine", "year": missing_year, "confidence": {"year": 0.99}}
				missing_response = self.client.post("/cellar/product/analyze-label/", {
					"label_image": SimpleUploadedFile("label.jpg", b"jpeg-data", content_type="image/jpeg"),
				})
				self.assertEqual(missing_response.json()["fields"]["year"], "NV")
				self.assertTrue(missing_response.json()["year_defaulted"])
				self.assertNotIn("year", missing_response.json()["confidence"])

	@override_settings(VISION_API_KEY="test-key", VISION_API_URL="https://vision.example", VISION_MODEL="vision-model")
	@patch("cellar.views.extract_product_from_image")
	def test_label_analysis_reuses_authorized_saved_images(self, analyze_label):
		with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
			owner = User.objects.create_user(username="saved-label-scan-user")
			create_default_cellar_and_rack(owner)
			cellar = Cellar.objects.get(owner=owner)
			style = Style.objects.create(name="Saved Scan Style", cellar=cellar)
			product = Product.objects.create(cellar=cellar, name="Saved Scan Wine", style=style)
			front = ProductLabelImage.objects.create(product=product, side="front")
			front.image.save("front.jpg", SimpleUploadedFile("front.jpg", b"saved-front"))
			back = ProductLabelImage.objects.create(product=product, side="back")
			back.image.save("back.png", SimpleUploadedFile("back.png", b"saved-back"))
			analyze_label.return_value = {"bottle_volume_ml": 750}
			self.client.force_login(owner)
			self.client.get("/cellar/r")
			page = self.client.get(f"/cellar/product/{product.pk}/")
			self.assertContains(page, f'data-product-id="{product.pk}"')
			self.assertContains(page, 'data-saved-front="true"')
			self.assertContains(page, 'data-saved-back="true"')
			url = "/cellar/product/analyze-label/"
			response = self.client.post(url, {"product_id": product.pk})
			self.assertEqual(response.status_code, 200)
			self.assertEqual(response.json()["fields"]["bottle_volume_ml"], 750)
			analyze_label.assert_called_with(b"saved-front", "image/jpeg", back_image_bytes=b"saved-back", back_content_type="image/png")
			response = self.client.post(url, {"product_id": product.pk, "front_label_image": SimpleUploadedFile("new.jpg", b"new-front", content_type="image/jpeg")})
			self.assertEqual(response.status_code, 200)
			analyze_label.assert_called_with(b"new-front", "image/jpeg", back_image_bytes=b"saved-back", back_content_type="image/png")
			front.delete()
			response = self.client.post(url, {"product_id": product.pk})
			self.assertEqual(response.status_code, 200)
			analyze_label.assert_called_with(b"saved-back", "image/png")
			back.image.storage.delete(back.image.name)
			analyze_label.reset_mock()
			self.assertEqual(self.client.post(url, {"product_id": product.pk}).status_code, 404)
			analyze_label.assert_not_called()
			other_cellar = Cellar.objects.create(name="Other Scan Cellar", owner=owner)
			other = Product.objects.create(cellar=other_cellar, name="Other Scan Wine", style=style)
			analyze_label.reset_mock()
			self.assertEqual(self.client.post(url, {"product_id": other.pk}).status_code, 404)
			self.client.get(f"/help/role/{Role.objects.get(name='Read Only', namespace='cellar').pk}/")
			self.assertEqual(self.client.post(url, {"product_id": product.pk}).status_code, 403)
			analyze_label.assert_not_called()

	@patch("cellar.views.extract_product_from_image")
	def test_six_label_views_are_saved_reused_and_individually_removed(self, analyze_label):
		with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
			owner = User.objects.create_user(username="six-label-views-owner")
			create_default_cellar_and_rack(owner)
			cellar = Cellar.objects.get(owner=owner)
			style = Style.objects.create(name="Six View Style", cellar=cellar)
			self.client.force_login(owner)
			self.client.get("/cellar/r")
			sides = [side for side, _ in ProductLabelImage.SIDE_CHOICES]
			data = {"cellar": cellar.pk, "name": "Six View Wine", "year": "2020", "style": style.pk,
				"current_value": "0", "vinyard": "", "csr": "", "producer_url": "", "save_label_images": "on"}
			for side in sides:
				data[f"{side}_label_image"] = SimpleUploadedFile(f"{side}.jpg", side.encode(), content_type="image/jpeg")
			response = self.client.post("/cellar/product/add/", data)
			self.assertEqual(response.status_code, 302)
			product = Product.objects.get(cellar=cellar, name="Six View Wine")
			self.assertEqual(set(product.label_images.values_list("side", flat=True)), set(sides))
			analyze_label.return_value = {"name": product.name}
			response = self.client.post("/cellar/product/analyze-label/", {"product_id": product.pk})
			self.assertEqual(response.status_code, 200)
			analyze_label.assert_called_once_with(b"front", "image/jpeg", back_image_bytes=b"front_left", back_content_type="image/jpeg",
				additional_images=[(side.encode(), "image/jpeg") for side in sides[2:]])
			analyze_label.reset_mock()
			uploaded_views = {f"{side}_label_image": SimpleUploadedFile(f"{side}.jpg", side.encode(), content_type="image/jpeg") for side in sides}
			response = self.client.post("/cellar/product/analyze-label/", uploaded_views)
			self.assertEqual(response.status_code, 200)
			analyze_label.assert_called_once_with(b"front", "image/jpeg", back_image_bytes=b"front_left", back_content_type="image/jpeg",
				additional_images=[(side.encode(), "image/jpeg") for side in sides[2:]])
			analyze_label.reset_mock()
			response = self.client.post("/cellar/product/analyze-label/", {"product_id": product.pk,
				"front_left_label_image": SimpleUploadedFile("replacement.png", b"replacement", content_type="image/png")})
			self.assertEqual(response.status_code, 200)
			self.assertEqual(analyze_label.call_args.kwargs["back_image_bytes"], b"replacement")
			self.assertEqual(analyze_label.call_args.kwargs["back_content_type"], "image/png")
			with product.label_images.get(side="front_left").image.open("rb") as saved:
				self.assertEqual(saved.read(), b"front_left")
			original = product.label_images.get(side="front_left")
			old_path = Path(original.image.path)
			with self.captureOnCommitCallbacks(execute=True):
				response = self.client.post(f"/cellar/product/{product.pk}/", {
					"cellar": cellar.pk, "name": product.name, "year": product.year, "style": style.pk,
					"current_value": "0", "vinyard": "", "csr": "", "producer_url": "", "save_label_images": "on",
					"front_left_label_image": SimpleUploadedFile("new.jpg", b"new", content_type="image/jpeg"),
				})
			self.assertEqual(response.status_code, 302)
			self.assertFalse(old_path.exists())
			replacement = product.label_images.get(side="front_left")
			self.assertEqual(replacement.pk, original.pk)
			with replacement.image.open("rb") as saved:
				self.assertEqual(saved.read(), b"new")
			with self.captureOnCommitCallbacks(execute=True):
				response = self.client.post(f"/cellar/product/{product.pk}/", {
					"cellar": cellar.pk, "name": product.name, "year": product.year, "style": style.pk,
					"current_value": "0", "vinyard": "", "csr": "", "producer_url": "", "remove_label_sides": "back_right",
				})
			self.assertEqual(response.status_code, 302)
			self.assertEqual(set(product.label_images.values_list("side", flat=True)), set(sides) - {"back_right"})

	@patch("cellar.views.extract_product_from_image")
	def test_product_rejects_invalid_rotated_image_before_saving(self, analyze_label):
		owner = User.objects.create_user(username="invalid-rotated-label-owner")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Invalid Label Style", cellar=cellar)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		response = self.client.post("/cellar/product/add/", {
			"cellar": cellar.pk, "name": "Invalid Label Wine", "year": "2020", "style": style.pk,
			"current_value": "0", "vinyard": "", "csr": "", "producer_url": "", "save_label_images": "on",
			"back_left_label_image": SimpleUploadedFile("label.heic", b"bad", content_type="image/heic"),
		})
		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'Use a JPEG, PNG, or WebP image for the back left 30 degrees label.')
		self.assertFalse(Product.objects.filter(cellar=cellar, name="Invalid Label Wine").exists())
		oversized = SimpleUploadedFile("large.jpg", b"x" * (MAX_IMAGE_BYTES + 1), content_type="image/jpeg")
		response = self.client.post("/cellar/product/add/", {
			"cellar": cellar.pk, "name": "Oversized Label Wine", "year": "2020", "style": style.pk,
			"current_value": "0", "vinyard": "", "csr": "", "producer_url": "", "save_label_images": "on",
			"front_right_label_image": oversized,
		})
		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'The front right 30 degrees label is too large.')
		self.assertFalse(Product.objects.filter(cellar=cellar, name="Oversized Label Wine").exists())
		oversized = SimpleUploadedFile("large.jpg", b"x" * (MAX_IMAGE_BYTES + 1), content_type="image/jpeg")
		response = self.client.post("/cellar/product/analyze-label/", {"back_right_label_image": oversized})
		self.assertEqual(response.status_code, 413)
		analyze_label.assert_not_called()

	@override_settings(VISION_API_KEY="test-key", VISION_API_URL="https://vision.example", VISION_MODEL="vision-model")
	@patch("cellar.views.extract_product_from_image")
	def test_rescan_with_only_a_saved_rotated_view(self, analyze_label):
		with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
			owner = User.objects.create_user(username="rotated-only-label-owner")
			create_default_cellar_and_rack(owner)
			cellar = Cellar.objects.get(owner=owner)
			style = Style.objects.create(name="Rotated Only Style", cellar=cellar)
			product = Product.objects.create(cellar=cellar, name="Rotated Only Wine", style=style)
			image = ProductLabelImage.objects.create(product=product, side=ProductLabelImage.BACK_RIGHT)
			image.image.save("back_right.jpg", SimpleUploadedFile("back_right.jpg", b"rotated"))
			self.client.force_login(owner)
			self.client.get("/cellar/r")
			page = self.client.get(f"/cellar/product/{product.pk}/")
			self.assertContains(page, 'data-has-saved-labels="true"')
			self.assertContains(page, 'View saved back right 30 degrees label')
			analyze_label.return_value = {"name": product.name}
			response = self.client.post("/cellar/product/analyze-label/", {"product_id": product.pk})
			self.assertEqual(response.status_code, 200)
			analyze_label.assert_called_once_with(b"rotated", "image/jpeg")

	@patch("cellar.views.extract_product_from_image")
	def test_label_analysis_rejects_duplicate_images_for_one_view(self, analyze_label):
		owner = User.objects.create_user(username="duplicate-label-view-owner")
		create_default_cellar_and_rack(owner)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		response = self.client.post("/cellar/product/analyze-label/", {
			"front_left_label_image": [
				SimpleUploadedFile("first.jpg", b"first", content_type="image/jpeg"),
				SimpleUploadedFile("second.jpg", b"second", content_type="image/jpeg"),
			],
		})
		self.assertEqual(response.status_code, 400)
		analyze_label.assert_not_called()

	@patch("cellar.views.extract_product_from_image")
	def test_label_analysis_rejects_unsupported_images(self, analyze_label):
		owner = User.objects.create_user(username="label-type-user")
		create_default_cellar_and_rack(owner)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		image = SimpleUploadedFile("label.heic", b"heic-data", content_type="image/heic")
		response = self.client.post("/cellar/product/analyze-label/", {"label_image": image})
		self.assertEqual(response.status_code, 415)
		analyze_label.assert_not_called()

	@patch("cellar.views.extract_product_from_image", side_effect=VisionConfigurationError("Configure vision API"))
	def test_label_analysis_reports_missing_provider_configuration(self, analyze_label):
		owner = User.objects.create_user(username="label-config-user")
		create_default_cellar_and_rack(owner)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		image = SimpleUploadedFile("label.png", b"png-data", content_type="image/png")
		response = self.client.post("/cellar/product/analyze-label/", {"label_image": image})
		self.assertEqual(response.status_code, 503)
		self.assertEqual(response.json()["message"], "Configure vision API")

	def test_product_create_edit_copy_and_import_without_variety(self):
		owner = User.objects.create_superuser(username="product-workflow-user", password="test-password")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Workflow Style", cellar=cellar)
		region = CountryStateRegion.objects.filter(cellar__isnull=True).first()
		self.client.force_login(owner)
		data = {"name": "Workflow Wine", "year": "2020", "cellar": cellar.pk,
			"style": style.pk, "csr": region.pk, "vinyard": "Estate", "current_value": "10.00", "producer_url": ""}
		response = self.client.post("/cellar/product/add/", data)
		self.assertEqual(response.status_code, 302)
		product = Product.objects.get(name="Workflow Wine")
		edit_response = self.client.get(f"/cellar/product/{product.pk}/")
		copy_response = self.client.get(f"/cellar/product/copy/{product.pk}")
		self.assertEqual(edit_response.status_code, 200)
		self.assertEqual(copy_response.status_code, 200)
		self.assertNotIn("variety", edit_response.context["form"].fields)
		self.assertNotIn("variety", copy_response.context["form"].fields)
		self.assertEqual(copy_response.context["form"].initial["name"], product.name)
		csv_content = (
			"name,year,style_id,vinyard,csr_id,current_value,producer_url,stock,variety\n"
			f"Imported Wine,2021,{style.pk},Estate,{region.pk},12.00,,1,Legacy\n"
		).encode()
		admin_role = Role.objects.get(name="Admin", namespace="cellar")
		self.client.get(f"/help/role/{admin_role.pk}/")
		import_response = self.client.post("/cellar/product/import/", {
			"myfile": SimpleUploadedFile("products.csv", csv_content, content_type="text/csv"),
		})
		self.assertEqual(import_response.status_code, 302)
		imported = Product.objects.get(name="Imported Wine")
		self.assertEqual(imported.csr_id, region.pk)
		self.assertEqual(Inventory.objects.filter(product=imported, status=Inventory.UNRACKED).count(), 1)

	def test_product_actions_are_available_in_shared_popup(self):
		owner = User.objects.create_user(username="product-action-size-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Action Style", cellar=cellar)
		for count in (1, 2):
			product = Product.objects.create(cellar=cellar, name=f"Action Wine {count}", style=style)
			for number in range(count):
				Inventory.objects.create(cellar=cellar, product=product, status=Inventory.INSTOCK)
			if count == 1:
				Inventory.objects.create(cellar=cellar, product=product, status=Inventory.UNRACKED)
		self.client.force_login(owner)

		response = self.client.get("/cellar/product/list/")

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'data-bs-target="#productActionsModal"', count=2)
		self.assertContains(response, 'id="productActionsModal"', count=1)
		self.assertContains(response, 'class="product-reserve-form mt-3"', count=2)
		self.assertContains(response, 'max="1" value="1" required')
		self.assertContains(response, 'max="2" value="1" required')
		self.assertContains(response, 'Request(productId, userId, volume);')
		self.assertContains(response, 'position: sticky;')
		self.assertContains(response, 'product-actions-column')
		self.assertContains(response, '>Rack Product</a>')
		self.assertContains(response, '>Unrack bottles</a>', count=2)
		self.assertContains(response, '>List purchases</a>', count=2)
		self.assertContains(response, '>Copy product</a>', count=2)

	def test_product_action_marks_unracked_bottles_used_and_allows_return(self):
		owner = User.objects.create_superuser(username="use-unracked-admin", password="test-password")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Use Unracked Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Use Unracked Wine", style=style)
		unracked = [Inventory.objects.create(cellar=cellar, product=product, status=Inventory.UNRACKED) for _ in range(3)]
		in_stock = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.INSTOCK)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		page = self.client.get("/cellar/product/list/")
		self.assertContains(page, f'action="/cellar/product/{product.pk}/use-unracked/"')
		self.assertContains(page, "Mark used")

		response = self.client.post(f"/cellar/product/{product.pk}/use-unracked/", {"volume": 2})
		self.assertRedirects(response, "/cellar/product/list/", fetch_redirect_response=False)
		for bottle in unracked:
			bottle.refresh_from_db()
		in_stock.refresh_from_db()
		self.assertEqual([bottle.status for bottle in unracked], [Inventory.SUPPLIED, Inventory.SUPPLIED, Inventory.UNRACKED])
		self.assertEqual(in_stock.status, Inventory.INSTOCK)
		self.assertEqual(unracked[0].last_actioned_by_id, owner.pk)
		pick_list = unracked[0].request
		self.assertIsNotNone(pick_list)
		self.assertFalse(pick_list.active)
		self.assertEqual(unracked[1].request_id, pick_list.pk)
		self.assertEqual(RequestInventory.objects.filter(request=pick_list, location__isnull=True).count(), 2)
		self.assertContains(self.client.get(f"/cellar/request/{pick_list.pk}/"), "Use Unracked Wine")

		admin_role = Role.objects.get(name="Admin", namespace="cellar")
		self.client.get(f"/help/role/{admin_role.pk}/")
		rows = list(csv.reader(self.client.get("/cellar/inventory/used/").content.decode().splitlines()))
		self.assertEqual([row[1:4] for row in rows[1:]], [[product.name, str(product.year), ""], [product.name, str(product.year), ""]])
		response = self.client.post(f"/cellar/request/return/{unracked[0].pk}/", {"destination": "unracked"})
		self.assertEqual(response.status_code, 302)
		rows = list(csv.reader(self.client.get("/cellar/inventory/used/").content.decode().splitlines()))
		self.assertEqual(len(rows), 2)
		self.assertEqual(Inventory.objects.filter(cellar=cellar, product=product, status=Inventory.UNRACKED).count(), 2)

	def test_use_unracked_validates_quantity_and_preserves_active_pick_list(self):
		owner = User.objects.create_user(username="use-unracked-validation-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Use Unracked Validation Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Use Unracked Validation Wine", style=style)
		unracked = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.UNRACKED)
		incorrectly_racked = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.UNRACKED)
		location = Location.objects.get(rack=rack, row=1, column=1)
		location.inventory = incorrectly_racked
		location.save(update_fields=["inventory"])
		pick_list = Request.objects.create(cellar=cellar)
		reserved = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.RESERVED, request=pick_list)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		url = f"/cellar/product/{product.pk}/use-unracked/"
		self.assertEqual(self.client.get(url).status_code, 405)

		for volume in ("", "0", "-1", "abc", "1.5", "2", "999999999999999999999999999"):
			with self.subTest(volume=volume):
				response = self.client.post(url, {"volume": volume}, follow=True)
				self.assertEqual(response.status_code, 200)
				self.assertContains(response, "Choose at least one bottle." if volume in ("", "0", "-1", "abc", "1.5") else "Not enough unracked bottles are available.")
				unracked.refresh_from_db()
				self.assertEqual(unracked.status, Inventory.UNRACKED)
				self.assertEqual(Request.objects.filter(cellar=cellar).count(), 1)

		self.assertEqual(self.client.post(url, {"volume": 1}).status_code, 302)
		unracked.refresh_from_db()
		incorrectly_racked.refresh_from_db()
		reserved.refresh_from_db()
		pick_list.refresh_from_db()
		self.assertEqual(unracked.status, Inventory.SUPPLIED)
		self.assertEqual(incorrectly_racked.status, Inventory.UNRACKED)
		self.assertEqual(reserved.status, Inventory.RESERVED)
		self.assertTrue(pick_list.active)
		self.assertNotEqual(unracked.request_id, pick_list.pk)

	def test_use_unracked_requires_permission_and_cellar_access(self):
		owner = User.objects.create_user(username="use-unracked-permission-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Use Unracked Permission Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Use Unracked Permission Wine", style=style)
		bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.UNRACKED)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		url = f"/cellar/product/{product.pk}/use-unracked/"
		read_only_role = Role.objects.get(name="Read Only", namespace="cellar")
		self.client.get(f"/help/role/{read_only_role.pk}/")
		read_only_page = self.client.get("/cellar/product/list/")
		self.assertNotContains(read_only_page, f'id="use-unracked-volume-{product.pk}"')
		self.assertNotContains(read_only_page, f'action="/cellar/product/{product.pk}/use-unracked/"')
		self.assertEqual(self.client.post(url, {"volume": 1}).status_code, 403)
		UserRole.objects.filter(user=owner, role__namespace="cellar").update(active=False)
		self.assertEqual(self.client.post(url, {"volume": 1}).status_code, 403)

		full_role = Role.objects.get(name="Full Access", namespace="cellar")
		UserRole.objects.filter(user=owner, role=full_role).update(active=True)
		other_owner = User.objects.create_user(username="use-unracked-other-user")
		other_cellar = Cellar.objects.create(name="Use Unracked Other Cellar", owner=other_owner)
		other_product = Product.objects.create(cellar=other_cellar, name="Other Unracked Wine", style=style)
		other_bottle = Inventory.objects.create(cellar=other_cellar, product=other_product, status=Inventory.UNRACKED)
		session = self.client.session
		session["cellar"] = other_cellar.pk
		session.save()
		self.assertEqual(self.client.post(f"/cellar/product/{other_product.pk}/use-unracked/", {"volume": 1}).status_code, 404)
		bottle.refresh_from_db()
		other_bottle.refresh_from_db()
		self.assertEqual(bottle.status, Inventory.UNRACKED)
		self.assertEqual(other_bottle.status, Inventory.UNRACKED)

	def test_use_unracked_requires_csrf_and_hides_unavailable_action(self):
		owner = User.objects.create_user(username="use-unracked-csrf-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Use Unracked CSRF Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Use Unracked CSRF Wine", style=style)
		empty_product = Product.objects.create(cellar=cellar, name="Empty CSRF Wine", style=style)
		bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.UNRACKED)
		client = Client(enforce_csrf_checks=True)
		client.force_login(owner)
		page = client.get("/cellar/product/list/")
		self.assertContains(page, f'id="use-unracked-volume-{product.pk}"')
		self.assertNotContains(page, f'id="use-unracked-volume-{empty_product.pk}"')
		url = f"/cellar/product/{product.pk}/use-unracked/"
		self.assertEqual(client.post(url, {"volume": 1}).status_code, 403)
		csrf_token = client.cookies["csrftoken"].value
		self.assertEqual(client.post(url, {"volume": 1}, HTTP_X_CSRFTOKEN=csrf_token).status_code, 302)
		bottle.refresh_from_db()
		self.assertEqual(bottle.status, Inventory.SUPPLIED)
		product.active = False
		product.save(update_fields=["active"])
		self.assertNotContains(client.get("/cellar/product/list/archived"), f'id="use-unracked-volume-{product.pk}"')
		self.assertEqual(client.post(url, {"volume": 1}, HTTP_X_CSRFTOKEN=csrf_token).status_code, 404)

	def test_product_popup_archive_and_restore(self):
		owner = User.objects.create_user(username="product-popup-archive-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Popup Archive Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Popup Archive Wine", style=style)
		self.client.force_login(owner)
		response = self.client.get("/cellar/product/list/")
		self.assertContains(response, f'data-bs-recordpath="/cellar/product/delete/{product.pk}/"')
		self.assertContains(response, 'name="delete_label_images"')
		self.assertContains(response, 'archive-product-prompt')
		response = self.client.post(f"/cellar/product/delete/{product.pk}/")
		self.assertRedirects(response, "/cellar/product/list/", fetch_redirect_response=False)
		product.refresh_from_db()
		self.assertFalse(product.active)
		response = self.client.get("/cellar/product/list/archived")
		self.assertContains(response, f'action="/cellar/product/restore/{product.pk}/"')
		response = self.client.post(f"/cellar/product/restore/{product.pk}/")
		self.assertRedirects(response, "/cellar/product/list/", fetch_redirect_response=False)
		product.refresh_from_db()
		self.assertTrue(product.active)

	def test_archiving_removes_saved_images_only_when_requested(self):
		with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
			owner = User.objects.create_user(username="archive-label-user")
			create_default_cellar_and_rack(owner)
			cellar = Cellar.objects.get(owner=owner)
			style = Style.objects.create(name="Archive Label Style", cellar=cellar)
			product = Product.objects.create(cellar=cellar, name="Archive Label Wine", style=style)
			image = ProductLabelImage.objects.create(product=product, side=ProductLabelImage.FRONT)
			image.image.save("front.jpg", SimpleUploadedFile("front.jpg", b"image"))
			path = Path(image.image.path)
			back = ProductLabelImage.objects.create(product=product, side=ProductLabelImage.BACK)
			back.image.save("back.jpg", SimpleUploadedFile("back.jpg", b"back"))
			back_path = Path(back.image.path)
			self.client.force_login(owner)
			self.client.get("/cellar/r")
			with self.captureOnCommitCallbacks(execute=True):
				response = self.client.post(f"/cellar/product/delete/{product.pk}/")
			self.assertEqual(response.status_code, 302)
			self.assertTrue(path.exists())
			self.assertTrue(back_path.exists())
			self.assertTrue(ProductLabelImage.objects.filter(pk=image.pk).exists())
			with self.captureOnCommitCallbacks(execute=True):
				response = self.client.post(f"/cellar/product/delete/{product.pk}/", {"delete_label_images": "on"})
			self.assertEqual(response.status_code, 302)
			self.assertFalse(path.exists())
			self.assertFalse(back_path.exists())
			self.assertFalse(ProductLabelImage.objects.filter(pk=image.pk).exists())
			self.assertFalse(ProductLabelImage.objects.filter(pk=back.pk).exists())

	def test_archive_keeps_a_file_referenced_by_another_product(self):
		with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
			owner = User.objects.create_user(username="shared-label-removal-user")
			create_default_cellar_and_rack(owner)
			cellar = Cellar.objects.get(owner=owner)
			style = Style.objects.create(name="Shared Label Style", cellar=cellar)
			first = Product.objects.create(cellar=cellar, name="First Shared Label Wine", style=style)
			second = Product.objects.create(cellar=cellar, name="Second Shared Label Wine", style=style)
			image = ProductLabelImage.objects.create(product=first, side=ProductLabelImage.FRONT)
			image.image.save("shared.jpg", SimpleUploadedFile("shared.jpg", b"shared"))
			image_path = Path(image.image.path)
			other_image = ProductLabelImage.objects.create(product=second, side=ProductLabelImage.FRONT, image=image.image.name)
			self.client.force_login(owner)
			self.client.get("/cellar/r")
			with self.captureOnCommitCallbacks(execute=True):
				response = self.client.post(f"/cellar/product/delete/{first.pk}/", {"delete_label_images": "on"})
			self.assertEqual(response.status_code, 302)
			self.assertTrue(image_path.exists())
			self.assertTrue(ProductLabelImage.objects.filter(pk=other_image.pk).exists())

	def test_image_removal_requires_csrf(self):
		with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
			owner = User.objects.create_user(username="label-removal-csrf-user")
			create_default_cellar_and_rack(owner)
			cellar = Cellar.objects.get(owner=owner)
			style = Style.objects.create(name="CSRF Label Style", cellar=cellar)
			product = Product.objects.create(cellar=cellar, name="CSRF Label Wine", style=style)
			image = ProductLabelImage.objects.create(product=product, side=ProductLabelImage.FRONT)
			image.image.save("front.jpg", SimpleUploadedFile("front.jpg", b"image"))
			image_path = Path(image.image.path)
			client = Client(enforce_csrf_checks=True)
			client.force_login(owner)
			client.get("/cellar/r")
			self.assertEqual(client.post(f"/cellar/product/delete/{product.pk}/", {"delete_label_images": "on"}).status_code, 403)
			self.assertTrue(image_path.exists())
			with self.captureOnCommitCallbacks(execute=True):
				response = client.post(f"/cellar/product/delete/{product.pk}/", {"delete_label_images": "on"},
					HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value)
			self.assertEqual(response.status_code, 302)
			self.assertFalse(image_path.exists())

	def test_product_list_query_count_is_bounded(self):
		owner = User.objects.create_user(username="product-query-count-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Product Query Style", cellar=cellar)
		for number in range(25):
			product = Product.objects.create(cellar=cellar, name=f"Query Product {number}", style=style)
			for _ in range(3):
				Inventory.objects.create(cellar=cellar, product=product, status=Inventory.UNRACKED)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		with CaptureQueriesContext(connection) as queries:
			response = self.client.get("/cellar/product/list/")
		self.assertEqual(response.status_code, 200)
		self.assertLess(len(queries), 80)

	def test_product_list_shows_all_products_without_pagination(self):
		owner = User.objects.create_user(username="product-unpaginated-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Product Style", cellar=cellar)
		for number in range(25):
			product = Product.objects.create(cellar=cellar, name=f"Product {number:02d}", style=style)
		self.client.force_login(owner)

		response = self.client.get("/cellar/product/list/?sort=-name&page=2")

		self.assertEqual(response.status_code, 200)
		self.assertEqual(len(response.context["table"].rows), 25)
		self.assertContains(response, "Product 00")
		self.assertContains(response, "Product 24")
		self.assertContains(response, f'href="/cellar/product/{product.pk}/"')
		self.assertNotContains(response, "Visible columns")
		self.assertNotContains(response, "django_tables2_column_shifter")
		self.assertFalse(hasattr(response.context["table"], "page"))
		self.assertEqual(response.context["table"].rows[0].record.name, "Product 24")

	def test_products_search_matches_name_year_and_style(self):
		owner = User.objects.create_user(username="product-search-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Cabernet", description="Red fortified wine", cellar=cellar)
		Product.objects.create(
			cellar=cellar,
			name="Reserve Label",
			year=2018,
			style=style,
		)
		Product.objects.create(
			cellar=cellar,
			name="Everyday Bottle",
			year=2020,
			style=Style.objects.get(name="Merlot"),
		)
		white_style = Style.objects.create(name="Field Blend", description="White dessert wine", cellar=cellar)
		Product.objects.create(cellar=cellar, name="Late Harvest", year=2019, style=white_style)
		Product.objects.create(cellar=cellar, name="Desert Label", year=2019, style=style)
		self.client.force_login(owner)

		for query, expected in (
			("Reserve", ["Reserve Label"]),
			("2018", ["Reserve Label"]),
			("Cabernet", ["Reserve Label", "Desert Label"]),
			("red", ["Reserve Label", "Everyday Bottle", "Desert Label"]),
			("fortified", ["Reserve Label", "Desert Label"]),
			("white", ["Late Harvest"]),
			("dessert", ["Late Harvest"]),
			("desert", ["Late Harvest", "Desert Label"]),
			("white desert", ["Late Harvest"]),
		):
			with self.subTest(query=query):
				response = self.client.get("/cellar/product/list/", {"ex": query})
				self.assertEqual(response.status_code, 200)
				self.assertEqual(
					list(response.context["filter"].qs.values_list("name", flat=True)),
					expected,
				)

	def test_inventory_search_highlights_matching_style(self):
		owner = User.objects.create_user(username="inventory-search-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		cabernet = Style.objects.create(name="Cabernet", cellar=cellar)
		merlot = Style.objects.get(name="Merlot")
		matching_product = Product.objects.create(cellar=cellar, name="Reserve Label", year=2018, style=cabernet)
		other_product = Product.objects.create(cellar=cellar, name="Everyday Bottle", year=2020, style=merlot)
		matching_inventory = Inventory.objects.create(cellar=cellar, product=matching_product, status=Inventory.INSTOCK)
		other_inventory = Inventory.objects.create(cellar=cellar, product=other_product, status=Inventory.INSTOCK)
		first_location = Location.objects.get(rack=rack, row=1, column=1)
		first_location.inventory = matching_inventory
		first_location.save()
		second_location = Location.objects.create(rack=rack, row=1, column=2)
		second_location.inventory = other_inventory
		second_location.save()
		self.client.force_login(owner)

		response = self.client.get("/cellar/r?ex=Cabernet")

		self.assertEqual(response.status_code, 200)
		self.assertSetEqual(set(response.context["matching_product_ids"]), {matching_product.pk})
		self.assertContains(response, "search-match")
		self.assertContains(response, "search-dim")
		self.assertContains(response, 'id="rack-search-form" method="get"')
		self.assertContains(response, 'form="rack-search-form"', count=2)
		self.assertContains(response, '[role="search"] .btn {')
		self.assertContains(response, 'justify-content: center;')

	def test_style_archive_posts_and_redirects_to_style_list(self):
		owner = User.objects.create_user(username="style-archive-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Archive Test Style", cellar=cellar)
		self.client.force_login(owner)

		response = self.client.post(f"/cellar/style/delete/{style.pk}/")

		self.assertEqual(response.status_code, 302)
		self.assertEqual(response.url, "/cellar/style/list/")
		style.refresh_from_db()
		self.assertFalse(style.active)

	def test_region_archive_form_posts_and_archives_record(self):
		owner = User.objects.create_user(username="region-archive-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		region = CountryStateRegion.objects.create(
			country="Test Country",
			state="Test State",
			region="Test Region",
			cellar=cellar,
		)
		self.client.force_login(owner)

		list_response = self.client.get("/cellar/csr/list/", {"ex": "Test Country"})
		self.assertEqual(list_response.status_code, 200)
		self.assertContains(list_response, f'action="/cellar/csr/delete/{region.pk}/"')

		response = self.client.post(f"/cellar/csr/delete/{region.pk}/")
		self.assertEqual(response.status_code, 302)
		self.assertEqual(response.url, "/cellar/csr/list/")
		region.refresh_from_db()
		self.assertFalse(region.active)

	def test_region_list_shows_all_filtered_regions_without_pagination(self):
		owner = User.objects.create_user(username="region-unpaginated-user")
		create_default_cellar_and_rack(owner)
		self.client.force_login(owner)

		response = self.client.get("/cellar/csr/list/", {"ex": "Australia", "sort": "region", "page": 2})

		self.assertEqual(response.status_code, 200)
		rows = list(response.context["table"].rows)
		self.assertGreater(len(rows), 20)
		self.assertEqual(len(rows), CountryStateRegion.objects.filter(country="Australia").count())
		self.assertEqual([row.record.region for row in rows], sorted(row.record.region for row in rows))
		self.assertContains(response, "Adelaide Hills")
		self.assertContains(response, "Yarra Valley")
		self.assertNotContains(response, "Marlborough")
		self.assertContains(response, 'value="Australia"')
		self.assertContains(response, 'href="/cellar/csr/list/">Clear</a>')
		self.assertContains(self.client.get("/cellar/csr/list/", {"ex": "no-such-region"}), "No regions found")
		self.assertFalse(hasattr(response.context["table"], "page"))

	def test_region_search_matches_country_state_and_region(self):
		owner = User.objects.create_user(username="region-search-user")
		create_default_cellar_and_rack(owner)
		self.client.force_login(owner)
		for query in ("australia", "victoria", "yarra", "victoria yarra"):
			with self.subTest(query=query):
				response = self.client.get("/cellar/csr/list/", {"ex": query})
				self.assertEqual(response.status_code, 200)
				self.assertTrue(any(row.record.region == "Yarra Valley" for row in response.context["table"].rows))

	def test_seeded_wine_regions_are_shared_and_region_links_work(self):
		owner = User.objects.create_user(username="wine-regions-user")
		create_default_cellar_and_rack(owner)
		self.client.force_login(owner)
		for country, state, region in (
			("Australia", "South Australia", "Barossa Valley"),
			("Australia", "Victoria", "Yarra Valley"),
			("Australia", "New South Wales", "Hunter Valley"),
			("Australia", "Western Australia", "Margaret River"),
			("Australia", "Tasmania", "Tamar Valley"),
			("Australia", "Queensland", "Granite Belt"),
			("New Zealand", "South Island", "Marlborough"),
			("France", "Nouvelle-Aquitaine", "Bordeaux"),
		):
			self.assertTrue(CountryStateRegion.objects.filter(country=country, state=state, region=region, cellar__isnull=True).exists())

		product_response = self.client.get("/cellar/product/add/")
		self.assertEqual(product_response.status_code, 200)
		self.assertTrue(product_response.context["form"].fields["csr"].queryset.filter(region="Margaret River", cellar__isnull=True).exists())
		region_response = self.client.get("/cellar/csr/list/")
		self.assertEqual(region_response.status_code, 200)
		region = CountryStateRegion.objects.get(country="Australia", state="South Australia", region="Barossa Valley")
		self.assertContains(region_response, f'href="/cellar/csr/{region.pk}/"')

	def test_seeding_preserves_existing_cellar_regions(self):
		owner = User.objects.create_user(username="existing-region-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		CountryStateRegion.objects.filter(country="Australia", state="Victoria", region="Yarra Valley").delete()
		region = CountryStateRegion.objects.create(
			country="australia", state="victoria", region="yarra valley", cellar=cellar, active=False,
		)
		migration = import_module("cellar.migrations.0003_seed_wine_regions")
		count = CountryStateRegion.objects.count()
		migration.seed_wine_regions(apps, SimpleNamespace(connection=connection))
		migration.seed_wine_regions(apps, SimpleNamespace(connection=connection))
		region.refresh_from_db()
		self.assertFalse(region.active)
		self.assertEqual(region.cellar_id, cellar.pk)
		self.assertEqual(CountryStateRegion.objects.count(), count)
		self.assertEqual(CountryStateRegion.objects.filter(country__iexact="Australia", state__iexact="Victoria", region__iexact="Yarra Valley").count(), 1)

	def test_rack_product_ajax_can_update_heading_without_badge(self):
		owner = User.objects.create_user(username="rack-product-detail-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		style = Style.objects.create(name="Test Style", cellar=cellar)
		product = Product.objects.create(
			cellar=cellar,
			name="Test Wine",
			style=style,
		)
		self.client.force_login(owner)

		response = self.client.get(f"/cellar/rack/productview/{product.pk}/")

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'id="heading">Test Wine')
		self.assertContains(response, "if (badge)")
		self.assertContains(response, "data['name'] + ' ' + data['year']")

	def test_product_allocation_can_put_two_bottles_in_one_cell(self):
		owner = User.objects.create_user(username="two-bottle-allocation-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Two Bottle Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Two Bottle Wine", style=style)
		bottles = [
			Inventory.objects.create(cellar=cellar, product=product, status=Inventory.UNRACKED)
			for _ in range(2)
		]
		location = Location.objects.get(rack=rack, row=1, column=1)
		self.client.force_login(owner)

		page = self.client.get(f"/cellar/rack/productview/{product.pk}/")
		self.assertEqual(page.status_code, 200)
		self.assertContains(page, f'id="slot-{location.pk}-1"')
		self.assertContains(page, f'id="slot-{location.pk}-2"')

		for slot in (1, 2):
			response = self.client.post(
				f"/cellar/rackproduct/{location.pk}/",
				data=f'{{"payload": {{"product_pk": {product.pk}, "slot": {slot}}}}}',
				content_type="application/json",
				HTTP_X_REQUESTED_WITH="XMLHttpRequest",
			)
			self.assertEqual(response.status_code, 200)
			self.assertEqual(response.json()["status"], "OK")

		location.refresh_from_db()
		self.assertEqual(
			{location.inventory_id, location.inventory2_id},
			{bottle.pk for bottle in bottles},
		)
		self.assertEqual(
			Inventory.objects.filter(pk__in=[bottle.pk for bottle in bottles], status=Inventory.INSTOCK).count(),
			2,
		)

	def test_allocation_and_unrack_modes_only_perform_selected_action(self):
		owner = User.objects.create_user(username="rack-mode-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Mode Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Mode Wine", style=style)
		stock = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.INSTOCK)
		unracked = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.UNRACKED)
		location = Location.objects.get(rack=rack, row=1, column=1)
		location.inventory = stock
		location.save(update_fields=["inventory"])
		self.client.force_login(owner)
		url = f"/cellar/rack/productview/{product.pk}/"
		allocate_page = self.client.get(url + "?mode=allocate")
		self.assertContains(allocate_page, '?mode=allocate" aria-current="page">Allocate</a>')
		self.assertNotContains(allocate_page, f'id="slot-{location.pk}-1"')
		self.assertContains(allocate_page, f'id="slot-{location.pk}-2"')
		unrack_page = self.client.get(url + "?mode=unrack")
		self.assertContains(unrack_page, '?mode=unrack" aria-current="page">Unrack</a>')
		self.assertContains(unrack_page, f'id="slot-{location.pk}-1"')
		self.assertNotContains(unrack_page, f'id="slot-{location.pk}-2"')
		endpoint = f"/cellar/rackproduct/{location.pk}/"
		for action, slot, expected in (("allocate", 1, "OCCUPIED"), ("unrack", 2, "EMPTY")):
			response = self.client.post(endpoint,
				data=f'{{"payload": {{"product_pk": {product.pk}, "slot": {slot}, "action": "{action}"}}}}',
				content_type="application/json", HTTP_X_REQUESTED_WITH="XMLHttpRequest")
			self.assertEqual(response.json()["status"], expected)
		location.refresh_from_db()
		unracked.refresh_from_db()
		self.assertEqual(location.inventory_id, stock.pk)
		self.assertIsNone(location.inventory2_id)
		self.assertEqual(unracked.status, Inventory.UNRACKED)
		response = self.client.post(endpoint,
			data=f'{{"payload": {{"product_pk": {product.pk}, "slot": 1, "action": "unrack"}}}}',
			content_type="application/json", HTTP_X_REQUESTED_WITH="XMLHttpRequest")
		self.assertEqual(response.json()["status"], "OK")
		response = self.client.post(endpoint,
			data=f'{{"payload": {{"product_pk": {product.pk}, "slot": 1, "action": "allocate"}}}}',
			content_type="application/json", HTTP_X_REQUESTED_WITH="XMLHttpRequest")
		self.assertEqual(response.json()["status"], "OK")

	def test_product_action_unracks_selected_bottle(self):
		owner = User.objects.create_user(username="unrack-product-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Unrack Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Unrack Wine", style=style)
		bottles = [Inventory.objects.create(cellar=cellar, product=product) for _ in range(2)]
		location = Location.objects.get(rack=rack, row=1, column=1)
		self.client.force_login(owner)
		for slot in (1, 2):
			response = self.client.post(
				f"/cellar/rackproduct/{location.pk}/",
				data=f'{{"payload": {{"product_pk": {product.pk}, "slot": {slot}}}}}',
				content_type="application/json", HTTP_X_REQUESTED_WITH="XMLHttpRequest",
			)
			self.assertEqual(response.json()["status"], "OK")
		products = self.client.get("/cellar/product/list/")
		self.assertContains(products, f'href="/cellar/rack/productview/{product.pk}/?mode=unrack">Unrack bottles</a>')
		allocation = self.client.get(f"/cellar/rack/productview/{product.pk}/?mode=unrack")
		self.assertContains(allocation, "<h1>Product allocation</h1>")
		self.assertContains(allocation, f'href="/cellar/rack/productview/{product.pk}/?mode=allocate">Allocate</a>')
		self.assertContains(allocation, f'href="/cellar/rack/productview/{product.pk}/?mode=unrack" aria-current="page">Unrack</a>')
		self.assertContains(allocation, 'href="/cellar/product/list/">Back to products</a>')
		self.assertContains(allocation, "slotElement.disabled = true;")
		self.assertContains(allocation, f'aria-label="Unrack Unrack Wine-2020, row 1, column 1, position 2"')
		response = self.client.post(
			f"/cellar/rackproduct/{location.pk}/",
			data=f'{{"payload": {{"product_pk": {product.pk}, "slot": 2}}}}',
			content_type="application/json", HTTP_X_REQUESTED_WITH="XMLHttpRequest",
		)
		self.assertEqual(response.json()["status"], "OK")
		location.refresh_from_db()
		bottles[1].refresh_from_db()
		self.assertEqual(location.inventory_id, bottles[0].pk)
		self.assertIsNone(location.inventory2_id)
		self.assertEqual(bottles[1].status, Inventory.UNRACKED)
		after_unrack = self.client.get(f"/cellar/rack/productview/{product.pk}/?mode=unrack")
		self.assertContains(after_unrack, '<span class="rack-slot unused" title="Empty bottle position"></span>')
		self.assertNotContains(after_unrack, f'id="slot-{location.pk}-2"')
		other_rack = Rack.objects.create(cellar=cellar, name="Second Unrack Rack")
		return_url = f"/cellar/rack/productview/{product.pk}/?mode=unrack"
		rack_switch = self.client.get(f"/cellar/rack/set/{other_rack.pk}/", HTTP_REFERER=f"http://testserver{return_url}")
		self.assertEqual(rack_switch.url, f"http://testserver{return_url}")
		self.assertContains(self.client.get(return_url), f'?mode=unrack" aria-current="page">Unrack</a>')

	def test_archiving_rack_unracks_both_slots(self):
		owner = User.objects.create_user(username="archive-two-slots-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Archive Style", cellar=cellar)
		product = Product.objects.create(name="Archive Wine", style=style, cellar=cellar)
		bottles = [Inventory.objects.create(cellar=cellar, product=product) for _ in range(2)]
		location = Location.objects.get(rack=rack, row=1, column=1)
		self.client.force_login(owner)
		for slot in (1, 2):
			response = self.client.post(
				f"/cellar/rackproduct/{location.pk}/",
				data=f'{{"payload": {{"product_pk": {product.pk}, "slot": {slot}}}}}',
				content_type="application/json",
				HTTP_X_REQUESTED_WITH="XMLHttpRequest",
			)
			self.assertEqual(response.json()["status"], "OK")
		response = self.client.post(f"/cellar/rack/delete/{rack.pk}/")
		self.assertEqual(response.status_code, 302)
		location.refresh_from_db()
		self.assertIsNone(location.inventory_id)
		self.assertIsNone(location.inventory2_id)
		self.assertEqual(Inventory.objects.filter(pk__in=[bottle.pk for bottle in bottles], status=Inventory.UNRACKED).count(), 2)

	def test_admin_link_is_available_to_staff_users(self):
		owner = User.objects.create_superuser(
			username="staff-admin",
			password="test-password",
			email="staff@example.com",
		)
		create_default_cellar_and_rack(owner)
		self.client.force_login(owner)

		response = self.client.get("/cellar/r")

		self.assertEqual(response.status_code, 200)
		self.assertNotContains(response, 'href="/admin/">Admin</a>')
		admin_role = Role.objects.get(name="Admin", namespace="cellar")
		self.client.get(f"/help/role/{admin_role.pk}/")
		response = self.client.get("/cellar/r")
		self.assertContains(response, 'href="/admin/">Admin</a>')

	def test_inventory_popup_returns_saved_label_image_ids(self):
		owner = User.objects.create_user(username="inventory-label-popup-owner")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Popup Label Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Popup Label Wine", style=style)
		inventory = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.INSTOCK)
		location = Location.objects.get(rack=rack, row=1, column=1)
		location.inventory = inventory
		location.save(update_fields=["inventory"])
		front = ProductLabelImage.objects.create(product=product, side=ProductLabelImage.FRONT)
		back = ProductLabelImage.objects.create(product=product, side=ProductLabelImage.BACK)
		rotated = ProductLabelImage.objects.create(product=product, side=ProductLabelImage.FRONT_LEFT)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		response = self.client.post(
			f"/cellar/info/{location.pk}/",
			data='{"payload": {}}',
			content_type="application/json",
			HTTP_X_REQUESTED_WITH="XMLHttpRequest",
		)
		self.assertEqual(response.status_code, 200)
		label_ids = {(image['pk'], image['side']) for image in response.json()['label_images']}
		self.assertEqual(label_ids, {(front.pk, 'front'), (back.pk, 'back'), (rotated.pk, 'front_left')})
		self.assertEqual(next(image['label'] for image in response.json()['label_images'] if image['pk'] == rotated.pk), 'Front left 30 degrees')
		for image in response.json()['label_images']:
			self.assertEqual(image['url'], f"/cellar/product/label-image/{image['pk']}/")

		ingress_response = self.client.post(
			f"/cellar/info/{location.pk}/",
			data='{"payload": {}}',
			content_type="application/json",
			HTTP_X_REQUESTED_WITH="XMLHttpRequest",
			HTTP_X_FORWARDED_PREFIX="/api/hassio_ingress/test-token",
			REMOTE_ADDR="172.30.32.2",
		)
		self.assertEqual(ingress_response.status_code, 200)
		for image in ingress_response.json()['label_images']:
			self.assertEqual(image['url'], f"/cellar/product/label-image/{image['pk']}/")

	def test_inventory_cell_ajax_returns_product_details(self):
		owner = User.objects.create_user(username="inventory-details-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Details Style", cellar=cellar)
		product = Product.objects.create(
			cellar=cellar,
			name="Details Wine",
			style=style,
			barcode="0012345678905",
			bottle_volume_ml=750,
			current_value="25.00",
			sensory_notes="Cherry and spice",
			sensory_notes_source="private source value",
		)
		inventory = Inventory.objects.create(
			cellar=cellar,
			product=product,
			status=Inventory.INSTOCK,
		)
		location = Location.objects.get(rack=rack, row=1, column=1)
		location.inventory = inventory
		second_product = Product.objects.create(
			cellar=cellar,
			name="Second Details Wine",
			style=style,
		)
		second_inventory = Inventory.objects.create(
			cellar=cellar,
			product=second_product,
			status=Inventory.INSTOCK,
		)
		location.inventory2 = second_inventory
		location.save()
		self.client.force_login(owner)
		rack_page = self.client.get("/cellar/r")
		self.assertEqual(rack_page.status_code, 200)
		self.assertContains(rack_page, 'id="infoModal"')
		self.assertContains(rack_page, 'id="rack-presentation-toggle"')
		self.assertContains(rack_page, 'body.rack-presentation-mode .rack-navigation')
		self.assertContains(rack_page, 'body.rack-presentation-mode .rack-page-controls')
		self.assertContains(rack_page, '<div class="container" id="rack-inventory-root">')
		self.assertNotContains(rack_page, 'body.rack-presentation-mode #rack-inventory-root {\n        display: flex;')
		self.assertNotContains(rack_page, 'background: transparent;')
		self.assertContains(rack_page, 'function resizePresentationRack()')
		self.assertContains(rack_page, '(availableWidth - (columns + 1) * horizontalSpacing) / columns')
		self.assertContains(rack_page, 'Math.floor(Math.min(\n            48,')
		self.assertContains(rack_page, '(availableHeight - (rows + 1) * verticalSpacing) / rows')
		self.assertContains(rack_page, 'Math.max(8, cellSize)')
		self.assertContains(rack_page, '.rack .rack-coordinate {\n        text-align: center;')
		self.assertContains(rack_page, '<td class="rack-coordinate disabled border-0">1</td>', count=2)
		self.assertContains(rack_page, 'event.key === "Escape"')
		self.assertContains(rack_page, 'infoIcon.className = "bi bi-info-circle";')
		self.assertContains(rack_page, 'function showProductDetails(product)')
		self.assertContains(rack_page, 'const appendLinkedText = (container, text) =>')
		self.assertContains(rack_page, '/(https?:\\/\\/[^\\s<]+)/gi')
		self.assertContains(rack_page, 'link.target = "_blank"')
		self.assertContains(rack_page, 'link.rel = "noopener noreferrer"')
		self.assertNotContains(rack_page, 'renderDetailsTable("csr", ["Product", "Country", "State", "Region"]')
		self.assertContains(rack_page, 'class="cell-pair inventory-cell"')
		self.assertContains(rack_page, 'box-shadow: 0 0 0 1px #495057;')
		self.assertContains(rack_page, 'data-bs-dismiss="modal">Close</button>')
		self.assertContains(rack_page, f'onclick="Info(\'{location.pk}\', \'{owner.pk}\')"')
		self.assertNotContains(rack_page, "request.session.request_enabled")
		session = self.client.session
		del session["cellar"]
		session.save()

		response = self.client.post(
			f"/cellar/info/{location.pk}/",
			data='{"payload": {}}',
			content_type="application/json",
			HTTP_X_REQUESTED_WITH="XMLHttpRequest",
		)
		self.assertEqual(response.status_code, 200)
		details = response.json()
		self.assertEqual(details["name"], "Details Wine")
		self.assertEqual(str(details["year"]), "2020")
		self.assertEqual(details["style"], "Details Style")
		self.assertEqual(details["barcode"], "0012345678905")
		self.assertEqual(details["bottle_volume_ml"], 750)
		self.assertEqual(details["current_value"], "25.00")
		self.assertEqual(details["sensory_notes"], "Cherry and spice")
		self.assertNotIn("sensory_notes_source", details)
		self.assertEqual((details["row"], details["column"]), (1, 1))
		self.assertNotIn("variety_data", details)
		self.assertEqual([item["name"] for item in details["items"]], ["Details Wine", "Second Details Wine"])
		self.assertEqual([item["slot"] for item in details["items"]], [1, 2])
		location.inventory = None
		location.save(update_fields=["inventory"])
		second_slot_response = self.client.post(
			f"/cellar/info/{location.pk}/",
			data='{"payload": {}}',
			content_type="application/json",
			HTTP_X_REQUESTED_WITH="XMLHttpRequest",
		)
		self.assertEqual(second_slot_response.json()["items"][0]["slot"], 2)
		self.assertContains(rack_page, 'reserveButton.addEventListener("click", () => Reserve(cell, item.slot));')
		self.assertContains(rack_page, 'pickButton.textContent = "Pick"')
		self.assertContains(rack_page, 'pickButton.addEventListener("click", () => PickBottle(cell, user, item.slot));')
		self.assertContains(rack_page, 'coordinates.textContent = `Row ${data.row}, Column ${data.column}`;')
		self.assertContains(rack_page, 'status.textContent = `Position ${item.slot}${item.reserved !== "In Stock"')
		self.assertNotContains(rack_page, 'item.slot}: ${item.reserved}`')
		self.assertContains(rack_page, 'status.textContent = `Position ${item.slot}${item.reserved !== "In Stock"')
		self.assertNotContains(rack_page, 'productItems.length === 1 ? product.reserved : ""')
		self.assertNotContains(rack_page, "Reserve ' + item.name")

	def test_inventory_popup_keeps_identical_bottle_positions_independent(self):
		owner = User.objects.create_user(username="inventory-grouped-popup-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Grouped Popup Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Grouped Popup Wine", style=style)
		front = ProductLabelImage.objects.create(product=product, side=ProductLabelImage.FRONT)
		first = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.INSTOCK)
		second = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.INSTOCK)
		location = Location.objects.get(rack=rack, row=1, column=1)
		location.inventory = first
		location.inventory2 = second
		location.save(update_fields=["inventory", "inventory2"])
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		info_url = f"/cellar/info/{location.pk}/"
		headers = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
		response = self.client.post(info_url, data='{"payload": {}}', content_type="application/json", **headers)
		items = response.json()["items"]
		self.assertEqual([item["slot"] for item in items], [1, 2])
		self.assertEqual([item["product_pk"] for item in items], [product.pk, product.pk])
		self.assertEqual([item["label_images"][0]["pk"] for item in items], [front.pk, front.pk])

		for slot, bottle in ((2, second), (1, first)):
			response = self.client.post(f"/cellar/pick/{location.pk}/", data=json.dumps({"payload": {"slot": slot}}),
				content_type="application/json", **headers)
			self.assertEqual(response.status_code, 200)
			bottle.refresh_from_db()
			self.assertEqual(bottle.status, Inventory.SUPPLIED)

	def test_reservation_add_with_csrf(self):
		owner = User.objects.create_user(username="reservation-csrf-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Reservation CSRF Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Reservation CSRF Wine", style=style)
		inventory = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.INSTOCK)
		location = Location.objects.get(rack=rack, row=1, column=1)
		location.inventory = inventory
		location.save(update_fields=["inventory"])
		client = Client(enforce_csrf_checks=True)
		client.force_login(owner)
		page = client.get("/cellar/product/list/")
		self.assertEqual(page.status_code, 200)
		csrf_token = client.cookies["csrftoken"].value
		headers = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest", "HTTP_X_CSRFTOKEN": csrf_token}
		response = client.post(f"/cellar/request/product/{product.pk}/",
			data=f'{{"payload": {{"user": {owner.pk}, "volume": 1}}}}',
			content_type="application/json", **headers)
		self.assertEqual(response.status_code, 200)
		inventory.refresh_from_db()
		self.assertEqual(inventory.status, Inventory.RESERVED)
		self.assertEqual(inventory.request_id, response.json()["request_id"])
		self.assertNotIn("cart", client.session)

	def test_pick_list_has_no_requester_and_shows_bottle_location(self):
		self.assertNotIn("requested_by", {field.name for field in Request._meta.get_fields()})
		owner = User.objects.create_user(username="pick-list-location-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		target_rack = Rack.objects.create(cellar=cellar, name="Pick Target Rack")
		style = Style.objects.create(name="Pick List Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Pick List Wine", style=style)
		pick_list = Request.objects.create(cellar=cellar)
		bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.RESERVED, request=pick_list)
		location = Location.objects.get(rack=target_rack, row=1, column=1)
		other_list = Request.objects.create(cellar=cellar)
		other_bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.RESERVED, request=other_list)
		location.inventory = other_bottle
		location.inventory2 = bottle
		location.save(update_fields=["inventory", "inventory2"])
		RequestInventory.objects.create(request=pick_list, location=location, inventory=bottle)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		details = self.client.get(f"/cellar/request/{pick_list.pk}/")
		self.assertEqual(details.status_code, 200)
		self.assertContains(details, "Pick List Wine")
		self.assertContains(details, target_rack.name)
		self.assertContains(details, f'href="/cellar/request/pick/{pick_list.pk}/?rack={target_rack.pk}"', count=2)
		self.assertContains(details, "Position 2")
		self.assertEqual(self.client.session["rack"], rack.pk)
		rack_page = self.client.get(f"/cellar/request/pick/{pick_list.pk}/?rack={target_rack.pk}")
		self.assertEqual(rack_page.status_code, 200)
		self.assertEqual(self.client.session["rack"], target_rack.pk)
		self.assertContains(rack_page, 'class="cell-pair inventory-cell"')
		self.assertContains(rack_page, 'class="rack-slot active grouped-slot pick-highlight"')
		self.assertContains(rack_page, 'data-pick-slots="2"')
		self.assertEqual(rack_page.context["request_pk"], pick_list.pk)
		self.assertNotContains(rack_page, 'id="RequestSelect"')
		self.assertEqual(self.client.get(f"/cellar/request/pick/{pick_list.pk}/?rack={rack.pk}").status_code, 404)
		self.assertEqual(self.client.get(f"/cellar/request/pick/{pick_list.pk}/?rack=invalid").status_code, 404)

	def test_pick_list_is_available_to_another_cellar_user(self):
		owner = User.objects.create_user(username="pick-list-owner")
		other_user = User.objects.create_user(username="pick-list-picker")
		create_default_cellar_and_rack(owner)
		ensure_cellar_roles(other_user)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		CellarUser.objects.create(cellar=cellar, user=other_user, role=Group.objects.get(name="Cellar_Admin"))
		style = Style.objects.create(name="Shared Pick Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Shared Pick Wine", style=style)
		pick_list = Request.objects.create(cellar=cellar)
		bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.RESERVED, request=pick_list)
		location = Location.objects.get(rack=rack, row=1, column=1)
		location.inventory = bottle
		location.save(update_fields=["inventory"])
		RequestInventory.objects.create(request=pick_list, location=location, inventory=bottle)
		self.client.force_login(other_user)
		session = self.client.session
		session["cellar"] = cellar.pk
		session["rack"] = rack.pk
		session.save()
		self.assertContains(self.client.get("/cellar/request/list/"), f'href="/cellar/request/{pick_list.pk}/"')
		self.assertContains(self.client.get(f"/cellar/request/{pick_list.pk}/"), "Shared Pick Wine")
		response = self.client.post(f"/cellar/pick/{location.pk}/",
			data=f'{{"payload": {{"slot": 1, "request": {pick_list.pk}}}}}',
			content_type="application/json", HTTP_X_REQUESTED_WITH="XMLHttpRequest")
		self.assertEqual(response.status_code, 200)
		bottle.refresh_from_db()
		self.assertEqual(bottle.status, Inventory.SUPPLIED)

	def test_pick_list_shows_all_bottle_locations(self):
		owner = User.objects.create_user(username="long-pick-list-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Long Pick List Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Long Pick List Wine", style=style)
		pick_list = Request.objects.create(cellar=cellar)
		for column in range(1, 8):
			bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.RESERVED, request=pick_list)
			location, _ = Location.objects.get_or_create(rack=rack, row=1, column=column)
			location.inventory = bottle
			location.save(update_fields=["inventory"])
			RequestInventory.objects.create(request=pick_list, location=location, inventory=bottle)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		response = self.client.get(f"/cellar/request/{pick_list.pk}/?2-page=2")
		self.assertEqual(response.status_code, 200)
		self.assertEqual(len(response.context["inventory2"].rows), 7)
		self.assertFalse(hasattr(response.context["inventory2"], "page"))
		self.assertContains(response, f'href="/cellar/request/pick/{pick_list.pk}/?rack={rack.pk}"', count=8)

	def test_rack_views_group_identical_bottles_and_preserve_distinct_slots(self):
		owner = User.objects.create_user(username="grouped-rack-bottles-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Grouped Bottle Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Grouped Bottle Wine", style=style)
		pick_list = Request.objects.create(cellar=cellar)
		first_bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.RESERVED, request=pick_list)
		second_bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.RESERVED, request=pick_list)
		location = Location.objects.get(rack=rack, row=1, column=1)
		Location.objects.create(rack=rack, row=1, column=2, capacity=2)
		location.inventory = first_bottle
		location.inventory2 = second_bottle
		location.save(update_fields=["inventory", "inventory2"])
		RequestInventory.objects.create(request=pick_list, location=location, inventory=first_bottle)
		RequestInventory.objects.create(request=pick_list, location=location, inventory=second_bottle)
		self.client.force_login(owner)
		self.client.get("/cellar/r")

		inventory_page = self.client.get("/cellar/inventory/list/")
		self.assertContains(inventory_page, "border-spacing: 2px")
		self.assertContains(inventory_page, "width: 24px")
		inventory_cell = next(cell for cell in inventory_page.context["cells"] if cell.pk == location.pk)
		self.assertEqual(inventory_cell.inventory.product_id, inventory_cell.inventory2.product_id)
		self.assertTrue(inventory_cell.grouped_display)
		self.assertContains(inventory_page, 'class="rack-slot active grouped-slot" title="2 bottle(s) of Grouped Bottle Wine-2020"')
		self.assertContains(inventory_page, ">2</span>")

		pick_page = self.client.get(f"/cellar/request/pick/{pick_list.pk}/")
		self.assertEqual(pick_page.context["pick_light_colors"], [color["hex"] for color in PICK_LIGHT_COLORS])
		self.assertContains(pick_page, 'data-pick-row="1"')
		self.assertContains(pick_page, 'data-pick-column="1"')
		self.assertContains(pick_page, 'data-pick-cell-row="1" data-pick-cell-column="1"')
		self.assertNotContains(pick_page, 'id="wled-status"')
		self.assertContains(pick_page, '<div class="cell unused"></div>')
		self.assertContains(pick_page, 'class="rack-slot active grouped-slot pick-highlight"')
		self.assertContains(pick_page, 'data-pick-slots="1,2"')
		self.assertContains(pick_page, "ChooseGroupedPick")
		self.assertContains(pick_page, "Pick position ${slot}")

		location.inventory2 = None
		location.save(update_fields=["inventory2"])
		one_bottle_inventory_page = self.client.get("/cellar/inventory/list/")
		self.assertContains(one_bottle_inventory_page, 'class="rack-slot active grouped-slot" title="1 bottle(s) of Grouped Bottle Wine-2020"')
		self.assertContains(one_bottle_inventory_page, ">1</span>")
		one_bottle_page = self.client.get(f"/cellar/request/pick/{pick_list.pk}/")
		self.assertContains(one_bottle_page, 'class="rack-slot active grouped-slot pick-highlight"')
		self.assertContains(one_bottle_page, 'data-pick-slots="1"')
		self.assertContains(one_bottle_page, ">1</button>")

		other_product = Product.objects.create(cellar=cellar, name="Different Rack Wine", style=style)
		other_bottle = Inventory.objects.create(cellar=cellar, product=other_product, status=Inventory.RESERVED, request=pick_list)
		location.inventory2 = other_bottle
		location.save(update_fields=["inventory2"])
		RequestInventory.objects.create(request=pick_list, location=location, inventory=other_bottle)
		distinct_inventory_page = self.client.get("/cellar/inventory/list/")
		self.assertContains(distinct_inventory_page, 'class="rack-slot active"', count=2)
		self.assertNotContains(distinct_inventory_page, 'class="rack-slot active grouped-slot"')
		distinct_page = self.client.get(f"/cellar/request/pick/{pick_list.pk}/")
		self.assertContains(distinct_page, 'class="rack-slot active pick-highlight"', count=2)
		self.assertNotContains(distinct_page, 'class="rack-slot active grouped-slot pick-highlight"')

	def test_add_reservation_uses_active_pick_list_and_closes_when_complete(self):
		owner = User.objects.create_user(username="reservation-flow-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Reservation Style", cellar=cellar)
		product = Product.objects.create(
			cellar=cellar,
			name="Reservation Wine",
			style=style,
		)
		inventory = Inventory.objects.create(
			cellar=cellar,
			product=product,
			status=Inventory.INSTOCK,
		)
		second_inventory = Inventory.objects.create(
			cellar=cellar,
			product=product,
			status=Inventory.INSTOCK,
		)
		location = Location.objects.get(rack=rack, row=1, column=1)
		location.inventory = inventory
		location.inventory2 = second_inventory
		location.save()
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		product_page = self.client.get("/cellar/product/list/")
		self.assertEqual(product_page.status_code, 200)
		self.assertNotContains(product_page, 'id="cartmodal"')
		self.assertContains(product_page, "Bottles to add to pick list")
		self.assertContains(product_page, ">Add</button>")
		self.assertContains(product_page, "data-bs-dismiss=\"modal\">Close</button>")
		self.assertContains(product_page, "const url = `cellar/request/product/${product}/`;")

		add_response = self.client.post(
			f"/cellar/request/product/{product.pk}/",
			data='{"payload": {"volume": 1}}',
			content_type="application/json",
			HTTP_X_REQUESTED_WITH="XMLHttpRequest",
		)
		self.assertEqual(add_response.status_code, 200)
		request_record = Request.objects.get(cellar=cellar)
		self.assertTrue(request_record.active)
		self.assertEqual(add_response.json()["request_id"], request_record.pk)
		add_to_existing_response = self.client.post(
			f"/cellar/request/product/{product.pk}/",
			data='{"payload": {"volume": 1}}',
			content_type="application/json",
			HTTP_X_REQUESTED_WITH="XMLHttpRequest",
		)
		self.assertEqual(add_to_existing_response.json()["request_id"], request_record.pk)
		self.assertEqual(Request.objects.filter(cellar=cellar).count(), 1)
		self.assertNotIn("cart", self.client.session)

		inventory.refresh_from_db()
		second_inventory.refresh_from_db()
		self.assertEqual(inventory.status, Inventory.RESERVED)
		self.assertEqual(second_inventory.status, Inventory.RESERVED)
		self.assertTrue(RequestInventory.objects.filter(
			request=request_record,
			inventory=inventory,
			location=location,
		).exists())
		self.assertTrue(RequestInventory.objects.filter(
			request=request_record,
			inventory=second_inventory,
			location=location,
		).exists())

		requests_response = self.client.get("/cellar/request/list/")
		self.assertEqual(requests_response.status_code, 200)
		self.assertContains(requests_response, "Details")
		self.assertContains(requests_response, f'href="/cellar/request/{request_record.pk}/"')
		detail_response = self.client.get(f"/cellar/request/{request_record.pk}/")
		self.assertEqual(detail_response.status_code, 200)
		self.assertContains(detail_response, "Reservation Wine")
		self.assertContains(detail_response, rack.name)
		self.assertContains(detail_response, "Show in rack view")
		inventory_rows = list(detail_response.context["inventory2"].rows)
		self.assertEqual(len(inventory_rows), 2)
		self.assertEqual(inventory_rows[0].record.location.row, location.row)
		self.assertEqual(inventory_rows[0].record.location.column, location.column)
		rack_response = self.client.get(f"/cellar/request/pick/{request_record.pk}/?rack={rack.pk}")
		self.assertEqual(rack_response.status_code, 200)
		self.assertContains(rack_response, "Reservation Wine")
		self.assertContains(rack_response, 'id="rack-presentation-toggle"')
		self.assertContains(rack_response, 'body.rack-presentation-mode .rack-navigation')
		self.assertContains(rack_response, 'event.key === "Escape"')
		self.assertContains(rack_response, '(availableWidth - (columns + 1) * horizontalSpacing) / columns')
		self.assertContains(rack_response, 'Math.floor(Math.min(\n            48,')
		self.assertContains(rack_response, '(availableHeight - (rows + 1) * verticalSpacing) / rows')
		self.assertContains(rack_response, 'class="rack-coordinate disabled border-0"')
		presentation_response = self.client.get(f"/cellar/request/pick/{request_record.pk}/?rack={rack.pk}&presentation=1")
		self.assertEqual(presentation_response.status_code, 200)
		self.assertContains(presentation_response, 'get("presentation") === "1"')
		self.assertContains(presentation_response, 'setRackPresentationMode(true)')
		self.assertContains(rack_response, 'class="rack-slot active grouped-slot pick-highlight"')
		self.assertContains(rack_response, 'data-pick-slots="1,2"')
		allocation_response = self.client.post(
			f"/cellar/rackproduct/{location.pk}/",
			data=f'{{"payload": {{"product_pk": {product.pk}, "slot": 2, "action": "unrack"}}}}',
			content_type="application/json",
			HTTP_X_REQUESTED_WITH="XMLHttpRequest",
		)
		self.assertEqual(allocation_response.json()["status"], "OCCUPIED")
		location.refresh_from_db()
		second_inventory.refresh_from_db()
		self.assertEqual(location.inventory2_id, second_inventory.pk)
		self.assertEqual(second_inventory.status, Inventory.RESERVED)

		pick_response = self.client.post(
			f"/cellar/pick/{location.pk}/",
			data=f'{{"payload": {{"slot": 2, "request": {request_record.pk}}}}}',
			content_type="application/json",
			HTTP_X_REQUESTED_WITH="XMLHttpRequest",
		)
		self.assertEqual(pick_response.status_code, 200)
		location.refresh_from_db()
		inventory.refresh_from_db()
		second_inventory.refresh_from_db()
		self.assertEqual(location.inventory_id, inventory.pk)
		self.assertIsNone(location.inventory2_id)
		self.assertEqual(inventory.status, Inventory.RESERVED)
		self.assertEqual(second_inventory.status, Inventory.SUPPLIED)
		summary = self.client.get("/cellar/request/list/")
		row = list(summary.context["table"].rows)[0].record
		self.assertEqual((row.reserved, row.supplied), (1, 1))
		pick_response = self.client.post(
			f"/cellar/pick/{location.pk}/",
			data=f'{{"payload": {{"slot": 1, "request": {request_record.pk}}}}}',
			content_type="application/json", HTTP_X_REQUESTED_WITH="XMLHttpRequest",
		)
		self.assertEqual(pick_response.status_code, 200)
		self.assertEqual(len(self.client.get("/cellar/request/list/").context["table"].rows), 0)
		self.assertEqual(len(self.client.get("/cellar/request/list/all/").context["table"].rows), 1)
		request_record.refresh_from_db()
		self.assertFalse(request_record.active)

	def test_declining_last_bottle_closes_list_and_next_add_creates_new_list(self):
		owner = User.objects.create_user(username="closed-pick-list-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Closed Pick List Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Closed Pick List Wine", style=style)
		inventory = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.INSTOCK)
		location = Location.objects.get(rack=rack, row=1, column=1)
		location.inventory = inventory
		location.save(update_fields=["inventory"])
		self.client.force_login(owner)
		self.client.get("/cellar/r")

		first_add = self.client.post(
			f"/cellar/request/product/{product.pk}/",
			data='{"payload": {"volume": 1}}',
			content_type="application/json",
			HTTP_X_REQUESTED_WITH="XMLHttpRequest",
		)
		first_pick_list = Request.objects.get(pk=first_add.json()["request_id"])
		self.client.get(f"/cellar/request/return/{inventory.pk}/")
		first_pick_list.refresh_from_db()
		self.assertFalse(first_pick_list.active)

		second_add = self.client.post(
			f"/cellar/request/product/{product.pk}/",
			data='{"payload": {"volume": 1}}',
			content_type="application/json",
			HTTP_X_REQUESTED_WITH="XMLHttpRequest",
		)
		second_pick_list = Request.objects.get(pk=second_add.json()["request_id"])
		self.assertNotEqual(second_pick_list.pk, first_pick_list.pk)
		self.assertTrue(second_pick_list.active)

	def test_supplied_bottle_can_return_to_original_cell_or_unracked_stock(self):
		owner = User.objects.create_user(username="return-destination-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Return Destination Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Return Destination Wine", style=style)
		self.client.force_login(owner)
		self.client.get("/cellar/r")

		original_location = Location.objects.get(rack=rack, row=1, column=1)
		pick_list = Request.objects.create(cellar=cellar)
		supplied_bottle = Inventory.objects.create(
			cellar=cellar,
			product=product,
			status=Inventory.SUPPLIED,
			request=pick_list,
		)
		RequestInventory.objects.create(
			request=pick_list,
			location=original_location,
			inventory=supplied_bottle,
		)
		return_page = self.client.get(f"/cellar/request/return/{supplied_bottle.pk}/")
		self.assertContains(return_page, "Return to original cell")
		response = self.client.post(
			f"/cellar/request/return/{supplied_bottle.pk}/",
			{"destination": "original"},
		)
		self.assertEqual(response.status_code, 302)
		supplied_bottle.refresh_from_db()
		self.assertEqual(supplied_bottle.status, Inventory.INSTOCK)
		self.assertIsNone(supplied_bottle.request)
		returned_bottle = supplied_bottle
		original_location.refresh_from_db()
		self.assertEqual(original_location.inventory_id, returned_bottle.pk)
		self.assertTrue(returned_bottle.location_inv.exists())
		self.assertEqual(self.client.post(
			f"/cellar/request/return/{supplied_bottle.pk}/",
			{"destination": "original"},
		).status_code, 400)

		second_slot_list = Request.objects.create(cellar=cellar)
		second_slot_bottle = Inventory.objects.create(
			cellar=cellar, product=product, status=Inventory.SUPPLIED, request=second_slot_list,
		)
		RequestInventory.objects.create(
			request=second_slot_list, location=original_location, inventory=second_slot_bottle,
		)
		response = self.client.post(
			f"/cellar/request/return/{second_slot_bottle.pk}/", {"destination": "original"},
		)
		self.assertEqual(response.status_code, 302)
		original_location.refresh_from_db()
		self.assertEqual(original_location.inventory_id, returned_bottle.pk)
		self.assertEqual(original_location.inventory2.status, Inventory.INSTOCK)

		unracked_location = Location.objects.create(rack=rack, row=1, column=2)
		second_pick_list = Request.objects.create(cellar=cellar)
		second_supplied_bottle = Inventory.objects.create(
			cellar=cellar,
			product=product,
			status=Inventory.SUPPLIED,
			request=second_pick_list,
		)
		RequestInventory.objects.create(
			request=second_pick_list,
			location=unracked_location,
			inventory=second_supplied_bottle,
		)
		response = self.client.post(
			f"/cellar/request/return/{second_supplied_bottle.pk}/",
			{"destination": "unracked"},
		)
		self.assertEqual(response.status_code, 302)
		second_supplied_bottle.refresh_from_db()
		self.assertEqual(second_supplied_bottle.status, Inventory.UNRACKED)
		self.assertIsNone(second_supplied_bottle.request)
		self.assertFalse(second_supplied_bottle.location_inv.exists())

	def test_return_to_original_cell_rejects_a_cell_occupied_after_confirmation(self):
		owner = User.objects.create_user(username="return-cell-conflict-user")
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Return Conflict Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Return Conflict Wine", style=style)
		pick_list = Request.objects.create(cellar=cellar)
		location = Location.objects.get(rack=rack, row=1, column=1)
		location.capacity = 1
		location.save(update_fields=["capacity"])
		supplied_bottle = Inventory.objects.create(
			cellar=cellar,
			product=product,
			status=Inventory.SUPPLIED,
			request=pick_list,
		)
		RequestInventory.objects.create(request=pick_list, location=location, inventory=supplied_bottle)
		self.client.force_login(owner)
		self.client.get("/cellar/r")
		self.client.get(f"/cellar/request/return/{supplied_bottle.pk}/")
		occupying_bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.INSTOCK)
		location.inventory = occupying_bottle
		location.save(update_fields=["inventory"])

		response = self.client.post(
			f"/cellar/request/return/{supplied_bottle.pk}/",
			{"destination": "original"},
		)
		self.assertEqual(response.status_code, 302)
		supplied_bottle.refresh_from_db()
		location.refresh_from_db()
		self.assertEqual(supplied_bottle.status, Inventory.UNRACKED)
		self.assertIsNone(supplied_bottle.request)
		self.assertEqual(location.inventory_id, occupying_bottle.pk)

	def test_existing_rack_still_gets_default_user_role(self):
		owner = User.objects.create_user(username="existing-rack-owner")
		cellar_admin_group = Group.objects.create(name="Cellar_Admin")
		cellar = Cellar.objects.create(
			name="Existing Cellar",
			owner=owner,
			cellar_group=cellar_admin_group,
		)
		Rack.objects.create(cellar=cellar, name="Existing Rack")

		create_default_cellar_and_rack(owner)

		self.assertTrue(
			UserRole.objects.filter(
				user=owner,
				role__namespace="cellar",
				active=True,
			).exists()
		)

	def test_trusted_ingress_login_creates_full_access_user_and_rejects_spoofing(self):
		owner = User.objects.create_superuser(username="ingress-owner", password="test-password")
		create_default_cellar_and_rack(owner)
		header_data = {
			"HTTP_X_REMOTE_USER_ID": "ha-user-123",
			"HTTP_X_REMOTE_USER_NAME": "guest-user",
			"HTTP_X_REMOTE_USER_DISPLAY_NAME": "Guest User",
			"HTTP_X_FORWARDED_PREFIX": "/api/hassio_ingress/test-token",
		}

		response = self.client.get("/", REMOTE_ADDR="172.30.32.2", **header_data)
		self.assertEqual(response.status_code, 302)
		ingress_user = User.objects.get(username="ha_ha-user-123")
		self.assertFalse(ingress_user.has_usable_password())
		self.assertTrue(UserRole.objects.filter(
			user=ingress_user,
			role__name="Full Access",
			role__namespace="cellar",
			active=True,
		).exists())
		self.assertTrue(CellarUser.objects.filter(
			user=ingress_user,
			cellar=Cellar.objects.get(owner=owner),
			active=True,
		).exists())
		self.assertTrue(response.wsgi_request.META["SCRIPT_NAME"].startswith("/api/hassio_ingress/"))

		self.client.logout()
		spoofed = self.client.get("/", REMOTE_ADDR="127.0.0.1", **header_data)
		self.assertRedirects(spoofed, "/accounts/login/", fetch_redirect_response=False)

	def test_read_only_can_reserve_from_products_and_exact_inventory_slot(self):
		owner = User.objects.create_superuser(
			username="read-only-reserve-user",
			email="read-only-reserve@example.com",
			password="test-password",
		)
		create_default_cellar_and_rack(owner)
		cellar = Cellar.objects.get(owner=owner)
		rack = Rack.objects.get(cellar=cellar)
		style = Style.objects.create(name="Read Only Reserve Style", cellar=cellar)
		product = Product.objects.create(cellar=cellar, name="Read Only Reserve Wine", style=style)
		first_bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.INSTOCK)
		second_bottle = Inventory.objects.create(cellar=cellar, product=product, status=Inventory.INSTOCK)
		location = Location.objects.get(rack=rack, row=1, column=1)
		location.inventory = first_bottle
		location.inventory2 = second_bottle
		location.save(update_fields=["inventory", "inventory2"])
		self.client.force_login(owner)
		read_only_role = Role.objects.get(name="Read Only", namespace="cellar")
		self.client.get(f"/help/role/{read_only_role.pk}/")

		product_page = self.client.get("/cellar/product/list/")
		self.assertEqual(product_page.status_code, 200)
		self.assertContains(product_page, 'class="product-reserve-form mt-3"', count=1)
		self.assertNotContains(product_page, ">Purchase</a>")
		self.assertNotContains(product_page, "Unrack bottles")
		self.assertNotContains(product_page, "Copy product")
		self.assertNotContains(product_page, "Archive Product")

		inventory_page = self.client.get("/cellar/inventory/list/")
		self.assertEqual(inventory_page.status_code, 200)
		self.assertContains(inventory_page, "const canPick = false;")
		self.assertNotContains(inventory_page, 'id="activePickListToggle"')

		reserve_response = self.client.post(
			f"/cellar/inventory/reserve/{location.pk}/",
			data='{"payload": {"slot": 2}}',
			content_type="application/json",
			HTTP_X_REQUESTED_WITH="XMLHttpRequest",
		)
		self.assertEqual(reserve_response.status_code, 403)
		first_bottle.refresh_from_db()
		second_bottle.refresh_from_db()
		self.assertEqual(first_bottle.status, Inventory.INSTOCK)
		self.assertEqual(second_bottle.status, Inventory.INSTOCK)

		product_reserve = self.client.post(
			f"/cellar/request/product/{product.pk}/",
			data='{"payload": {"volume": 1}}',
			content_type="application/json",
			HTTP_X_REQUESTED_WITH="XMLHttpRequest",
		)
		self.assertEqual(product_reserve.status_code, 200)
		pick_list = Request.objects.get(pk=product_reserve.json()["request_id"])
		self.assertTrue(pick_list.active)
		self.assertTrue(RequestInventory.objects.filter(request=pick_list, inventory=first_bottle).exists())
		first_bottle.refresh_from_db()
		self.assertEqual(first_bottle.status, Inventory.RESERVED)
		read_only_inventory = self.client.get("/cellar/inventory/list/")
		self.assertNotContains(read_only_inventory, 'id="activePickListToggle"')

		full_role = Role.objects.get(name="Full Access", namespace="cellar")
		self.client.get(f"/help/role/{full_role.pk}/")
		full_inventory = self.client.get("/cellar/inventory/list/")
		self.assertContains(full_inventory, 'id="activePickListToggle"')
		self.assertContains(full_inventory, '>Pick list</label>')
		self.assertNotContains(full_inventory, f'Pick list {pick_list.pk}')
		self.assertContains(full_inventory, f"cellar/request/pick/{pick_list.pk}/")
		self.assertContains(full_inventory, f"cellar/request/pick/{pick_list.pk}/?presentation=1")
		self.assertContains(full_inventory, 'reserveButton.textContent = "Add to pick list"')
		pick_response = self.client.post(
			f"/cellar/pick/{location.pk}/",
			data='{"payload": {"slot": 2}}',
			content_type="application/json",
			HTTP_X_REQUESTED_WITH="XMLHttpRequest",
		)
		self.assertEqual(pick_response.status_code, 200)
		location.refresh_from_db()
		second_bottle.refresh_from_db()
		self.assertIsNone(location.inventory2_id)
		self.assertEqual(second_bottle.status, Inventory.SUPPLIED)

	def test_bootstrap_preserves_active_read_only_choice(self):
		owner = User.objects.create_user(username="preserve-read-only")
		create_default_cellar_and_rack(owner)
		UserRole.objects.filter(user=owner, role__namespace="cellar").update(active=False)
		UserRole.objects.filter(
			user=owner,
			role__name="Read Only",
			role__namespace="cellar",
		).update(active=True)

		create_default_cellar_and_rack(owner)

		self.assertTrue(
			UserRole.objects.get(user=owner, role__name="Read Only").active
		)
		self.assertFalse(
			UserRole.objects.get(user=owner, role__name="Full Access").active
		)

	def test_read_only_role_hides_edits_and_rejects_writes(self):
		owner = User.objects.create_superuser(
			username="read-only-user",
			email="read-only@example.com",
			password="test-password",
		)
		create_default_cellar_and_rack(owner)
		read_only_role = Role.objects.get(name="Read Only", namespace="cellar")
		full_role = Role.objects.get(name="Full Access", namespace="cellar")
		self.client.force_login(owner)
		switch_response = self.client.get(f"/help/role/{read_only_role.pk}/")
		self.assertEqual(switch_response.status_code, 302)

		response = self.client.get("/cellar/product/list/")
		self.assertEqual(response.status_code, 200)
		self.assertContains(response, "const url = `cellar/request/product/${product}/`;")
		self.assertContains(response, "Access: Read Only")
		self.assertNotContains(response, 'data-bs-target="#productActionsModal"')
		self.assertContains(response, f'href="/help/role/{full_role.pk}/"')
		self.assertNotContains(response, 'href="/cellar/product/add/"')
		self.assertEqual(self.client.get("/cellar/rack/add/").status_code, 403)
		self.assertEqual(self.client.get("/cellar/request/return/1/").status_code, 403)
		read_only_home = self.client.get("/cellar/r")
		self.assertContains(read_only_home, 'href="/cellar/product/list/"')
		for hidden_url in (
			'href="/cellar/cellar/list/"',
			'href="/cellar/rack/list/"',
			'href="/cellar/purchase/list/"',
			'href="/cellar/style/list/"',
			'href="/cellar/csr/list/"',
			'href="/admin/"',
		):
			self.assertNotContains(read_only_home, hidden_url)
		cellar_list_response = self.client.get("/cellar/cellar/list/")
		self.assertEqual(cellar_list_response.status_code, 200)
		self.assertContains(cellar_list_response, "Access: Read Only")
		self.assertEqual(self.client.post("/cellar/configuration/1/").status_code, 403)
		inventory_page = self.client.get("/cellar/inventory/list/")
		self.assertContains(inventory_page, "const canPick = false;")
		self.assertNotContains(inventory_page, 'id="activePickListToggle"')

		switch_response = self.client.get(f"/help/role/{full_role.pk}/")
		full_inventory_page = self.client.get("/cellar/inventory/list/")
		self.assertContains(full_inventory_page, 'reserveButton.textContent = "Add to pick list"')
		self.assertContains(full_inventory_page, "const canPick = true;")
		self.assertContains(full_inventory_page, 'pickButton.textContent = "Pick"')
		self.assertEqual(switch_response.status_code, 302)
		self.assertTrue(
			UserRole.objects.get(user=owner, role=full_role).active
		)
		self.assertEqual(
			self.client.post(
				"/cellar/configuration/1/",
				HTTP_X_REQUESTED_WITH="XMLHttpRequest",
			).status_code,
			200,
		)
		rack_list_response = self.client.get("/cellar/rack/list/")
		self.assertContains(rack_list_response, "Configure")
