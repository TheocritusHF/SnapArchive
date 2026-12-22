// SnapArchive shares the existing Discord client; it never owns another bot token.
const ATTACHMENT_LIMIT=20*1024*1024;
const MESSAGE_ATTACHMENT_BUDGET=24*1024*1024;
export const snapchatCommand = {
  name: 'snapchat', description: 'Manage public Snapchat archives and notifications.',
  options: [
    ...['add', 'remove', 'check'].map(name => ({type:1, name,
      description: {add:'Watch an account; alerts go to this channel.', remove:'Remove this server or DM subscription.', check:'Queue a check for a watched account.'}[name],
      options:[{type:3,name:'username',description:'Snapchat username or public profile URL.',required:true}]})),
    {type:1,name:'list',description:'List Snapchat watches for this server or DM.'},
    {type:1,name:'status',description:'Show archive counts, latest checks and pending alerts.'},
  ],
};

function settings(env=process.env) {
  const raw=String(env.SNAPARCHIVE_API_URL || '').trim();
  const token=String(env.SNAPARCHIVE_API_TOKEN || '');
  if (!raw && !token) return null;
  let url;
  try { url=new URL(raw); } catch { throw new Error('Set a valid private SNAPARCHIVE_API_URL.'); }
  if (!['http:','https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash || url.pathname!=='/') {
    throw new Error('SNAPARCHIVE_API_URL must be an HTTP(S) origin without credentials.');
  }
  if (!/^[A-Za-z0-9_-]{32,}$/.test(token)) throw new Error('Set SNAPARCHIVE_API_TOKEN to a random shared secret of at least 32 characters.');
  return {url:url.origin, token};
}

export function createApi(env=process.env, fetchImpl=fetch) {
  const cfg=settings(env);
  if (!cfg) return null;
  return async (path, {method='GET', body, binary=false}={}) => {
    let response;
    try {
      response=await fetchImpl(cfg.url+path, {method,
        headers:{Authorization:`Bearer ${cfg.token}`, ...(body ? {'Content-Type':'application/json'} : {})},
        body:body ? JSON.stringify(body) : undefined, redirect:'error', signal:AbortSignal.timeout(15000)});
    } catch {
      throw new Error('SnapArchive is unreachable. Check its container and private network.');
    }
    if (!response.ok) {
      if (response.status===401) throw new Error('SnapArchive rejected the shared API secret.');
      if (response.status===400) throw new Error('SnapArchive rejected this request. Check the username and add it to this server first.');
      throw new Error('SnapArchive is temporarily unavailable. Retry later.');
    }
    if (!binary) return response.json();
    const size=Number(response.headers.get('content-length'));
    if (!Number.isSafeInteger(size) || size<1 || size>ATTACHMENT_LIMIT) throw new Error('Attachment exceeds the 20 MiB limit.');
    const bytes=Buffer.from(await response.arrayBuffer());
    if (bytes.length!==size) throw new Error('Incomplete attachment response.');
    return bytes;
  };
}

export async function handleSnapchat({interaction,config,canManageWatches,scope,api=createApi()}) {
  if (!canManageWatches(interaction,config)) {
    await interaction.reply({content:'Snapchat controls require Manage Server, the configured watch-manager role, or the bot owner.',ephemeral:true,allowedMentions:{parse:[]}});
    return;
  }
  await interaction.deferReply({ephemeral:true});
  if (!api) { await interaction.editReply('SnapArchive integration is not configured yet.'); return; }
  const operation=interaction.options.getSubcommand();
  const context={scope:scope.kind==='guild' ? `guild:${scope.guildId}` : `dm:${scope.channelId}`,
    channel_id:String(scope.channelId), created_by:String(interaction.user.id)};
  const user=interaction.options.getString('username');
  const body={...context,username:user};
  let result,content;
  if (operation==='add') {
    result=await api('/v1/watch',{method:'POST',body});
    content=`Watching @${result.username}. This is the destination for creator alerts. Current Stories use the Story buffer; newly archived Saved Stories and Spotlight contribute to daily summaries.`;
  } else if (operation==='remove') {
    result=await api('/v1/watch',{method:'DELETE',body});
    content=result.removed ? `Removed this server/DM subscription for @${result.username}. Archived files are retained.` : `@${result.username} was not subscribed here.`;
    if (result.still_configured) content+=' This account is also listed in SnapArchive config.json, so its background archiving continues.';
  } else if (operation==='check') {
    result=await api('/v1/check',{method:'POST',body});
    content=`Check queued for @${result.username}. Current Stories use the Story buffer; newly archived Saved Stories, Spotlight and successful upgrades contribute to daily summaries.`;
  } else if (operation==='list') {
    result=await api('/v1/watch?scope='+encodeURIComponent(context.scope));
    content=result.watches.length ? result.watches.map(w=>`@${w.username} → <#${w.channel_id}>`).join('\n') : 'No Snapchat subscriptions in this server/DM. Use /snapchat add.';
  } else if (operation==='status') {
    result=await api('/v1/status?scope='+encodeURIComponent(context.scope));
    content=formatSnapchatWorker(result)+'\n'+
      result.accounts.map(formatSnapchatAccount).join('\n');
    if (result.story_buffer_seconds) {
      const timer=result.story_buffer_seconds%3600===0
        ? `${result.story_buffer_seconds/3600} ${result.story_buffer_seconds===3600?'hour':'hours'}`
        : `${result.story_buffer_seconds/60} minutes`;
      content+=`\nStory notifications: 10 attachments or ${timer} after the first download. ${result.buffered_story_items || 0} Story items currently buffered.`;
    }
    if (result.queued_quality_upgrades) content+=`\n${result.queued_quality_upgrades} successful photo upgrades queued for daily summaries.`;
    if (result.queued_saved_stories) content+=`\n${result.queued_saved_stories} new Saved Story items archived and queued for creator-channel daily summaries.`;
    if (result.queued_spotlight) content+=`\n${result.queued_spotlight} new Spotlight items archived and queued for creator-channel daily summaries.`;
  } else { throw new Error('Unknown Snapchat command.'); }
  const pages=[];let page='';
  for (const line of content.split('\n')) {
    if (page && page.length+line.length+1>1900) {pages.push(page);page='';}
    page+=(page ? '\n':'')+line.slice(0,1900);
  }
  if (page) pages.push(page);
  await interaction.editReply({content:pages[0],allowedMentions:{parse:[]}});
  for (const content of pages.slice(1)) await interaction.followUp({content,ephemeral:true,allowedMentions:{parse:[]}});
}

export function routeChannels(event, env) {
  // Creator channel is always included; configured channels receive additional copies.
  if (event.scope.startsWith('dm:')) return [event.channel_id];
  const channels=[event.channel_id];
  const categories=event.body.categories || [...new Set(event.body.media.map(m=>m.category))];
  const quality=env.SNAPARCHIVE_QUALITY_CHANNEL_ID || env.DISCORD_QUALITY_UPGRADES_CHANNEL_ID;
  const stories=env.SNAPARCHIVE_STORIES_CHANNEL_ID;
  const tiktokMediaChannels=new Set([env.DISCORD_NEW_STORIES_CHANNEL_ID,env.DISCORD_NEW_VIDEOS_CHANNEL_ID].filter(Boolean).map(String));
  if ((event.body.kind==='quality' || (event.body.upgraded && !event.body.media.length)) && quality) channels.push(quality);
  if (event.body.downloaded && categories.includes('Stories') && stories && !tiktokMediaChannels.has(String(stories))) channels.push(stories);
  return [...new Set(channels.filter(Boolean).map(String))];
}

export async function deliverEvents({client,api,env=process.env}) {
  const {events}=await api('/v1/events');
  for (const event of events) {
    try {
      if (event.body.obsolete_upgrade_batch) {
        await api('/v1/ack',{method:'POST',body:{id:event.id}});
        continue;
      }
      const destinations=routeChannels(event,env);
      const delivered=new Set(event.delivered_channels || []);
      if (destinations.every(id=>delivered.has(id))) {
        await api('/v1/ack',{method:'POST',body:{id:event.id}});
        continue;
      }
      const b=event.body;
      const files=[];
      let omitted=0, total=0;
      for (const item of b.media) {
        if (item.bytes>ATTACHMENT_LIMIT || total+item.bytes>MESSAGE_ATTACHMENT_BUDGET) { omitted++; continue; }
        // Any temporary media API error keeps the event pending; never silently lose an attachment.
        const attachment=await api(`/v1/media/${event.id}/${item.key}`,{binary:true});
        // Pending event metadata can predate a later photo replacement.
        if (attachment.length>ATTACHMENT_LIMIT || total+attachment.length>MESSAGE_ATTACHMENT_BUDGET) { omitted++; continue; }
        files.push({attachment,name:item.filename.replace(/[^A-Za-z0-9_.-]/g,'_').slice(0,140)});
        total+=attachment.length;
      }
      const storyOnly=b.categories?.length===1 && b.categories[0]==='Stories';
      const text=[formatEventHeader(b,storyOnly),
        b.status==='failed' ? 'The account check failed; use /snapchat status and container logs.' : null,
        b.status==='failed' && b.checked_at ? `Check time: ${b.checked_at}` : null,
        b.upgrade_failed ? `${b.upgrade_failed} photo upgrades failed verification.` : null,
        b.bulk ? 'Initial/bulk download summary; media remains in the local archive.' : null,
        b.story_buffered ? 'Buffered Story update.' : b.batches>1 ? `Attachment batch ${b.batch}/${b.batches}.` : null,
        omitted ? `${omitted} attachment(s) exceed the 20 MiB file or 24 MiB message limit; retained in the archive.` : null,
        `<https://www.snapchat.com/@${encodeURIComponent(b.username)}>`].filter(Boolean).join('\n');
      let failed=false;
      for (const channelId of destinations) {
        if (delivered.has(channelId)) continue;
        try {
          const channel=await client.channels.fetch(channelId);
          if (!channel || !channel.isTextBased() || typeof channel.send!=='function') throw new Error('Alert channel unavailable.');
          if (event.scope.startsWith('guild:') && String(channel.guildId)!==event.scope.slice(6)) {
            // Shared channels configured for another server do not receive this subscription.
            if (channelId!==String(event.channel_id)) continue;
            throw new Error('Creator channel belongs to another server.');
          }
          if (event.scope.startsWith('dm:') && (channel.guildId || String(channel.id)!==event.scope.slice(3))) throw new Error('DM scope mismatch.');
          if ((b.saved_stories>0 || b.spotlight>0) && channelId===String(event.channel_id)) {
            await api('/v1/saved-queue',{method:'POST',body:{id:event.id,channel_id:channelId}});
            if (b.kind==='savedstories' && !b.failed && b.status!=='failed' && !b.upgrade_failed) {
              await api('/v1/delivered',{method:'POST',body:{id:event.id,channel_id:channelId}});
              continue;
            }
          }
          if (b.upgraded>0 && !b.media.length) {
            await api('/v1/quality-queue',{method:'POST',body:{id:event.id,channel_id:channelId}});
            continue;
          }
          let content=text;
          if (channelId!==String(event.channel_id) && channelId===String(env.SNAPARCHIVE_STORIES_CHANNEL_ID || '')) {
            const count=b.bulk ? b.category_counts?.Stories : b.media.length;
            content=[`Snapchat @${b.username}: ${count===undefined ? 'new' : count} Story item(s) saved.`,
              b.story_buffered ? 'Buffered Story update.' : null,
              b.bulk ? 'Initial download summary; media retained in the local archive.' : null,
              omitted ? `${omitted} attachment(s) exceed the 20 MiB file or 24 MiB message limit; retained in the archive.` : null,
              `<https://www.snapchat.com/@${encodeURIComponent(b.username)}>`].filter(Boolean).join('\n');
          }
          await channel.send({content,files,allowedMentions:{parse:[]},nonce:`snap-${event.id}`,enforceNonce:true});
          await api('/v1/delivered',{method:'POST',body:{id:event.id,channel_id:channelId}});
        } catch {
          failed=true;
          console.warn(`[snaparchive] Alert ${event.id} has a pending destination; successful destinations are retained.`);
        }
      }
      await api(failed ? '/v1/nack' : '/v1/ack',{method:'POST',body:{id:event.id}});
    } catch {
      // Continue other destinations so a missing channel cannot block the whole queue.
      console.warn(`[snaparchive] Alert ${event.id} pending; check channel access, API connectivity and attachment integrity.`);
      await api('/v1/nack',{method:'POST',body:{id:event.id}}).catch(()=>{});
    }
  }
}

export async function deliverQualityDigests({client,api}) {
  const {digests,digest_refresh}=await api('/v1/quality-digests');
  for (const digest of digests) {
    try {
      const channel=await client.channels.fetch(digest.channel_id);
      if (!channel || !channel.isTextBased() || typeof channel.send!=='function') throw new Error('Digest channel unavailable.');
      if (digest.scope.startsWith('guild:') && String(channel.guildId)!==digest.scope.slice(6)) throw new Error('Digest channel outside server.');
      if (digest.scope.startsWith('dm:') && (channel.guildId || String(channel.id)!==digest.scope.slice(3))) throw new Error('Digest DM scope mismatch.');
      let b=digest.body;
      if (digest_refresh) {
        // The watch may have been removed since the list was fetched.
        const refreshed=await api('/v1/quality-digests?only='+encodeURIComponent(digest.id));
        const current=refreshed.digests.find(d=>d.id===digest.id);
        if (!current) continue;
        if (current.scope!==digest.scope || current.channel_id!==digest.channel_id) throw new Error('Digest destination changed.');
        b=current.body;
      }
      await channel.send({content:formatDailySummary(b),allowedMentions:{parse:[]},nonce:`snapq-${digest.id}`,enforceNonce:true});
      await api('/v1/quality-ack',{method:'POST',body:{id:digest.id}});
    } catch {
      console.warn(`[snaparchive] Quality digest ${digest.id} pending; successful upgrades remain recorded.`);
      await api('/v1/quality-nack',{method:'POST',body:{id:digest.id}}).catch(()=>{});
    }
  }
}

export function startSnaparchiveBridge(client,{env=process.env,api=createApi(env),interval=15000}={}) {
  if (!api) return ()=>{};
  if (env.SNAPARCHIVE_STORIES_CHANNEL_ID && [env.DISCORD_NEW_STORIES_CHANNEL_ID,env.DISCORD_NEW_VIDEOS_CHANNEL_ID].includes(env.SNAPARCHIVE_STORIES_CHANNEL_ID)) {
    console.warn('[snaparchive] Choose a separate Snapchat Stories channel; the configured TikTok media channel will not receive Snapchat mirror alerts.');
  }
  let cancelled=false, timer;
  let lastWarning=0;
  const poll=async()=>{
    if (cancelled) return;
    try { await deliverEvents({client,api,env}); await deliverQualityDigests({client,api}); }
    catch {
      if (Date.now()-lastWarning>300000) {
        console.warn('[snaparchive] API unavailable; pending notifications stay in the archive database.');
        lastWarning=Date.now();
      }
    }
    if (!cancelled) { timer=setTimeout(poll,interval); timer.unref?.(); }
  };
  void poll();
  return ()=>{cancelled=true;clearTimeout(timer);};
}

// Snapchat-only operational status. Delivery/routing and TikTok handlers are unchanged.
function discordTime(seconds) {
  return Number.isFinite(seconds) && seconds>=1 ? `<t:${Math.floor(seconds)}:R>` : null;
}

function formatSnapchatWorker(result) {
  const health=result.worker_health;
  const access=result.discovery_access;
  const stage=health?.state || (result.watcher_running ? 'running':'stopping');
  const state=stage==='access_paused' ? 'running' : stage;
  const lines=[`SnapArchive worker: ${state}. Pending alerts: ${result.pending_notifications}.`];
  if (access?.paused ?? (stage==='access_paused')) {
    const retry=discordTime(access?.retry_at ?? health?.next_due);
    lines.push('Snapchat discovery paused (HTTP 403).'+(retry ? ` Next attempt no earlier than ${retry}.` : ''));
  }
  const checked=access?.last_successful_discovery ?? health?.last_successful_discovery;
  const last=discordTime(typeof checked==='string' ? Date.parse(checked)/1000 : NaN);
  if (last) lines.push(`Last successful Snapchat discovery: ${last}.`);
  else if (access) lines.push('Last successful Snapchat discovery: none recorded.');
  return lines.join('\n');
}

export function formatSnapchatAccount(a) {
  const base = `@${a.username}: ${a.archived} archived`;
  if (!a.discovery) return `${base}; last check ${a.last_run?.status || 'not checked'}${a.last_run?.finished_at ? ' ('+a.last_run.finished_at+')' : ''}${a.buffered_stories ? '; '+a.buffered_stories+' Story items buffered' : ''}`;
  const parts = [base, `discovery ${a.discovery.outcome}`];
  if (a.history?.complete === false) parts.push('history coverage limited');
  const unavailable=a.history?.unavailable_story_playback;
  if (unavailable?.Stories>0) parts.push('current Story playback unavailable');
  if (unavailable?.SavedStories>0) {
    const count=unavailable.SavedStories;
    parts.push(`playback unavailable for ${count} Saved Story ${count===1?'collection':'collections'}`);
  }
  if (a.downloads?.outcome==='not_started') parts.push('downloads not started');
  else if (a.downloads) parts.push(`${a.downloads.failed || 0} download failures`);
  if (a.last_run?.status==='failed' && a.discovery.outcome!=='failed') parts.push('last account check failed; see logs');
  const pending = (a.work_queue || []).reduce((sum, item) => sum + item.count, 0);
  if (pending) parts.push(`${pending} work items waiting`);
  if (a.quality_cooldowns) parts.push(`${a.quality_cooldowns} quality candidates cooling down`);
  if (a.buffered_stories) parts.push(`${a.buffered_stories} Story items buffered`);
  return parts.join('; ');
}

export function formatEventHeader(b,storyOnly=false) {
  if (b.status==='failed' && !b.downloaded && !b.failed) {
    if (b.discovery?.outcome==='failed' && b.downloads?.outcome==='not_started') {
      const kind=String(b.discovery.error_type || '').replace(/[^A-Za-z0-9_]/g,'').slice(0,60);
      return `Snapchat @${b.username}: profile discovery failed${kind ? ' ('+kind+')':''}; downloads were not started.`;
    }
    return `Snapchat @${b.username}: account check failed before any files were saved.`;
  }
  return `Snapchat @${b.username}: ${b.downloaded} ${storyOnly ? 'new Story item(s) saved':'saved'}, ${b.failed} download failures${b.upgraded ? ', '+b.upgraded+' photos upgraded (originals retained)':''}.`;
}

export function formatDailySummary(b) {
  const saved=b.total_saved_stories || 0, spotlight=b.total_spotlight || 0;
  const header=saved || spotlight ? 'Snapchat daily summary: '+[
    saved ? `${saved} new Saved Story items archived` : null,
    spotlight ? `${spotlight} new Spotlight items archived` : null,
    b.total_upgraded ? `${b.total_upgraded} photos upgraded` : null].filter(Boolean).join(', ')+'.' :
    `Snapchat quality summary: ${b.total_upgraded} Saved Story photos upgraded across ${b.accounts.length} account(s).`;
  const footer='Media retained in the archive. Snapchat daily summaries are limited to one per 24 hours in this channel.';
  const lines=[header];let included=0;
  for (const a of b.accounts.slice(0,25)) {
    const line=`@${a.username}: `+[
      a.saved_stories ? `${a.saved_stories} new Saved Story items archived` : null,
      a.spotlight ? `${a.spotlight} new Spotlight items archived` : null,
      a.upgraded ? `${a.upgraded} upgraded` : null].filter(Boolean).join('; ');
    // Reserve space for the footer and an omitted-account count. Keep one
    // daily message and preserve the totals instead of retrying an oversized
    // Discord message forever or creating extra daily notifications.
    if ([...lines,line,footer].join('\n').length+90>1900) break;
    lines.push(line);included++;
  }
  if (included<b.accounts.length) lines.push(`Plus ${b.accounts.length-included} other account(s), included in the total.`);
  lines.push(footer);
  return lines.join('\n');
}
