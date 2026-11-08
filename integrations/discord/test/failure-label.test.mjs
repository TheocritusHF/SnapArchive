import test from 'node:test';
import assert from 'node:assert/strict';
import {formatEventHeader} from '../snaparchive-bridge.js';
test('Discovery failure label describes the stage without implying zero errors',()=>{
  const text=formatEventHeader({username:'tester',status:'failed',downloaded:0,failed:0,
    discovery:{outcome:'failed',error_type:'ExtractionError'},downloads:{outcome:'not_started'}});
  assert.match(text,/profile discovery failed \(ExtractionError\)/);
  assert.match(text,/downloads were not started/);
  assert.doesNotMatch(text,/0 saved|0 download failures/);
});
test('Legacy failure events remain understandable and successful headers are unchanged',()=>{
  assert.match(formatEventHeader({username:'tester',status:'failed',downloaded:0,failed:0}),/account check failed/);
  assert.equal(formatEventHeader({username:'tester',status:'checked',downloaded:2,failed:0,upgraded:0},true),
    'Snapchat @tester: 2 new Story item(s) saved, 0 download failures.');
});
