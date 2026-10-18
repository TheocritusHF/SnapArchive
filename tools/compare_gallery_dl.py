"""Offline compatibility gate for the reviewed gallery-dl 1.32.17 wheel.

No production archive is opened. Network connects are blocked during extraction.
The wheel is a separate GPL-2.0 dependency, not bundled with SnapArchive.
"""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from snaparchive.extract import extract, extract_spotlight

WHEEL_SHA256='f88ddeb788506f33385e541dbbfba57376ed04bbf6f3f635249a9dd3a78930ed'


def snap(sid):
    return {'snapId':{'value':sid},'snapIndex':0,'snapMediaType':0,
            'timestampInSec':{'value':'1700000000'},'snapUrls':{'mediaUrl':'https://cf-st.sc-cdn.net/d/'+sid+'.jpg'}}


def profile():
    return {'userProfile':{'$case':'publicProfileInfo','publicProfileInfo':{'username':'tester',
            'profilePictureUrl':'https://cf-st.sc-cdn.net/d/avatar.jpg','lastUpdateTimestampMs':{'value':'1700000000000'}}},
            'story':{'snapList':[snap('current-story')]},
            'curatedHighlights':[{'highlightId':{'value':'album'},'snapList':[snap('saved-story')]}],
            'spotlightHighlights':[{'storyId':{'value':'spotlight-post'},'snapList':[snap('spotlight-post')]}]}


def feed_row(sid,owner):
    return {'story':{'storyId':{'value':sid},'snapList':[snap(sid)]},
            'metadata':{'videoMetadata':{'creator':{'$case':'personCreator','personCreator':{'username':owner}}}}}


def compare(wheel):
    wheel=Path(wheel)
    if hashlib.sha256(wheel.read_bytes()).hexdigest()!=WHEEL_SHA256:
        raise ValueError('Expected the exact reviewed gallery-dl 1.32.17 wheel')
    sys.path.insert(0,str(wheel.resolve()))
    from gallery_dl.extractor.snapchat import SnapchatUserExtractor, SnapchatSpotlightExtractor
    from gallery_dl.extractor.common import Message
    wanted='wanted-spotlight-1234567890'
    good=profile()
    wrong=profile();wrong['userProfile']['publicProfileInfo']['username']='different'
    malformed=profile();malformed['curatedHighlights']={'unexpected':'object'}
    rows=[('profile_current_saved_spotlight',good,False),('profile_wrong_owner',wrong,False),
          ('malformed_collection',malformed,False),
          ('direct_spotlight_recommendation_first',{'spotlightFeed':{'spotlightStories':[feed_row('recommended-1234567890','different'),feed_row(wanted,'tester')]}},True)]
    result=[]
    for label,data,direct in rows:
        native={'items':[]}
        try:
            found=extract_spotlight(copy.deepcopy(data),'tester',wanted) if direct else extract(copy.deepcopy(data),'tester')
            native['items']=[{'id':m.identity,'owner':m.username,'category':m.category} for m in found.items]
        except Exception as error:
            native['error_type']=type(error).__name__
        backend={'items':[]}
        cls=SnapchatSpotlightExtractor if direct else SnapchatUserExtractor
        url='https://www.snapchat.com/spotlight/'+wanted if direct else 'https://www.snapchat.com/@tester'
        extractor=cls.from_url(url)
        extractor._request_next_data=lambda _:copy.deepcopy(data)
        try:
            with patch('socket.socket.connect',side_effect=AssertionError('Offline comparison forbids network')),patch('socket.create_connection',side_effect=AssertionError('Offline comparison forbids network')):
                for message in extractor.items():
                    if message[0]==Message.Url:
                        metadata=message[2]
                        if metadata.get('type')=='avatar':continue
                        backend['items'].append({'id':metadata.get('snapId',{}).get('value'),'owner':metadata.get('user')})
        except Exception as error:
            backend['error_type']=type(error).__name__
        result.append({'case':label,'native':native,'gallery_dl':backend})
    by_name={r['case']:r for r in result}
    current=by_name['profile_current_saved_spotlight']
    direct=by_name['direct_spotlight_recommendation_first']
    gates={'current_stories_in_profile':any(i['id']=='current-story' for i in current['gallery_dl']['items']),
           'rejects_mismatched_profile_owner':'error_type' in by_name['profile_wrong_owner']['gallery_dl'],
           'selects_exact_spotlight_and_owner':direct['gallery_dl']['items']==[{'id':wanted,'owner':'tester'}]}
    return {'backend':'gallery-dl','version':'1.32.17','wheel_sha256':WHEEL_SHA256,
            'scope':'synthetic fixtures only; no archive/database/notifications/live media',
            'gates':gates,'adoption_approved':all(gates.values()),'cases':result,
            'decision':'Keep native discovery as default; released backend fails required compatibility gates.' if not all(gates.values()) else 'Further identity, notification and bounded live validation required before adoption.'}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wheel',required=True)
    parser.add_argument('--output',required=True)
    args=parser.parse_args()
    result=compare(args.wheel)
    Path(args.output).write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({'gates':result['gates'],'adoption_approved':result['adoption_approved'],'output':args.output}))


if __name__=='__main__':main()
