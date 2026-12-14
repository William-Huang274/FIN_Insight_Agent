import test from 'node:test';
import assert from 'node:assert/strict';
import {activities,activityState,mergeEvents} from '../vite/src/app/researchActivity.ts';

const start={kind:'tool',actor:'lead',tool:'read_source_document',event:'started',call_id:'a',run_id:'one'};
const end={...start,event:'outcome',status:'success'};

test('parallel calls, prior runs, and missing outcomes remain distinct',()=>{
  const rows=activities([start,{...start,call_id:'b'},{...start,run_id:'two'},end]);
  assert.equal(rows.length,3);
  assert.deepEqual(rows.map(r=>activityState(r,true)),['已完成','等待返回','等待返回']);
  assert.equal(activityState(rows[1],false),'未记录结果');
});

test('an unidentified result cannot close another call or imply success',()=>{
  const rows=activities([start,{...end,call_id:undefined},{...end,run_id:undefined,status:'error'}]);
  assert.equal(rows.length,3);
  assert.equal(rows[0].pending,true);
  assert.equal(activityState(rows[2],true),'失败');
});

test('reconnection merges receipts without losing distinct actions or anonymous rows',()=>{
  const current={...start,activity_index:2,recorded_at:'2026-11-01T10:00:00Z'};
  const saved={...current,objective:'查阅公开年报'};
  const anonymous={...start,call_id:undefined};
  const merged=mergeEvents([saved,anonymous,anonymous],[{...current,recorded_at:undefined},{...current,activity_index:3},end]);
  assert.equal(merged.length,5);
  assert.equal(merged.find(e=>e.activity_index===2).objective,saved.objective);
  assert.equal(merged.filter(e=>!e.call_id).length,2);
});

test('a failed model call stays failed and does not create a retry',()=>{
  const model={...start,kind:'model'};
  const rows=activities([model,{...model,event:'outcome',status:'provider_failed'}]);
  assert.equal(rows.length,1);
  assert.equal(activityState(rows[0],false),'失败');
});
