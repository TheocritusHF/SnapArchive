import test from 'node:test';
import assert from 'node:assert/strict';
import {formatSnapchatAccount} from '../snaparchive-bridge.js';

test('Status shows which Story playback is unavailable without implying discovery failed',()=>{
  const text=formatSnapchatAccount({username:'tester',archived:10,discovery:{outcome:'succeeded'},
    history:{complete:false,unavailable_story_playback:{Stories:1,SavedStories:2}}});
  assert.match(text,/discovery succeeded/);
  assert.match(text,/current Story playback unavailable/);
  assert.match(text,/playback unavailable for 2 Saved Story collections/);
});

test('Snapchat status separates history limits, failures, pending work and buffered Stories',()=>{
  const message=formatSnapchatAccount({username:'tester',archived:100,
    discovery:{outcome:'succeeded'},history:{complete:false},downloads:{failed:0},
    work_queue:[{kind:'archive',count:8},{kind:'upgrade',count:2}],quality_cooldowns:3,buffered_stories:4});
  for (const expected of ['discovery succeeded','history coverage limited','0 download failures','10 work items waiting','3 quality candidates cooling down','4 Story items buffered']) assert.ok(message.includes(expected));
});

test('Status retains compatibility with the previous API',()=>{
  assert.match(formatSnapchatAccount({username:'tester',archived:100,last_run:{status:'partial'}}),/last check partial/);
});

test('A failed account run is not hidden by earlier successful discovery',()=>{
  const message=formatSnapchatAccount({username:'tester',archived:10,discovery:{outcome:'succeeded'},
    downloads:{outcome:'healthy',failed:0},last_run:{status:'failed'}});
  assert.match(message,/last account check failed/);
});

test('Failed discovery says downloads were not started',()=>{
  const message=formatSnapchatAccount({username:'tester',archived:10,discovery:{outcome:'failed'},
    downloads:{outcome:'not_started',failed:0}});
  assert.match(message,/downloads not started/);
  assert.doesNotMatch(message,/0 download failures/);
});
