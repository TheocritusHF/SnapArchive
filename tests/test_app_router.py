"""Synthetic public App Router regressions; no real pages, URLs or credentials."""
import contextlib
import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from snaparchive.app import run_account
from snaparchive.app_router import Flight, profile_props
from snaparchive.archive import Archive
from snaparchive.extract import ExtractionError, extract, page_props
from test_snaparchive import PNG, html, props

CLIP = 'spotlight-clip-1234567890'
LIVE = 'current-story-1234567890'


def element(p):
    return ['$', '$Lff', None, p]


def picture(name='photo', kind='image'):
    return {'kind': kind, 'id': 'ui-uuid-' + name, 'src': 'https://cf-st.sc-cdn.net/d/' + name + '.400.test?token=first', 'dwellMs': 7000}


def story(current=False):
    return {'tile': {'id': LIVE if current else 'album', 'contentType': 'live_story' if current else 'story',
                     'href': '/@tester/' + LIVE if current else '/@tester/highlight/album'},
            'playback': {'kind': 'story', 'title': 'Story', 'dateMs': 1700000000123,
                         'sequence': {'items': [picture('current' if current else 'saved')]}}}


def spotlight():
    return {'tile': {'contentType': 'spotlight', 'href': '/@tester/spotlight/' + CLIP},
            'playback': {'kind': 'spotlight', 'video': {'postingUsername': 'tester', 'rawSnapId': CLIP,
                'videoUrl': 'https://cf-st.sc-cdn.net/d/spot.27.test', 'uploadTimestampMs': '1700000000123'}}}


def models():
    return {'0': element({'username': 'tester', 'variant': 'public',
                         'publicProfile': {'username': 'tester', 'relatedAccounts': [{'username': 'other'}]},
                         'children': '$L1'}),
            '1': element({'content': {'all': {'itemCount': 3, 'panel': '$L2'},
                'stories': {'itemCount': 2, 'panel': '$L2'},
                'spotlight': {'itemCount': 1, 'panel': '$L3'},
                'related': {'itemCount': 1, 'panel': '$L4'},
                'tagged': {'itemCount': 1, 'panel': '$L4'}}}),
            '2': element({'tabId': 'stories', 'items': [story(True), story()]}),
            '3': element({'tabId': 'spotlight', 'items': [spotlight()]}),
            '4': element({'items': [{'tile': {'contentType': 'spotlight', 'href': '/@other/spotlight/unrelated'},
                'playback': {'kind': 'spotlight', 'video': {'postingUsername': 'other', 'videoUrl': 'https://evil.invalid/media'}}}]})}


def wire(values):
    return ''.join(k + ':' + json.dumps(v, ensure_ascii=False, separators=(',', ':')) + '\n' for k, v in values.items())


def flight_html(values=None, text=None, width=97):
    text = wire(models() if values is None else values) if text is None else text
    return '<html>' + ''.join('<script>self.__next_f.push(' + json.dumps([1, text[n:n+width]]) + ')</script>'
                            for n in range(0, len(text), width)) + '</html>'


def parsed(values=None):
    return extract(page_props(flight_html(models() if values is None else values)), 'tester')


