import contextlib
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from snaparchive.app import main, run_account
from snaparchive.archive import Archive
from snaparchive.extract import ExtractionError, extract, extract_spotlight, spotlight_link
from snaparchive.http import HTTPClient
from test_snaparchive import props, snap, html, Response

SID = 'target_clip_1234567890'
OTHER = 'other_clip_1234567890'


def metadata(owner='tester', sid=SID):
    return {'snapId':sid,'videoMetadata':{'creator':{'$case':'personCreator','personCreator':{'username':owner}},
            'contentUrl':'https://cf-st.sc-cdn.net/d/target','uploadDateMs':'1700000000000'}}


def clip_page():
    return {'restricted':False,'spotlightFeed':{'spotlightStories':[
        {'story':{'storyId':{'value':OTHER},'snapList':[snap(OTHER)]},'metadata':metadata('unrelated',OTHER)},
        {'story':{'storyId':{'value':SID},'snapList':[snap(SID)]},'metadata':metadata()},
    ]}}


class SpotlightTests(unittest.TestCase):
    def test_exact_clip_only_and_same_profile_key(self):
        direct=extract_spotlight(clip_page(),'tester',SID)
        p=props();p['spotlightHighlights']=[{'snapList':[snap(SID)]}]
        profile=extract(p,'tester')
        self.assertEqual(len(direct.items),1)
        self.assertEqual(direct.items[0].key,profile.items[1].key)
        self.assertEqual(direct.coverage,'individual_public_spotlight')

    def test_wrong_or_missing_creator_rejected(self):
        for owner in ['unrelated','']:
            p=clip_page();p['spotlightFeed']['spotlightStories'][1]['metadata']=metadata(owner)
            with self.assertRaises(ExtractionError):extract_spotlight(p,'tester',SID)

    def test_missing_clip_does_not_select_recommendation(self):
        p=clip_page();p['spotlightFeed']['spotlightStories'].pop()
        with self.assertRaises(ExtractionError):extract_spotlight(p,'tester',SID)

    def test_changed_feed_schema_fails_explicitly(self):
        for feed in ['invalid',{'spotlightStories':'invalid'}]:
            with self.assertRaises(ExtractionError):extract_spotlight({'spotlightFeed':feed},'tester',SID)

    def test_restricted_and_placeholder_rejected(self):
        for key,value in [('restricted',True),('pageMetadata',{'description':'This is a temporary placeholder for the story player page.'})]:
            p=clip_page();p[key]=value
            with self.assertRaises(ExtractionError):extract_spotlight(p,'tester',SID)

    def test_verified_metadata_restores_empty_snap(self):
        p=clip_page();p['spotlightFeed']['spotlightStories'][1]['story']['snapList']=[]
        item=extract_spotlight(p,'tester',SID).items[0]
        self.assertEqual(item.identity,'snap:'+SID)
        self.assertEqual(item.timestamp,1700000000)

    def test_profile_metadata_fallback_needs_id_owner_and_url(self):
        p=props();p['spotlightHighlights']=[{'storyId':{'value':SID},'snapList':[]}]
        p['spotlightStoryMetadata']=[metadata()]
        result=extract(p,'tester')
        self.assertEqual(result.counts['Spotlight'],1)
        self.assertEqual(result.counts['spotlight_metadata_recovered'],1)
        for owner in ['unrelated','']:
            p['spotlightStoryMetadata']=[metadata(owner)]
            self.assertEqual(extract(p,'tester').counts['Spotlight'],0)
        m=metadata();m.pop('snapId');p['spotlightStoryMetadata']=[m]
        self.assertEqual(extract(p,'tester').counts['Spotlight'],0)

    def test_blank_unidentified_slots_stay_unavailable(self):
        p=props();p['spotlightHighlights']=[{'storyId':None,'snapList':[]}]
        p['spotlightStoryMetadata']=[{'videoMetadata':{'contentUrl':''}}]
        r=extract(p,'tester')
        self.assertEqual(r.counts['unavailable_spotlight_entries'],1)

    def test_link_validation_and_normalization(self):
        expected=('https://www.snapchat.com/spotlight/'+SID,SID)
        self.assertEqual(spotlight_link('https://snapchat.com/@tester/spotlight/'+SID+'?share=1','tester'),expected)
        for url in ['https://evil.example/spotlight/'+SID,'http://www.snapchat.com/spotlight/'+SID,
                    'https://www.snapchat.com/@unrelated/spotlight/'+SID,'https://token@www.snapchat.com/spotlight/'+SID,
                    'https://www.snapchat.com/spotlight/short','https://www.snapchat.com/@tester']:
            with self.assertRaises(ExtractionError):spotlight_link(url,'tester')

    def test_read_only_probe_does_not_create_archive(self):
        with tempfile.TemporaryDirectory() as folder:
            cfg=Path(folder)/'config.json';cfg.write_text(json.dumps({'archive_dir':'data'}))
            with patch('snaparchive.app.HTTPClient.text',return_value=html(clip_page())),contextlib.redirect_stdout(io.StringIO()):
                result=main(['--config',str(cfg),'import-spotlight','tester','https://www.snapchat.com/spotlight/'+SID,'--probe'])
            self.assertEqual(result,0)
            self.assertFalse((Path(folder)/'data').exists())

    def test_import_then_profile_check_skips_and_preserves_profile_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            archive=Archive(folder);root=Path(folder);(root/'profiles').mkdir()
            marker=root/'profiles'/'tester.json';marker.write_text('existing profile snapshot')
            client=HTTPClient(delay=(0,0),retries=1)
            direct=extract_spotlight(clip_page(),'tester',SID)
            with contextlib.redirect_stdout(io.StringIO()),patch('snaparchive.http.urlopen',side_effect=lambda *a,**k:Response()):
                first=run_account(archive,client,'tester',['Spotlight'],snapshot_result=direct)
                self.assertEqual(marker.read_text(),'existing profile snapshot')
                p=props();p['story']=None;p['spotlightHighlights']=[{'snapList':[snap(SID)]}]
                client.text=lambda _:html(p)
                second=run_account(archive,client,'tester',['Spotlight'])
            self.assertEqual(first['downloaded'],1)
            self.assertEqual(second['skipped'],1)
            self.assertEqual(archive.status()['media'][0]['count'],1)
            self.assertTrue(archive.valid(direct.items[0].key,True))
            archive.close()


if __name__=='__main__':unittest.main()
