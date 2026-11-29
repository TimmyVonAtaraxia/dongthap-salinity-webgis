import importlib
import unittest


class AlternativeSourcesTests(unittest.TestCase):
    def test_search_feed_parses_without_optional_xml_parser(self):
        mod=importlib.import_module('scripts.live.probe_alternatives')
        self.assertEqual(mod.search_leads(b'<rss><channel><item><title>Bulletin</title><link>https://example.org/report</link></item></channel></rss>'),
                         [{'title':'Bulletin','url':'https://example.org/report'}])
    def test_only_verified_daily_machine_readable_tieu_dai_sources_qualify(self):
        mod=importlib.import_module('scripts.live.probe_alternatives')
        self.assertFalse(mod.qualifies(dict(axis=True,machine=True,archive=True,daily=False)))
        self.assertFalse(mod.qualifies(dict(axis=False,machine=True,archive=True,daily=True)))
        self.assertTrue(mod.qualifies(dict(axis=True,machine=True,archive=False,daily=True)))
