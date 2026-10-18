import test from 'node:test';
import assert from 'node:assert/strict';
import {formatSnapchatAccount} from '../snaparchive-bridge.js';

test('Snapchat status separates history limits, failures, pending work and buffered Stories',()=>{
  const message=formatSnapchatAccount({username:'tester',archived:100,
    discovery:{outcome:'succeeded'},history:{complete:false},downloads:{failed:0},
    work_queue:[{kind:'archive',count:8},{kind:'upgrade',count:2}],quality_cooldowns:3,buffered_stories:4});
  for (const expected of ['discovery succeeded','history coverage limited','0 download failures','10 work items waiting','3 quality candidates cooling down','4 Story items buffered']) assert.ok(message.includes(expected));
});

test('Status retains compatibility with the previous API',()=>{
  assert.match(formatSnapchatAccount({username:'tester',archived:100,last_run:{status:'partial'}}),/last check partial/);
});