class AppRouterTests(unittest.TestCase):
    def test_split_transport_and_three_surfaces(self):
        snap = parsed()
        self.assertEqual([i.category for i in snap.items], ['Stories', 'SavedStories', 'Spotlight'])
        self.assertEqual(snap.counts['Stories'], 1)
        self.assertFalse(snap.summary()['history']['complete'])
        self.assertNotIn('relatedAccounts', snap.profile)
        self.assertNotIn('evil.invalid', repr(snap.items))

    def test_legacy_next_data_is_still_supported(self):
        self.assertEqual(page_props(html(props())), props())

    def test_malformed_legacy_block_does_not_fall_back_to_other_data(self):
        with self.assertRaises(ExtractionError):
            page_props('<script id="__NEXT_DATA__">{bad}</script>' + flight_html())

    def test_challenge_does_not_become_empty_success(self):
        with self.assertRaises(ExtractionError):
            page_props('<html>Sign in or verify your browser</html>')

    def test_uuid_is_not_used_as_a_new_archive_identity(self):
        item = parsed().items[1]
        expected = 'cdn:' + hashlib.sha256(b'cf-st.sc-cdn.net/d/saved.400.test').hexdigest()
        self.assertEqual(item.identity, expected)
        self.assertEqual(item.key, hashlib.sha256(('tester:' + expected).encode()).hexdigest())
        self.assertIsNone(item.timestamp)
        self.assertEqual(parsed().items[2].timestamp, 1700000000)

    def test_signed_query_changes_keep_identity(self):
        a = models(); b = copy.deepcopy(a)
        b['2'][3]['items'][1]['playback']['sequence']['items'][0]['src'] = 'https://cf-st.sc-cdn.net/d/saved.400.test?token=second'
        self.assertEqual(parsed(a).items[1].key, parsed(b).items[1].key)

    def test_existing_completed_legacy_media_are_skipped(self):
        after = parsed()
        with tempfile.TemporaryDirectory() as folder:
            archive = Archive(folder)
            def download(client, item, root):
                target = root / 'media' / (item.key + '.png')
                target.parent.mkdir(exist_ok=True); target.write_bytes(PNG)
                return target, len(PNG), hashlib.sha256(PNG).hexdigest()
            try:
                for item in after.items:
                    item.timestamp = 1600000000
                    item.metadata['snap']['timestampInSec'] = {'value': '1600000000'}
                    item.metadata['original_caption'] = 'Keep previous metadata'
                    item.metadata.pop('page_format', None)
                with patch('snaparchive.app.download_item', download), contextlib.redirect_stdout(io.StringIO()):
                    first = run_account(archive, None, 'tester', ['Stories', 'SavedStories', 'Spotlight'], snapshot_result=after)
                before = {i.key: archive.row(i.key)['path'] for i in after.items}
                with patch('snaparchive.app.download_item') as attempted, contextlib.redirect_stdout(io.StringIO()):
                    second = run_account(archive, None, 'tester', ['Stories', 'SavedStories', 'Spotlight'], snapshot_result=parsed())
                attempted.assert_not_called()
                self.assertEqual((first['downloaded'], second['downloaded'], second['skipped']), (3, 0, 3))
                self.assertEqual(before, {i.key: archive.row(i.key)['path'] for i in after.items})
                for item in after.items[:2]:
                    saved = json.loads(archive.row(item.key)['metadata'])
                    self.assertEqual(saved['timestamp'], 1600000000)
                    self.assertEqual(saved['metadata']['original_caption'], 'Keep previous metadata')
                    self.assertEqual(saved['metadata']['snap']['timestampInSec']['value'], '1600000000')
            finally:
                archive.close()

    def test_lazy_and_property_references(self):
        values = models()
        values['2'][3]['items'][1]['playback']['sequence']['items'][0]['src'] = '$6:props:value'
        values['6'] = element({'value': 'https://cf-st.sc-cdn.net/d/shared.400.test'})
        values['3'][3]['items'] = ['$7:0']
        values['7'] = [spotlight()]
        self.assertEqual(parsed(values).items[1].url, 'https://cf-st.sc-cdn.net/d/shared.400.test')
        self.assertEqual(parsed(values).counts['Spotlight'], 1)

    def test_text_rows_use_utf8_lengths_not_lines(self):
        trap = '\u00e9\n0:{"username":"other"}\n'
        text = 'a:T' + format(len(trap.encode()), 'x') + ',' + trap + wire(models())
        self.assertEqual(len(extract(page_props(flight_html(text=text, width=5)), 'tester').items), 3)

    def test_incomplete_text_and_model_rows_fail(self):
        for text in ['a:T100,short', '0:{"broken":', '0:{bad}\n', '0:{}\n0:{}\n']:
            with self.subTest(text=text), self.assertRaises(ExtractionError):
                Flight([text])

    def test_cycles_missing_references_and_bad_paths_fail(self):
        for value in ['$a', '$2:999', '$2:props:missing']:
            changed = models()
            changed['2'][3]['items'][0]['playback']['sequence']['items'][0]['src'] = value
            if value == '$a': changed['a'] = '$b'; changed['b'] = '$a'
            with self.subTest(value=value), self.assertRaises(ExtractionError):
                parsed(changed)

    def test_size_record_and_depth_limits(self):
        with patch('snaparchive.app_router.MAX_BYTES', 20), self.assertRaises(ExtractionError):
            Flight([wire(models())])
        with patch('snaparchive.app_router.MAX_RECORDS', 2), self.assertRaises(ExtractionError):
            Flight([wire(models())])
        with patch('snaparchive.app_router.MAX_DEPTH', 1), self.assertRaises(ExtractionError):
            parsed()

    def test_script_payload_is_json_not_javascript(self):
        for script in ['self.__next_f.push([1, alert("no")])', 'self.__next_f.push([3,"binary"])']:
            with self.subTest(script=script), self.assertRaises(ExtractionError):
                page_props('<script>' + script + '</script>')

    def test_missing_and_ambiguous_owner_or_panels_fail(self):
        variants = []
        a = models(); a.pop('0'); variants.append(a)
        a = models(); a['a'] = copy.deepcopy(a['0']); variants.append(a)
        a = models(); a['0'][3]['children'] = []; variants.append(a)
        a = models(); a['0'][3]['children'] = ['$L1', '$Lb']; a['b'] = copy.deepcopy(a['1']); variants.append(a)
        for changed in variants:
            with self.subTest(changed=changed), self.assertRaises(ExtractionError): parsed(changed)

    def test_mismatched_or_restricted_profile_fails(self):
        variants = []
        a = models(); a['0'][3]['publicProfile']['username'] = 'other'; variants.append(a)
        a = models(); a['0'][3]['variant'] = 'private'; variants.append(a)
        a = models(); a['0'][3]['publicProfile']['ageGated'] = True; variants.append(a)
        for changed in variants:
            with self.assertRaises(ExtractionError): parsed(changed)
        with self.assertRaises(ExtractionError): extract(page_props(flight_html()), 'someone')

    def test_wrong_creator_story_and_spotlight_rejected(self):
        for which in ['story', 'spotlight', 'posting', 'id']:
            a = models()
            if which == 'story': a['2'][3]['items'][0]['tile']['href'] = '/@other/' + LIVE
            if which == 'spotlight': a['3'][3]['items'][0]['tile']['href'] = '/@other/spotlight/' + CLIP
            if which == 'posting': a['3'][3]['items'][0]['playback']['video']['postingUsername'] = 'other'
            if which == 'id': a['3'][3]['items'][0]['playback']['video']['rawSnapId'] = 'different'
            with self.subTest(which=which), self.assertRaises(ExtractionError): parsed(a)

    def test_unsafe_urls_and_unknown_media_kind_fail(self):
        for url in ['https://evil.invalid/media', 'http://cf-st.sc-cdn.net/media', 'https://user:pass@cf-st.sc-cdn.net/media']:
            a = models(); a['2'][3]['items'][0]['playback']['sequence']['items'][0]['src'] = url
            with self.subTest(url=url), self.assertRaises(ExtractionError): parsed(a)
        a = models(); a['2'][3]['items'][0]['playback']['sequence']['items'][0]['kind'] = 'unknown'
        with self.assertRaises(ExtractionError): parsed(a)

    def test_listed_unavailable_spotlight_is_reported_without_download(self):
        a = models(); a['3'][3]['items'][0].pop('playback')
        result = parsed(a)
        self.assertEqual((result.counts['Spotlight'], result.counts['unavailable_spotlight_entries']), (0, 1))
        a['3'][3]['items'][0]['tile']['href'] = '/spotlight/' + CLIP
        with self.assertRaises(ExtractionError): parsed(a)

    def test_unreadable_current_story_playback_keeps_verified_saved_story_and_spotlight(self):
        for value in (None, '$undefined', '$L5', False, ['unsupported']):
            changed = models()
            changed['5'] = None
            changed['2'][3]['items'][0]['playback'] = value
            with self.subTest(value=value):
                result = parsed(changed)
                self.assertEqual([i.category for i in result.items], ['SavedStories', 'Spotlight'])
                summary = result.summary()
                self.assertFalse(summary['history']['complete'])
                self.assertEqual(summary['history']['unavailable_story_playback'], {'Stories': 1})
                self.assertTrue(any('no readable public playback' in w for w in summary['warnings']))

    def test_missing_saved_playback_is_counted_but_only_for_requested_categories(self):
        changed = models()
        changed['2'][3]['items'][1].pop('playback')
        result = parsed(changed)
        self.assertEqual([i.category for i in result.items], ['Stories', 'Spotlight'])
        self.assertEqual(result.counts['saved_collections'], 1)
        self.assertEqual(result.counts['SavedStories'], 0)
        self.assertEqual(result.summary()['history']['unavailable_story_playback'], {'SavedStories': 1})
        stories = extract(page_props(flight_html(changed)), 'tester', ('Stories',))
        self.assertNotIn('unavailable_story_playback', stories.summary()['history'])

    def test_unreadable_playback_cannot_hide_wrong_owner_or_duplicate_story(self):
        for wrong_owner in (True, False):
            changed = models()
            rows = changed['2'][3]['items']
            rows[0]['playback'] = None
            if wrong_owner:
                rows[0]['tile']['href'] = '/@other/' + LIVE
            else:
                rows[1] = story(True)
            with self.subTest(wrong_owner=wrong_owner), self.assertRaises(ExtractionError):
                parsed(changed)

    def test_null_or_blank_spotlight_media_stays_unavailable(self):
        for src in ['', None, '$undefined']:
            a = models(); a['3'][3]['items'][0]['playback']['video']['videoUrl'] = src
            self.assertEqual(parsed(a).counts['unavailable_spotlight_entries'], 1)

    def test_empty_profile_and_partial_panel_coverage(self):
        a = models()
        for key in ['stories', 'spotlight']:
            a['1'][3]['content'][key]['itemCount'] = 0
        a['2'][3]['items'] = []; a['3'][3]['items'] = []
        self.assertEqual(parsed(a).items, [])
        a = models(); a['1'][3]['content']['stories']['itemCount'] = 5
        self.assertIn('only part', ' '.join(parsed(a).warnings))
        a['2'][3]['items'] = []
        with self.assertRaises(ExtractionError): parsed(a)

    def test_blank_title_is_supported(self):
        a = models(); a['2'][3]['items'][0]['playback']['title'] = ''
        self.assertEqual(parsed(a).counts['Stories'], 1)

    def test_unavailable_spotlight_does_not_allow_external_link(self):
        a = models(); a['3'][3]['items'][0].pop('playback')
        a['3'][3]['items'][0]['tile']['href'] = 'https://evil.invalid/@tester/spotlight/' + CLIP
        with self.assertRaises(ExtractionError): parsed(a)


if __name__ == '__main__': unittest.main()
