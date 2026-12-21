// One process, one private player. No UI, playback, editor connection or project writes.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
const parse = v => typeof v === 'string' ? JSON.parse(v) : v;
const base = path.dirname(process.execPath);
const spec = JSON.parse(fs.readFileSync('request.json', 'utf8'));
let engine, sid, requestId = 0;

async function call(method, params = {}) {
  const request = { ...params, params, id:'frame' + (++requestId), method,
    sessionId:sid, priority:'background', protocolVersion:1 };
  const reply = parse(await engine.invoke(JSON.stringify(request)));
  const state = reply.playerState || reply;
  if (reply.accepted === false || state.accepted === false || reply.error || state.status === 'error')
    throw Error(method + ': ' + (reply.error || state.error || 'rejected'));
  if (method === 'create') sid = reply.sessionId || state.sessionId;
  return state;
}

function packet(bytes, width, height) {
  if (!bytes || !bytes.byteLength) return;
  const b = Buffer.from(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  if (b.length < 40 || b.toString('ascii',0,4) !== 'VEF1' || b.readUInt16LE(4) !== 1 ||
      b.readUInt16LE(6) !== 40 || b.readUInt32LE(8) !== width || b.readUInt32LE(12) !== height ||
      b.readUInt32LE(16) !== width * 4 || b.readUInt32LE(20) !== 1 || b.length !== 40 + width*height*4)
    throw Error('unsupported video frame format');
  return {pts: Number(b.readBigInt64LE(24)), pixels:b.subarray(40)};
}

const renders = s => s.frameMetrics?.draftFrameRenderedEvents;
async function settled(position, previous, warmup) {
  const deadline = Date.now() + spec.timeoutMs;
  let last = -1, since = 0, info = 'pending';
  while (Date.now() < deadline) {
    const s = await call('getState');
    const count = renders(s);
    const pts = s.frameMetrics?.lastVideoPtsUs;
    if (!Number.isSafeInteger(count)) throw Error('missing draft render counters');
    if (count !== last) { since = Date.now(); last = count; }
    info = [s.status,s.positionUs,pts,count,previous].join('/');
    // The cursor and even the CPU packet can already report the new PTS while
    // showing pixels from a previous seek. Wait for the renderer's own event.
    const fresh = count > previous && !s.needsPreviewResync;
    const match = warmup || (Math.abs(s.positionUs-position) <= spec.toleranceUs &&
                  pts >= 0 && Math.abs(pts-position) <= spec.toleranceUs);
    if (fresh && match && Date.now()-since >= (warmup ? 85 : 45)) {
      const p = packet(await engine.readFrame(sid,spec.width,spec.height),spec.width,spec.height);
      if (p && (warmup || Math.abs(p.pts-position) <= spec.toleranceUs)) {
        const after = await call('getState');
        if (renders(after) === count && (warmup ||
            (Math.abs(after.positionUs-position) <= spec.toleranceUs &&
             Math.abs(after.frameMetrics.lastVideoPtsUs-position) <= spec.toleranceUs))) {
          return {p, count, pts, state:after};
        }
      }
    }
    await wait(15);
  }
  throw Error('wait for rendered frame ' + position + 'us: ' + info);
}

async function run() {
  engine = require(path.join(base,'videoeditor_addon.node'));
  const init = parse(await engine.initialize(JSON.stringify({
    // Windows：bun.exe 和 Resources 在同一目录；macOS：bun 在 Contents/Frameworks，模型目录由 request.json 给出
    modelsDir:spec.modelsDir || path.join(base,'Resources','models'), algorithmConfigPath:''
  })));
  if (!init.admissible || init.qtRequired !== false)
    throw Error(init.reason || 'background renderer not available');
  await call('create',{kind:'draft',serviceGeneration:1});
  if (!sid) throw Error('no player session');
  const loaded = await call('load',{draftPath:path.resolve('draft.json'),
    workspacePath:process.cwd(),previewSizeMode:'source'});
  if (loaded.durationUs <= 0 || Math.abs(loaded.durationUs-spec.duration) > spec.toleranceUs)
    throw Error('draft duration mismatch: ' + loaded.durationUs);
  if (Math.abs(loaded.frameWidth/loaded.frameHeight - spec.width/spec.height) > 0.015)
    throw Error('canvas aspect ratio mismatch');
  await call('setMuted',{muted:true});
  const first = await settled(0,0,true);
  let count = first.count;
  const frames = [];
  for (const t of spec.times) {
    let result;
    if (t === 0 && !frames.length && first.p.pts === 0 && first.pts === 0 && first.state.positionUs === 0) {
      result = first;
    } else {
      await call('seek',{positionUs:t,seekMode:'done'});
      result = await settled(t,count,false);
    }
    count = result.count;
    fs.writeFileSync(frames.length + '.rgba',result.p.pixels,{flag:'wx'});
    frames.push({requested_us:t,packet_us:result.p.pts,video_pts_us:result.pts,
                 render_count:count,position_us:result.state.positionUs});
  }
  return {frames, source_size:[loaded.frameWidth,loaded.frameHeight]};
}

(async () => {
  let report;
  try { report = await run(); }
  catch(e) { report = {error:String(e.message || e).slice(0,320)}; }
  finally {
    if (sid) { try { await call('destroy'); } catch {} }
    if (engine) { try { await engine.shutdown(); } catch {} }
  }
  fs.writeFileSync('report.tmp',JSON.stringify(report),{flag:'wx'});
  fs.renameSync('report.tmp','report.json');
  // Some releases leave native threads running after shutdown. The Python
  // parent reaps only this worker, after the shutdown acknowledgement.
  process.exit(report.error ? 2 : 0);
})()
