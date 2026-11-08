import test from 'node:test';
import assert from 'node:assert/strict';
import {formatDailySummary,deliverQualityDigests} from '../snaparchive-bridge.js';
test('Large daily summaries stay in one bounded message without dropping aggregate counts',async()=>{
  const body={total_saved_stories:50000,total_spotlight:50000,total_upgraded:50000,
    accounts:Array.from({length:50},(_,n)=>({username:'creator_'+String(n).padStart(2,'0')+'_'.repeat(20),
      saved_stories:1000,spotlight:1000,upgraded:1000}))};
  const text=formatDailySummary(body);
  assert.ok(text.length<=1900);assert.match(text,/50000 new Saved Story/);assert.match(text,/Plus \d+ other/);
  const sent=[],acks=[];
  const api=async(path,options)=>path==='/v1/quality-digests' ? {digests:[{id:7,channel_id:'456',scope:'guild:123',body}]} : acks.push(path);
  const client={channels:{fetch:async()=>({id:'456',guildId:'123',isTextBased:()=>true,send:async p=>sent.push(p)})}};
  await deliverQualityDigests({client,api});
  assert.equal(sent.length,1);assert.ok(sent[0].content.length<=1900);assert.deepEqual(acks,['/v1/quality-ack']);
});
