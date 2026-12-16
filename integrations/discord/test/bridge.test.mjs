import test from 'node:test';
import assert from 'node:assert/strict';
import {createApi,handleSnapchat,deliverEvents,deliverQualityDigests,snapchatCommand,routeChannels} from '../snaparchive-bridge.js';

function interaction(operation='add') {
  const replies=[];
  return {user:{id:'789'},options:{getSubcommand:()=>operation,getString:()=> 'tester'},
    reply:async p=>replies.push(p),deferReply:async p=>replies.push(p),editReply:async p=>replies.push(p),followUp:async p=>replies.push(p),replies};
}
const scope={kind:'guild',guildId:'123',channelId:'456'};
function event(id=1, changes={}) {
  return {id,scope:'guild:123',channel_id:'456',body:{username:'tester',downloaded:1,failed:0,upgraded:0,status:'partial',bulk:false,batch:1,batches:1,
    media:[{key:'a'.repeat(64),filename:'story.mp4',bytes:4,category:'Stories'}],...changes}};
}

test('command schema preserves a separate Snapchat namespace',()=>{
  assert.equal(snapchatCommand.name,'snapchat');
  assert.deepEqual(snapchatCommand.options.map(o=>o.name),['add','remove','check','list','status']);
});
test('disabled bridge creates no API connection',()=>assert.equal(createApi({}),null));
test('a digest revoked after listing is not sent by a current bridge',async()=>{
  const calls=[],sent=[];
  const digest={id:8,scope:'guild:123',channel_id:'456',body:{total_upgraded:1}};
  const api=async path=>{
    calls.push(path);
    if(path==='/v1/quality-digests') return {digests:[digest],digest_refresh:true};
    if(path==='/v1/quality-digests?only=8') return {digests:[]};
    throw new Error('Unexpected request');
  };
  const client={channels:{fetch:async id=>({id,guildId:'123',isTextBased:()=>true,send:async m=>sent.push(m)})}};
  await deliverQualityDigests({client,api});
  assert.deepEqual(calls,['/v1/quality-digests','/v1/quality-digests?only=8']);
  assert.deepEqual(sent,[]);
});
test('obsolete upgrade attachment batches are acknowledged quietly while quality notice survives',async()=>{
  const calls=[],sent=[];
  const obsolete=event(1,{downloaded:0,media:[],obsolete_upgrade_batch:true});
  const quality=event(2,{downloaded:0,media:[],upgraded:25,kind:'quality'});
  const api=async(path,o)=>{calls.push([path,o]);if(path==='/v1/events')return {events:[obsolete,quality]};return {};};
  const client={channels:{fetch:async id=>({id,guildId:'123',isTextBased:()=>true,send:async p=>sent.push(p)})}};
  await deliverEvents({client,api,env:{DISCORD_QUALITY_UPGRADES_CHANNEL_ID:'999'}});
  assert.equal(sent.length,0);
  assert.deepEqual(calls.filter(([p])=>p==='/v1/ack').map(([,o])=>o.body.id),[1,2]);
  assert.deepEqual(calls.filter(([p])=>p==='/v1/quality-queue').map(([,o])=>o.body.channel_id),['456','999']);
  assert.equal(calls.some(([p])=>p.startsWith('/v1/media/')),false);
});
test('malformed origins and weak secrets fail without exposing secret',()=>{
  for(const origin of ['file:///etc/passwd','http://user:secret@example.com','http://example.com/path','http://example.com/?token=secret']) {
    assert.throws(()=>createApi({SNAPARCHIVE_API_URL:origin,SNAPARCHIVE_API_TOKEN:'x'.repeat(32)}));
  }
  assert.throws(()=>createApi({SNAPARCHIVE_API_URL:'http://snaparchive-api:8765',SNAPARCHIVE_API_TOKEN:'short'}));
});
test('unauthorized command cannot reach API',async()=>{
  const i=interaction();let called=false;
  await handleSnapchat({interaction:i,config:{},canManageWatches:()=>false,scope,api:async()=>{called=true;}});
  assert.equal(called,false);assert.match(i.replies[0].content,/require Manage Server/);
});
test('command defers before a network call and passes guild/channel/user scope',async()=>{
  const i=interaction();let request;
  await handleSnapchat({interaction:i,config:{},canManageWatches:()=>true,scope,api:async(path,options)=>{
    assert.equal(i.replies.length,1);request={path,...options};return {username:'tester'};
  }});
  assert.equal(request.path,'/v1/watch');assert.equal(request.body.scope,'guild:123');
  assert.equal(request.body.channel_id,'456');assert.equal(request.body.created_by,'789');
});
test('DM subscriptions use the DM channel scope',async()=>{
  const i=interaction();let body;
  await handleSnapchat({interaction:i,config:{},canManageWatches:()=>true,scope:{kind:'dm',channelId:'444'},api:async(_,o)=>{body=o.body;return {username:'tester'};}});
  assert.equal(body.scope,'dm:444');
});
test('list and status requests are scoped',async()=>{
  for(const operation of ['list','status']){
    const i=interaction(operation);let path;
    await handleSnapchat({interaction:i,config:{},canManageWatches:()=>true,scope,api:async p=>{path=p;return {watches:[],accounts:[],watcher_running:true,pending_notifications:0};}});
    assert.match(path,/scope=guild%3A123/);
  }
});
test('status distinguishes a live worker from refused discovery and shows the retry floor',async()=>{
  const i=interaction('status');
  await handleSnapchat({interaction:i,config:{},canManageWatches:()=>true,scope,api:async()=>({
    watcher_running:true,pending_notifications:2,accounts:[],worker_health:{state:'access_paused',healthy:true},
    discovery_access:{paused:true,http_status:403,retry_at:1797462000,last_successful_discovery:'2026-12-16T18:00:00+00:00'},
  })});
  const reply=i.replies.at(-1).content;
  assert.match(reply,/worker: running\. Pending alerts: 2/);
  assert.match(reply,/discovery paused \(HTTP 403\)\. Next attempt no earlier than <t:1797462000:R>/);
  assert.match(reply,/Last successful Snapchat discovery: <t:\d+:R>/);
});
test('status does not show an expired pause from stale worker progress',async()=>{
  const i=interaction('status');
  await handleSnapchat({interaction:i,config:{},canManageWatches:()=>true,scope,api:async()=>({
    watcher_running:true,pending_notifications:0,accounts:[],worker_health:{state:'access_paused',next_due:100},
    discovery_access:{paused:false,last_successful_discovery:null},
  })});
  assert.doesNotMatch(i.replies.at(-1).content,/paused/);
  assert.match(i.replies.at(-1).content,/none recorded/);
});
test('status shows per-account held stories and the configured timer',async()=>{
  for (const [seconds,label] of [[1800,'30 minutes'],[3600,'1 hour'],[10800,'3 hours']]) {
    const i=interaction('status');
    await handleSnapchat({interaction:i,config:{},canManageWatches:()=>true,scope,api:async()=>({watcher_running:true,pending_notifications:0,
      story_buffer_seconds:seconds,buffered_story_items:3,accounts:[{username:'tester',archived:10,buffered_stories:3}]})});
    const content=i.replies.at(-1).content;
    assert.match(content,/3 Story items buffered/);
    assert.ok(content.includes(`10 attachments or ${label} after the first download`));
  }
});
test('configured accounts explain continued background archiving after removal',async()=>{
  const i=interaction('remove');
  await handleSnapchat({interaction:i,config:{},canManageWatches:()=>true,scope,api:async()=>({username:'tester',removed:true,still_configured:true})});
  assert.match(i.replies.at(-1).content,/config.json/);
});
test('API failures are sanitized and authorization uses a header',async()=>{
  let options;
  const api=createApi({SNAPARCHIVE_API_URL:'http://snaparchive-api:8765',SNAPARCHIVE_API_TOKEN:'s'.repeat(32)},async(_,o)=>{options=o;throw new Error('url token secret');});
  await assert.rejects(()=>api('/v1/events'),/unreachable/);
  assert.equal(options.headers.Authorization,'Bearer '+'s'.repeat(32));assert.equal(options.redirect,'error');
});
test('delivery attaches media, suppresses mentions, then acknowledges',async()=>{
  const calls=[];let sent;
  const api=async(path,opts)=>{calls.push(path);if(path==='/v1/events')return {events:[event()]};if(opts?.binary)return Buffer.from('test');return {};};
  const client={channels:{fetch:async()=>({id:'456',guildId:'123',isTextBased:()=>true,send:async p=>{sent=p;calls.push('send');}})}};
  await deliverEvents({client,api,env:{}});
  assert.equal(sent.files[0].attachment.toString(),'test');assert.deepEqual(sent.allowedMentions,{parse:[]});
  assert.equal(sent.nonce,'snap-1');assert.equal(sent.enforceNonce,true);
  assert.match(sent.content, /<https:\/\/www\.snapchat\.com\/@tester>/);
  assert.equal(sent.flags, undefined);assert.equal(sent.embeds, undefined);
  assert.ok(calls.indexOf('send')<calls.indexOf('/v1/ack'));
});
test('different-server channel override is rejected without sending',async()=>{
  let sent=false,nacked=false;
  const api=async(path)=>{if(path==='/v1/events')return {events:[event()]};if(path==='/v1/nack')nacked=true;return {};};
  const client={channels:{fetch:async()=>({id:'999',guildId:'222',isTextBased:()=>true,send:async()=>{sent=true;}})}};
  await deliverEvents({client,api,env:{SNAPARCHIVE_CHANNEL_ID:'999'}});
  assert.equal(sent,false);assert.equal(nacked,true);
});
test('failed channel keeps event pending and other events continue',async()=>{
  const acknowledgements=[],failed=[];
  const api=async(path,o)=>{if(path==='/v1/events')return {events:[event(1),{...event(2),channel_id:'999'}]};
    if(path==='/v1/ack')acknowledgements.push(o.body.id);if(path==='/v1/nack')failed.push(o.body.id);if(o?.binary)return Buffer.from('test');return {};};
  const client={channels:{fetch:async id=>{if(id==='456')throw new Error('missing');return {id,guildId:'123',isTextBased:()=>true,send:async()=>{}};}}};
  await deliverEvents({client,api,env:{}});
  assert.deepEqual(acknowledgements,[2]);assert.deepEqual(failed,[1]);
});
test('oversized media is retained locally and summary is delivered',async()=>{
  let sent,mediaRequested=false;
  const e=event();e.body.media[0].bytes=21*1024*1024;
  const api=async(path,o)=>{if(path==='/v1/events')return {events:[e]};if(o?.binary)mediaRequested=true;return {};};
  const client={channels:{fetch:async()=>({id:'456',guildId:'123',isTextBased:()=>true,send:async p=>{sent=p;}})}};
  await deliverEvents({client,api,env:{}});
  assert.equal(mediaRequested,false);assert.equal(sent.files.length,0);assert.match(sent.content,/retained in the archive/);
});
test('temporary attachment error does not acknowledge a lost attachment',async()=>{
  let ack=false,nack=false;
  const api=async(path,o)=>{if(path==='/v1/events')return {events:[event()]};if(o?.binary)throw new Error('temporary');if(path==='/v1/ack')ack=true;if(path==='/v1/nack')nack=true;return {};};
  const client={channels:{fetch:async()=>({id:'456',guildId:'123',isTextBased:()=>true,send:async()=>{throw new Error('must not send');}})}};
  await deliverEvents({client,api,env:{}});
  assert.equal(ack,false);assert.equal(nack,true);
});
test('API accepts 20 MiB files and rejects larger declared responses before reading',async()=>{
  const data=Buffer.alloc(20*1024*1024);
  const env={SNAPARCHIVE_API_URL:'http://snaparchive-api:8765',SNAPARCHIVE_API_TOKEN:'s'.repeat(32)};
  const api=createApi(env,async()=>({ok:true,headers:{get:()=>String(data.length)},arrayBuffer:async()=>data}));
  assert.equal((await api('/v1/media/1/key',{binary:true})).length,data.length);
  let read=false;
  const oversized=createApi(env,async()=>({ok:true,headers:{get:()=>String(data.length+1)},arrayBuffer:async()=>{read=true;return data;}}));
  await assert.rejects(()=>oversized('/v1/media/1/key',{binary:true}),/20 MiB/);
  assert.equal(read,false);
});
test('20 plus 4 MiB attachments fit one message without omission',async()=>{
  const e=event(9,{media:[{key:'a',bytes:20*1024*1024,filename:'large.mp4',category:'Stories'},{key:'b',bytes:4*1024*1024,filename:'small.mp4',category:'Stories'}]});
  let sent;
  const api=async(path,o)=>{if(path==='/v1/events')return {events:[e]};if(o?.binary)return Buffer.alloc(e.body.media.find(m=>path.endsWith('/'+m.key)).bytes);return {};};
  const client={channels:{fetch:async()=>({guildId:'123',isTextBased:()=>true,send:async p=>{sent=p;}})}};
  await deliverEvents({client,api,env:{}});
  assert.equal(sent.files.length,2);
  assert.equal(sent.files.reduce((sum,f)=>sum+f.attachment.length,0),24*1024*1024);
  assert.doesNotMatch(sent.content,/exceed/);
});
test('stale attachment sizes cannot push a message over the 24 MiB budget',async()=>{
  const e=event(9,{media:[{key:'a',bytes:1024,filename:'a.jpg',category:'Stories'},{key:'b',bytes:1024,filename:'b.jpg',category:'Stories'}]});
  let sent;
  const api=async(path,o)=>{if(path==='/v1/events')return {events:[e]};if(o?.binary)return Buffer.alloc(13*1024*1024);return {};};
  const client={channels:{fetch:async()=>({guildId:'123',isTextBased:()=>true,send:async p=>{sent=p;}})}};
  await deliverEvents({client,api,env:{}});
  assert.equal(sent.files.length,1);
  assert.match(sent.content,/1 attachment.*24 MiB/);
});
test('dedicated Snapchat Stories and existing quality channel settings are used',async()=>{
  for(const kind of ['story','quality']) {
    const e=kind==='story' ? event() : event(2,{media:[],downloaded:0,upgraded:3});
    let channelId;
    const api=async(path,o)=>{if(path==='/v1/events')return {events:[e]};if(o?.binary)return Buffer.from('test');return {};};
    const client={channels:{fetch:async id=>{channelId=id;return {id,guildId:'123',isTextBased:()=>true,send:async()=>{}};}}};
    await deliverEvents({client,api,env:{SNAPARCHIVE_STORIES_CHANNEL_ID:'777',DISCORD_QUALITY_UPGRADES_CHANNEL_ID:'888'}});
    assert.equal(channelId,kind==='story' ? '777':'888');
  }
});
test('DM alert routing remains in its DM even when server channels are configured',async()=>{
  const e={...event(),scope:'dm:456'};let channelId;
  const api=async(path,o)=>{if(path==='/v1/events')return {events:[e]};if(o?.binary)return Buffer.from('test');return {};};
  const client={channels:{fetch:async id=>{channelId=id;return {id,isTextBased:()=>true,send:async()=>{}};}}};
  await deliverEvents({client,api,env:{SNAPARCHIVE_CHANNEL_ID:'777',DISCORD_NEW_STORIES_CHANNEL_ID:'888'}});
  assert.equal(channelId,'456');
});
test('long watch lists are paged rather than silently truncated',async()=>{
  const i=interaction('list');
  await handleSnapchat({interaction:i,config:{},canManageWatches:()=>true,scope,api:async()=>({watches:Array.from({length:50},(_,n)=>({username:'tester'+n+'x'.repeat(20),channel_id:'1'.repeat(20)}))})});
  const text=i.replies.slice(1).map(p=>p.content).join('\n');
  assert.match(text,/tester49/);
  assert.ok(i.replies.slice(1).every(p=>p.content.length<=1900));
});
test('creator channel is always included alongside the category mirror',()=>{
  const env={SNAPARCHIVE_STORIES_CHANNEL_ID:'777',DISCORD_NEW_STORIES_CHANNEL_ID:'111',DISCORD_NEW_VIDEOS_CHANNEL_ID:'888',DISCORD_QUALITY_UPGRADES_CHANNEL_ID:'999'};
  assert.deepEqual(routeChannels(event(),env),['456','777']);
  assert.deepEqual(routeChannels(event(2,{media:[{category:'Spotlight'}]}),env),['456']);
  assert.deepEqual(routeChannels(event(3,{media:[],downloaded:0,upgraded:1,kind:'quality'}),env),['456','999']);
  assert.deepEqual(routeChannels(event(4,{media:[],bulk:true,categories:['Stories','SavedStories','Spotlight']}),env),['456','777']);
});
test('identical creator and shared channel gets only one delivery',()=>{
  assert.deepEqual(routeChannels(event(),{SNAPARCHIVE_STORIES_CHANNEL_ID:'456'}),['456']);
});
test('failed mirror retries without reposting to the successful creator channel',async()=>{
  const e=event();e.delivered_channels=[];
  const sent=[];let mirrorFails=true,acked=false;
  const api=async(path,o)=>{
    if(path==='/v1/events')return {events:acked?[]:[e]};
    if(o?.binary)return Buffer.from('test');
    if(path==='/v1/delivered')e.delivered_channels.push(o.body.channel_id);
    if(path==='/v1/ack')acked=true;
    return {};
  };
  const client={channels:{fetch:async id=>({id,guildId:'123',isTextBased:()=>true,send:async()=>{
    if(id==='777' && mirrorFails)throw new Error('temporary shared failure');sent.push(id);
  }})}};
  const env={SNAPARCHIVE_STORIES_CHANNEL_ID:'777'};
  await deliverEvents({client,api,env});
  assert.deepEqual(sent,['456']);assert.equal(acked,false);
  mirrorFails=false;
  await deliverEvents({client,api,env});
  assert.deepEqual(sent,['456','777']);assert.equal(acked,true);
});
test('shared channel in another guild is ignored after creator delivery',async()=>{
  const sent=[];let acked=false;
  const api=async(path,o)=>{if(path==='/v1/events')return {events:[event()]};if(o?.binary)return Buffer.from('test');if(path==='/v1/ack')acked=true;return {};};
  const client={channels:{fetch:async id=>({id,guildId:id==='456'?'123':'222',isTextBased:()=>true,send:async()=>{sent.push(id);}})}};
  await deliverEvents({client,api,env:{SNAPARCHIVE_STORIES_CHANNEL_ID:'777'}});
  assert.deepEqual(sent,['456']);assert.equal(acked,true);
});
test('all delivered destinations can be acknowledged without retrieving media again',async()=>{
  const e=event();e.delivered_channels=['456','777'];let acked=false;
  const api=async(path,o)=>{if(path==='/v1/events')return {events:[e]};if(o?.binary)throw new Error('must not retrieve');if(path==='/v1/ack')acked=true;return {};};
  await deliverEvents({client:{channels:{fetch:async()=>{throw new Error('must not send');}}},api,env:{SNAPARCHIVE_STORIES_CHANNEL_ID:'777'}});
  assert.equal(acked,true);
});
test('quality upgrades queue both creator and shared daily digests without immediate sends',async()=>{
  const e=event(4,{media:[],downloaded:0,upgraded:25,kind:'quality'});
  const sent=[],queued=[];
  const api=async(path,o)=>{if(path==='/v1/events')return {events:[e]};if(path==='/v1/quality-queue')queued.push(o.body.channel_id);return {};};
  const client={channels:{fetch:async id=>({id,guildId:'123',isTextBased:()=>true,send:async()=>{sent.push(id);}})}};
  await deliverEvents({client,api,env:{DISCORD_QUALITY_UPGRADES_CHANNEL_ID:'999'}});
  assert.deepEqual(sent,[]);assert.deepEqual(queued,['456','999']);
});
test('creator upgrades are queued daily even without a shared quality channel',async()=>{
  const queued=[];
  const api=async(path,o)=>{if(path==='/v1/events')return {events:[event(4,{media:[],downloaded:0,upgraded:25,kind:'quality'})]};if(path==='/v1/quality-queue')queued.push(o.body.channel_id);return {};};
  const client={channels:{fetch:async id=>({id,guildId:'123',isTextBased:()=>true,send:async()=>{throw new Error('unexpected immediate send');}})}};
  await deliverEvents({client,api,env:{}});
  assert.deepEqual(queued,['456']);
});
test('DM quality notices queue and deliver only in the subscribed DM',async()=>{
  const e={...event(4,{media:[],downloaded:0,upgraded:25,kind:'quality'}),scope:'dm:456'};
  let queued,sent=0,ack=false;
  const api=async(path,o)=>{
    if(path==='/v1/events')return {events:[e]};
    if(path==='/v1/quality-queue')queued=o.body.channel_id;
    if(path==='/v1/quality-digests')return {digests:[{id:8,scope:'dm:456',channel_id:'456',body:{total_upgraded:25,accounts:[{username:'tester',upgraded:25}]}}]};
    if(path==='/v1/quality-ack')ack=true;
    return {};
  };
  const client={channels:{fetch:async id=>({id,isTextBased:()=>true,send:async()=>{sent++;}})}};
  await deliverEvents({client,api,env:{DISCORD_QUALITY_UPGRADES_CHANNEL_ID:'999'}});
  assert.equal(queued,'456');assert.equal(sent,0);
  await deliverQualityDigests({client,api});
  assert.equal(sent,1);assert.equal(ack,true);
});
test('no due quality digest produces no channel send',async()=>{
  let fetched=false;
  await deliverQualityDigests({client:{channels:{fetch:async()=>{fetched=true;}}},api:async()=>({digests:[]})});
  assert.equal(fetched,false);
});
test('new Saved Stories are queued only for the creator and produce no attachment sends',async()=>{
  const e=event(15,{media:[],categories:[],downloaded:0,saved_stories:25,kind:'savedstories'});
  const calls=[];
  const api=async(path,o)=>{calls.push([path,o]);if(path==='/v1/events')return {events:[e]};if(o?.binary)throw new Error('must not retrieve Saved Story attachments');return {};};
  const client={channels:{fetch:async id=>({id,guildId:'123',isTextBased:()=>true,send:async()=>{throw new Error('must stay quiet');}})}};
  await deliverEvents({client,api,env:{SNAPARCHIVE_STORIES_CHANNEL_ID:'777',DISCORD_QUALITY_UPGRADES_CHANNEL_ID:'999'}});
  assert.deepEqual(calls.filter(([path])=>path==='/v1/saved-queue').map(([,o])=>o.body.channel_id),['456']);
  assert.equal(calls.some(([path])=>path==='/v1/quality-queue'),false);
  assert.equal(calls.at(-1)[0],'/v1/ack');
});
test('mixed pending Story and Saved Story event sends only Story files and queues Saved count',async()=>{
  const e=event(15,{categories:['Stories'],downloaded:1,saved_stories:2});
  const calls=[],sent=[];
  const api=async(path,o)=>{calls.push([path,o]);if(path==='/v1/events')return {events:[e]};if(o?.binary)return Buffer.from('test');return {};};
  const client={channels:{fetch:async id=>({id,guildId:'123',isTextBased:()=>true,send:async payload=>sent.push([id,payload])})}};
  await deliverEvents({client,api,env:{SNAPARCHIVE_STORIES_CHANNEL_ID:'777',DISCORD_QUALITY_UPGRADES_CHANNEL_ID:'999'}});
  assert.deepEqual(sent.map(([id])=>id),['456','777']);
  assert.ok(sent.every(([,payload])=>payload.files.length===1));
  assert.match(sent[0][1].content,/1 new Story item/);
  assert.equal(calls.filter(([path])=>path==='/v1/saved-queue').length,1);
});
test('failed Saved Story queue is retried rather than acknowledged or posted immediately',async()=>{
  const e=event(15,{media:[],categories:[],downloaded:0,saved_stories:25,kind:'savedstories'});
  let ack=false,nack=false;
  const api=async(path)=>{if(path==='/v1/events')return {events:[e]};if(path==='/v1/saved-queue')throw new Error('temporary');if(path==='/v1/ack')ack=true;if(path==='/v1/nack')nack=true;return {};};
  const client={channels:{fetch:async id=>({id,guildId:'123',isTextBased:()=>true,send:async()=>{throw new Error('unexpected send');}})}};
  await deliverEvents({client,api,env:{}});
  assert.equal(ack,false);assert.equal(nack,true);
});
test('creator daily summary combines Saved Stories and upgrades without attachments',async()=>{
  let sent;
  const api=async path=>path==='/v1/quality-digests' ? {digests:[{id:8,scope:'guild:123',channel_id:'456',body:{total_saved_stories:12,total_upgraded:3,accounts:[{username:'tester',saved_stories:12,upgraded:3}]}}]} : {};
  const client={channels:{fetch:async()=>({guildId:'123',isTextBased:()=>true,send:async payload=>{sent=payload;}})}};
  await deliverQualityDigests({client,api});
  assert.match(sent.content,/12 new Saved Story items archived, 3 photos upgraded/);
  assert.match(sent.content,/@tester: 12 new Saved Story items archived; 3 upgraded/);
  assert.equal(sent.files,undefined);assert.deepEqual(sent.allowedMentions,{parse:[]});
});
test('Spotlight only is queued daily in the creator channel without immediate sends',async()=>{
  const e=event(15,{media:[],categories:[],downloaded:0,spotlight:1,kind:'savedstories'});
  const queued=[],ack=[];
  const api=async(path,o)=>{if(path==='/v1/events')return {events:[e]};if(path==='/v1/saved-queue')queued.push(o.body.channel_id);if(path==='/v1/ack')ack.push(o.body.id);return {};};
  const client={channels:{fetch:async id=>({id,guildId:'123',isTextBased:()=>true,send:async()=>{throw new Error('must stay quiet');}})}};
  await deliverEvents({client,api,env:{SNAPARCHIVE_STORIES_CHANNEL_ID:'777',DISCORD_QUALITY_UPGRADES_CHANNEL_ID:'999'}});
  assert.deepEqual(queued,['456']);assert.deepEqual(ack,[15]);
});
test('one quality digest combines accounts without attachments or mentions and acknowledges after send',async()=>{
  const calls=[];let sent;
  const api=async(path)=>{calls.push(path);if(path==='/v1/quality-digests')return {digests:[{id:7,scope:'guild:123',channel_id:'999',body:{total_upgraded:50,accounts:[{username:'tester',upgraded:25},{username:'other',upgraded:25}]}}]};return {};};
  const client={channels:{fetch:async()=>({guildId:'123',isTextBased:()=>true,send:async p=>{sent=p;calls.push('send');}})}};
  await deliverQualityDigests({client,api});
  assert.match(sent.content,/50 Saved Story photos/);assert.match(sent.content,/@tester: 25/);assert.match(sent.content,/@other: 25/);
  assert.deepEqual(sent.allowedMentions,{parse:[]});assert.equal(sent.files,undefined);
  assert.ok(calls.indexOf('send')<calls.indexOf('/v1/quality-ack'));
});
test('failed daily digest is retained and wrong-server channel cannot receive it',async()=>{
  let sent=false,nacked=false;
  const api=async path=>{if(path==='/v1/quality-digests')return {digests:[{id:7,scope:'guild:123',channel_id:'999',body:{total_upgraded:25,accounts:[]}}]};if(path==='/v1/quality-nack')nacked=true;return {};};
  const client={channels:{fetch:async()=>({guildId:'222',isTextBased:()=>true,send:async()=>{sent=true;}})}};
  await deliverQualityDigests({client,api});assert.equal(sent,false);assert.equal(nacked,true);
});
test('TikTok media channels are never inherited by Snapchat',()=>{
  const env={DISCORD_NEW_STORIES_CHANNEL_ID:'111',DISCORD_NEW_VIDEOS_CHANNEL_ID:'222',SNAPARCHIVE_CHANNEL_ID:'333'};
  assert.deepEqual(routeChannels(event(),env),['456']);
  for (const category of ['SavedStories','Spotlight']) {
    assert.deepEqual(routeChannels(event(2,{media:[{category}]}),env),['456']);
  }
});
test('Saved Stories and Spotlight never enter the dedicated Snapchat Stories channel',()=>{
  const env={SNAPARCHIVE_STORIES_CHANNEL_ID:'777'};
  for (const category of ['SavedStories','Spotlight']) {
    assert.deepEqual(routeChannels(event(2,{media:[{category}]}),env),['456']);
  }
});
test('accidentally selecting a TikTok media channel does not create a Snapchat mirror there',()=>{
  for (const stories of ['111','222']) {
    const env={SNAPARCHIVE_STORIES_CHANNEL_ID:stories,DISCORD_NEW_STORIES_CHANNEL_ID:'111',DISCORD_NEW_VIDEOS_CHANNEL_ID:'222'};
    assert.deepEqual(routeChannels(event(),env),['456']);
  }
});
test('mixed initial archive sends a Story-only summary to Snapchat New Stories',async()=>{
  const e=event(7,{media:[],bulk:true,downloaded:939,categories:['Stories','SavedStories','Spotlight'],category_counts:{Stories:26,SavedStories:912,Spotlight:1}});
  const sent=new Map();
  const api=async path=>path==='/v1/events' ? {events:[e]} : {};
  const client={channels:{fetch:async id=>({id,guildId:'123',isTextBased:()=>true,send:async payload=>{sent.set(id,payload);}})}};
  await deliverEvents({client,api,env:{SNAPARCHIVE_STORIES_CHANNEL_ID:'777'}});
  assert.match(sent.get('456').content,/939 saved/);
  assert.match(sent.get('777').content,/26 Story item/);
  assert.doesNotMatch(sent.get('777').content,/939|SavedStories|Spotlight/);
  for (const payload of sent.values()) assert.match(payload.content, /<https:\/\/www\.snapchat\.com\/@tester>/);
});
